"""Data spike: check what EDGAR, yfinance and Wikipedia actually return.

Confirms each row of docs/DATA.md for a handful of tickers, prints a coverage
report, and saves trimmed fixtures under tests/fixtures/.

Usage: SEC_USER_AGENT="fair-value you@example.com" uv run python scripts/data_spike.py
"""

import json
import os
import sys
import time
from datetime import date
from io import StringIO
from pathlib import Path
from typing import Any

import httpx
import pandas as pd
import yfinance as yf

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures"
REPORT_DIR = ROOT / "data" / "spike"

# ticker -> why it's in the sample
TICKERS = {
    "AAPL": "large-cap tech, Sep fiscal year",
    "MSFT": "large-cap tech, Jun fiscal year",
    "NVDA": "semiconductor (7-yr median margin rule), Jan fiscal year",
    "XOM": "energy (7-yr median margin rule)",
    "JNJ": "pharma, pensions, goodwill",
    "KO": "consumer staples, Graham candidate",
    "CAT": "industrial, captive finance debt",
    "JPM": "financial (justified P/B)",
    "DUK": "utility (DDM)",
    "PLD": "REIT (synthetic FFO)",
    "KVUE": "2023 IPO, short history",
}

# Candidate XBRL tags per concept, in priority order. Becomes data/edgar_tags.py.
CONCEPTS: dict[str, list[str]] = {
    "revenue": [
        "Revenues",
        "RevenueFromContractWithCustomerExcludingAssessedTax",
        "RevenueFromContractWithCustomerIncludingAssessedTax",
        "RegulatedAndUnregulatedOperatingRevenue",
        "SalesRevenueNet",
        "SalesRevenueGoodsNet",
        "RevenuesNetOfInterestExpense",
    ],
    "ebit": ["OperatingIncomeLoss"],
    "net_income": ["NetIncomeLoss", "NetIncomeLossAvailableToCommonStockholdersBasic"],
    "pretax_income": [
        "IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest",
        "IncomeLossFromContinuingOperationsBeforeIncomeTaxesMinorityInterestAndIncomeLossFromEquityMethodInvestments",
    ],
    "income_tax": ["IncomeTaxExpenseBenefit"],
    "interest_expense": [
        "InterestExpense",
        "InterestExpenseNonoperating",
        "InterestExpenseDebt",
        "InterestAndDebtExpense",
    ],
    "d_and_a": [
        "DepreciationDepletionAndAmortization",
        "DepreciationAndAmortization",
        "DepreciationAmortizationAndAccretionNet",
    ],
    # for filers that only tag the two parts (MSFT): D&A = depreciation + amortization
    "depreciation_part": ["Depreciation"],
    "amortization_part": ["AmortizationOfIntangibleAssets"],
    "book_equity": [
        "StockholdersEquity",
        # includes non-controlling interest; subtract minority_interest when used
        "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest",
    ],
    "long_term_debt": ["LongTermDebt", "LongTermDebtNoncurrent"],
    "short_term_debt": ["DebtCurrent", "LongTermDebtCurrent", "ShortTermBorrowings"],
    "cash": [
        "CashAndCashEquivalentsAtCarryingValue",
        "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents",
    ],
    "goodwill": ["Goodwill"],
    "intangibles": ["IntangibleAssetsNetExcludingGoodwill", "FiniteLivedIntangibleAssetsNet"],
    "eps_diluted": ["EarningsPerShareDiluted"],
    "diluted_shares": ["WeightedAverageNumberOfDilutedSharesOutstanding"],
    "dps_declared": [
        "CommonStockDividendsPerShareDeclared",
        "CommonStockDividendsPerShareCashPaid",
    ],
    "operating_lease_liability": ["OperatingLeaseLiability"],
    "minority_interest": ["MinorityInterest"],
    # net unfunded liability recognized on the balance sheet
    "pension_liability": [
        "PensionAndOtherPostretirementDefinedBenefitPlansLiabilitiesNoncurrent",
        "DefinedBenefitPensionPlanLiabilitiesNoncurrent",
        "DefinedBenefitPlanFundedStatusOfPlan",
    ],
    "gain_on_sale_real_estate": [
        "GainLossOnSaleOfRealEstateInvestmentProperty",
        "GainsLossesOnSalesOfInvestmentRealEstate",
        "GainLossOnSaleOfProperties",
        "GainLossOnDispositionOfProperty",
        "GainLossOnDispositionOfAssets1",
    ],
}

ANNUAL_FORMS = {"10-K", "10-K/A", "10-KT"}
UNIT_PREFERENCE = ("USD", "USD/shares", "shares")

# The SEC ticker map (and Wikipedia) can point at a new holding company whose
# filings carry no history. Map those tickers to the CIK that holds the history.
CIK_OVERRIDES = {
    "XOM": 34088,  # Exxon Mobil Corp; 2115436 is the 2026 ExxonMobil Holdings Corp
}


def user_agent() -> str:
    ua = os.environ.get("SEC_USER_AGENT", "").strip()
    if not ua:
        sys.exit("SEC_USER_AGENT is not set; SEC requires a contact in the User-Agent.")
    return ua


def sec_get(client: httpx.Client, url: str) -> Any:
    time.sleep(0.15)  # stay well under SEC's 10 requests/second
    r = client.get(url)
    r.raise_for_status()
    return r.json()


def annual_series(records: list[dict[str, Any]]) -> dict[str, float]:
    """Fiscal-year values from 10-K filings, keyed by period end; latest filing wins."""
    best: dict[str, tuple[str, float]] = {}
    for rec in records:
        if rec.get("form") not in ANNUAL_FORMS:
            continue
        start, end = rec.get("start"), rec["end"]
        if start is not None:
            days = (date.fromisoformat(end) - date.fromisoformat(start)).days
            if not 350 <= days <= 380:
                continue  # quarterly or odd-length comparative
        filed = rec["filed"]
        if end not in best or filed > best[end][0]:
            best[end] = (filed, rec["val"])
    return {end: val for end, (_, val) in sorted(best.items())}


def concept_coverage(facts: dict[str, Any]) -> dict[str, Any]:
    gaap = facts.get("facts", {}).get("us-gaap", {})
    out: dict[str, Any] = {}
    for concept, tags in CONCEPTS.items():
        per_tag: dict[str, dict[str, float]] = {}
        for tag in tags:
            if tag not in gaap:
                continue
            units = gaap[tag]["units"]
            unit = next((u for u in UNIT_PREFERENCE if u in units), next(iter(units)))
            series = annual_series(units[unit])
            if series:
                per_tag[tag] = series
        # merged view: first tag in priority order that has each year
        merged: dict[str, tuple[str, float]] = {}
        for tag in tags:
            for end, val in per_tag.get(tag, {}).items():
                merged.setdefault(end, (tag, val))
        years = sorted(merged)
        out[concept] = {
            "tags_present": list(per_tag),
            "years": len(years),
            "first": years[0] if years else None,
            "last": years[-1] if years else None,
            "tags_used": sorted({tag for tag, _ in merged.values()}),
        }
    return out


def trim_facts(facts: dict[str, Any]) -> dict[str, Any]:
    """Keep only the tags we use and only 10-K records, so fixtures stay small."""
    wanted = {tag for tags in CONCEPTS.values() for tag in tags}
    gaap = facts.get("facts", {}).get("us-gaap", {})
    kept: dict[str, Any] = {}
    for tag in wanted & gaap.keys():
        units = {
            unit: [r for r in recs if r.get("form") in ANNUAL_FORMS]
            for unit, recs in gaap[tag]["units"].items()
        }
        kept[tag] = {"units": units}
    dei = facts.get("facts", {}).get("dei", {})
    return {
        "cik": facts.get("cik"),
        "entityName": facts.get("entityName"),
        "facts": {
            "us-gaap": kept,
            "dei": {k: v for k, v in dei.items() if k == "EntityCommonStockSharesOutstanding"},
        },
    }


def frame_summary(df: pd.DataFrame | None) -> dict[str, Any]:
    if df is None or df.empty:
        return {"rows": 0, "periods": 0}
    return {
        "rows": len(df.index),
        "periods": len(df.columns),
        "first": str(min(df.columns))[:10],
        "last": str(max(df.columns))[:10],
    }


def has_row(df: pd.DataFrame | None, *names: str) -> list[str]:
    if df is None or df.empty:
        return []
    return [n for n in names if n in df.index]


def yfinance_probe(symbol: str, out_dir: Path) -> dict[str, Any]:
    t = yf.Ticker(symbol)
    result: dict[str, Any] = {}
    out_dir.mkdir(parents=True, exist_ok=True)

    frames = {
        "income_annual": t.income_stmt,
        "income_quarterly": t.quarterly_income_stmt,
        "balance_annual": t.balance_sheet,
        "cashflow_annual": t.cashflow,
    }
    for name, df in frames.items():
        result[name] = frame_summary(df)
        if df is not None and not df.empty:
            df.to_csv(out_dir / f"{name}.csv")

    inc = frames["income_annual"]
    result["unusual_items_rows"] = has_row(
        inc,
        "Total Unusual Items",
        "Special Income Charges",
        "Total Unusual Items Excluding Goodwill",
    )
    result["diluted_shares_rows"] = has_row(inc, "Diluted Average Shares")
    result["lease_rows"] = has_row(
        frames["balance_annual"],
        "Long Term Capital Lease Obligation",
        "Capital Lease Obligations",
        "Lease Liabilities",
    )

    prices = t.history(period="6y", interval="1mo", auto_adjust=False)
    result["monthly_prices"] = len(prices.index)
    if not prices.empty:
        prices[["Close", "Adj Close"]].to_csv(out_dir / "prices_monthly.csv")
        result["last_close"] = float(prices["Close"].iloc[-1])

    try:
        est = t.revenue_estimate
        result["revenue_estimate_periods"] = [] if est is None else [str(i) for i in est.index]
        if est is not None and not est.empty:
            est.to_csv(out_dir / "revenue_estimate.csv")
    except Exception as exc:  # yfinance raises a variety of errors on missing data
        result["revenue_estimate_error"] = repr(exc)

    divs = t.dividends
    result["dividend_payments"] = len(divs.index)
    if not divs.empty:
        divs.to_csv(out_dir / "dividends.csv")
        result["dividend_first"] = str(divs.index[0])[:10]

    info = t.info or {}
    result["info"] = {
        k: info.get(k)
        for k in ("dividendRate", "beta", "sector", "industry", "sharesOutstanding", "currency")
    }
    return result


def market_probe() -> dict[str, Any]:
    tnx = yf.Ticker("^TNX").history(period="5d")
    gspc = yf.Ticker("^GSPC").history(period="6y", interval="1mo", auto_adjust=False)
    mkt_dir = FIXTURES / "yfinance" / "_market"
    mkt_dir.mkdir(parents=True, exist_ok=True)
    gspc[["Close", "Adj Close"]].to_csv(mkt_dir / "gspc_monthly.csv")
    tnx[["Close"]].to_csv(mkt_dir / "tnx_daily.csv")
    quote = float(tnx["Close"].iloc[-1])
    return {"tnx_quote": quote, "tnx_as_decimal": quote / 100, "gspc_months": len(gspc.index)}


def wikipedia_probe(client: httpx.Client) -> dict[str, Any]:
    r = client.get("https://en.wikipedia.org/wiki/List_of_S%26P_500_companies")
    r.raise_for_status()
    table = pd.read_html(StringIO(r.text))[0]
    (FIXTURES / "universe").mkdir(parents=True, exist_ok=True)
    table.to_csv(FIXTURES / "universe" / "sp500_wikipedia.csv", index=False)
    return {
        "rows": len(table.index),
        "columns": list(table.columns),
        "brk": table[table["Symbol"].astype(str).str.startswith("BRK")]["Symbol"].tolist(),
        "sectors": len(set(table["GICS Sector"])),
        "sub_industries": len(set(table["GICS Sub-Industry"])),
    }


def main() -> None:
    ua = user_agent()
    report: dict[str, Any] = {"run_date": date.today().isoformat(), "tickers": {}}
    edgar_dir = FIXTURES / "edgar"
    edgar_dir.mkdir(parents=True, exist_ok=True)

    with httpx.Client(headers={"User-Agent": ua}, timeout=30, follow_redirects=True) as sec:
        ticker_map = sec_get(sec, "https://www.sec.gov/files/company_tickers.json")
        cik_by_ticker = {v["ticker"]: int(v["cik_str"]) for v in ticker_map.values()}
        report["sec_ticker_map_size"] = len(cik_by_ticker)

        for symbol, why in TICKERS.items():
            print(f"-- {symbol}: {why}", flush=True)
            entry: dict[str, Any] = {"why": why}
            cik = CIK_OVERRIDES.get(symbol) or cik_by_ticker.get(symbol)
            entry["cik_overridden_from"] = (
                cik_by_ticker.get(symbol) if symbol in CIK_OVERRIDES else None
            )
            entry["cik"] = cik
            if cik is None:
                entry["edgar_error"] = "ticker not in SEC map"
            else:
                facts = sec_get(
                    sec, f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json"
                )
                entry["edgar"] = concept_coverage(facts)
                (edgar_dir / f"{symbol}.json").write_text(json.dumps(trim_facts(facts)))
            try:
                entry["yfinance"] = yfinance_probe(symbol, FIXTURES / "yfinance" / symbol)
            except Exception as exc:
                entry["yfinance_error"] = repr(exc)
            report["tickers"][symbol] = entry

    report["market"] = market_probe()
    with httpx.Client(headers={"User-Agent": ua}, timeout=30) as web:
        report["wikipedia"] = wikipedia_probe(web)

    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    out = REPORT_DIR / f"report-{report['run_date']}.json"
    out.write_text(json.dumps(report, indent=2, default=str))
    print(f"report: {out}")


if __name__ == "__main__":
    main()
