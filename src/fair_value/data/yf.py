"""yfinance: prices, trailing quarters, consensus, dividends, one-off items, ^TNX.

`fetch` / `fetch_market` are the network part. Everything else is pure and works
on `YfRaw` / `MarketRaw`, which `save_raw` / `load_raw` round-trip through CSV in
the same layout as tests/fixtures/yfinance, so the run cache and the tests share
one loader. Rules: docs/DATA.md and substitutions S1, S6, S8.
"""

import json
import warnings
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

import pandas as pd

# yfinance 1.7 emits pandas deprecation warnings on every call (DATA.md, "yfinance noise").
warnings.filterwarnings("ignore", module="yfinance")

INFO_KEYS = ("dividendRate", "sharesOutstanding", "currency")
TNX_MIN, TNX_MAX = 0.005, 0.10  # sanity range for the 10-year yield, as a decimal
# yfinance labels fiscal years by month end (JNJ 2025-12-31); EDGAR by the actual
# period end (2025-12-28). Dates this close are the same fiscal year.
FISCAL_END_MATCH_DAYS = 14
# Four consecutive quarter ends span about 9 months.
TTM_SPAN_DAYS = (250, 300)


@dataclass(frozen=True)
class YfRaw:
    """What yfinance returns for one ticker. Statements: rows are line items, columns dates."""

    income_annual: pd.DataFrame
    income_quarterly: pd.DataFrame
    balance_annual: pd.DataFrame
    prices_monthly: pd.DataFrame  # index: month, columns: Close, Adj Close
    prices_daily: pd.DataFrame  # index: day, column: Close (last ~10 sessions)
    revenue_estimate: pd.DataFrame  # index: 0q, +1q, 0y, +1y
    dividends: pd.Series
    info: dict[str, Any] = field(default_factory=dict)
    cashflow_annual: pd.DataFrame = field(default_factory=pd.DataFrame)


@dataclass(frozen=True)
class MarketRaw:
    gspc_monthly: pd.DataFrame  # index: month, columns: Close, Adj Close
    tnx_daily: pd.DataFrame  # index: day, column: Close (percent, 4.25 = 4.25%)


@dataclass(frozen=True)
class Consensus:
    """Analyst revenue consensus for the next two fiscal years (S1)."""

    base_revenue: float  # yfinance's "year ago" revenue for FY1: the last reported year
    fy1_revenue: float
    fy2_revenue: float

    @property
    def fy1_growth(self) -> float:
        return self.fy1_revenue / self.base_revenue - 1

    @property
    def fy2_growth(self) -> float:
        return self.fy2_revenue / self.fy1_revenue - 1


# ---- parsing (pure) ----


def _to_date(label: Any) -> date:
    ts = pd.Timestamp(label)
    if not isinstance(ts, pd.Timestamp):  # NaT
        raise ValueError(f"not a date: {label!r}")
    return ts.date()


def statement_row(frame: pd.DataFrame, row: str) -> dict[date, float]:
    """One line item by period end, skipping blanks. Empty when the row is absent."""
    if frame.empty or row not in frame.index:
        return {}
    series = frame.loc[row]
    return {_to_date(col): float(val) for col, val in series.items() if pd.notna(val)}


def align_to_fiscal_ends(
    values: dict[date, float], fiscal_ends: Iterable[date]
) -> dict[date, float]:
    """Re-key yfinance annual values to EDGAR fiscal-year ends (DATA.md, "Fiscal years").

    A yfinance date maps to the EDGAR end within FISCAL_END_MATCH_DAYS of it;
    values with no matching fiscal year are dropped.
    """
    ends = sorted(fiscal_ends)
    out: dict[date, float] = {}
    for when, value in values.items():
        nearest = min(ends, key=lambda e: abs((e - when).days), default=None)
        if nearest is not None and abs((nearest - when).days) <= FISCAL_END_MATCH_DAYS:
            out[nearest] = value
    return out


def last_close(raw: YfRaw, run_date: date) -> float:
    """Close of the last regular session before the run date.

    Sessions on the run date itself are skipped: during market hours yfinance
    reports the live price there, not a close.
    """
    closes = pd.Series(raw.prices_daily["Close"], dtype=float).dropna()
    before = [(_to_date(i), float(v)) for i, v in closes.items() if _to_date(i) < run_date]
    if not before:
        raise ValueError(f"no daily close before {run_date}")
    return max(before)[1]


def monthly_adj_close(prices: pd.DataFrame) -> pd.Series:
    """Adjusted monthly closes indexed by the month's first day, for beta."""
    closes = pd.Series(prices["Adj Close"], dtype=float).dropna()
    closes.index = [_to_date(i).replace(day=1) for i in closes.index]
    return closes


def ttm_revenue(raw: YfRaw) -> float | None:
    """Sum of the latest four consecutive quarters, or None if a quarter is missing."""
    quarters = statement_row(raw.income_quarterly, "Total Revenue")
    latest = sorted(quarters, reverse=True)[:4]
    if len(latest) < 4:
        return None
    span = (latest[0] - latest[-1]).days
    if not TTM_SPAN_DAYS[0] <= span <= TTM_SPAN_DAYS[1]:
        return None  # a quarter in between is missing
    return sum(quarters[q] for q in latest)


def consensus(raw: YfRaw) -> Consensus | None:
    est = raw.revenue_estimate
    if est.empty or not {"0y", "+1y"} <= set(est.index):
        return None
    fy1, fy2 = est.loc["0y"], est.loc["+1y"]
    values = (fy1["yearAgoRevenue"], fy1["avg"], fy2["avg"])
    if any(pd.isna(v) or float(v) <= 0 for v in values):
        return None
    return Consensus(*(float(v) for v in values))


def interest_expense(raw: YfRaw, fiscal_ends: Iterable[date]) -> dict[date, float]:
    """Annual interest expense keyed by EDGAR fiscal-year end; S6's second source.

    Not for financials: for banks this row is deposit interest (JPM: $97.9B).
    """
    return align_to_fiscal_ends(statement_row(raw.income_annual, "Interest Expense"), fiscal_ends)


def non_recurring_items(
    raw: YfRaw, ebit_is_operating_income: bool, fiscal_ends: Iterable[date]
) -> dict[date, float]:
    """One-off items in EBIT by EDGAR fiscal-year end (S8). Normalized EBIT = EBIT - item.

    On reported operating income only `Special Income Charges` sit inside EBIT;
    on the pretax + interest base (S5) all of `Total Unusual Items` do. Positive
    is a gain, negative a charge. A year absent from the result (row missing or
    blank) means nothing is removed. Don't mix in the component rows such as
    `Impairment Of Capital Assets`: they're positive for charges.
    """
    row = "Special Income Charges" if ebit_is_operating_income else "Total Unusual Items"
    return align_to_fiscal_ends(statement_row(raw.income_annual, row), fiscal_ends)


def total_debt(raw: YfRaw, fiscal_ends: Iterable[date]) -> dict[date, float]:
    """Balance-sheet `Total Debt` by EDGAR fiscal-year end: S10's fallback, used to
    replace an incomplete EDGAR debt balance as a whole. It includes finance (and for
    some companies operating) lease obligations; S10 strips them."""
    return align_to_fiscal_ends(statement_row(raw.balance_annual, "Total Debt"), fiscal_ends)


def capital_lease_obligations(raw: YfRaw, fiscal_ends: Iterable[date]) -> dict[date, float]:
    """Balance-sheet `Capital Lease Obligations` by EDGAR fiscal-year end: stripped from
    `Total Debt` under S10, so operating leases are deducted only once."""
    row = "Capital Lease Obligations"
    return align_to_fiscal_ends(statement_row(raw.balance_annual, row), fiscal_ends)


def cash_and_short_term_investments(raw: YfRaw, fiscal_ends: Iterable[date]) -> dict[date, float]:
    """Balance-sheet cash, equivalents and short-term investments by EDGAR fiscal-year
    end: S11's fallback."""
    row = "Cash Cash Equivalents And Short Term Investments"
    return align_to_fiscal_ends(statement_row(raw.balance_annual, row), fiscal_ends)


def interest_income(raw: YfRaw, fiscal_ends: Iterable[date]) -> dict[date, float]:
    """Annual interest income by EDGAR fiscal-year end: S12's second source. Not for
    financials, where this row is lending income."""
    return align_to_fiscal_ends(statement_row(raw.income_annual, "Interest Income"), fiscal_ends)


def free_cash_flow(raw: YfRaw, fiscal_ends: Iterable[date]) -> dict[date, float]:
    """Annual `Free Cash Flow` by EDGAR fiscal-year end, for the quality gate's FCF per
    share (C17). yfinance gives about 4 years."""
    return align_to_fiscal_ends(statement_row(raw.cashflow_annual, "Free Cash Flow"), fiscal_ends)


def dividend_rate(raw: YfRaw) -> float | None:
    """Indicated annual dividend per share: next year's dividend for the DDM."""
    rate = raw.info.get("dividendRate")
    return float(rate) if rate else None


def tnx_yield(market: MarketRaw) -> float:
    """Latest 10-year Treasury yield as a decimal. ^TNX is quoted in percent."""
    quote = float(market.tnx_daily["Close"].dropna().iloc[-1])
    value = quote / 100
    if not TNX_MIN <= value <= TNX_MAX:
        raise ValueError(f"^TNX quote {quote} gives {value:.4f}; the quote scale may have changed")
    return value


# ---- cache layout (same as tests/fixtures/yfinance) ----

_FRAMES = ("income_annual", "income_quarterly", "balance_annual", "cashflow_annual")


def save_raw(raw: YfRaw, directory: Path) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    for name in _FRAMES:
        getattr(raw, name).to_csv(directory / f"{name}.csv")
    raw.prices_monthly.to_csv(directory / "prices_monthly.csv")
    raw.prices_daily.to_csv(directory / "prices_daily.csv")
    raw.revenue_estimate.to_csv(directory / "revenue_estimate.csv")
    raw.dividends.to_csv(directory / "dividends.csv")
    (directory / "info.json").write_text(json.dumps(raw.info, indent=2))


def _read_csv(path: Path, **kwargs: Any) -> pd.DataFrame:
    return pd.read_csv(path, index_col=0, **kwargs) if path.exists() else pd.DataFrame()


def load_raw(directory: Path) -> YfRaw:
    frames = {name: _read_csv(directory / f"{name}.csv") for name in _FRAMES}
    divs = _read_csv(directory / "dividends.csv")
    info_path = directory / "info.json"
    return YfRaw(
        **frames,
        prices_monthly=_read_csv(directory / "prices_monthly.csv"),
        prices_daily=_read_csv(directory / "prices_daily.csv"),
        revenue_estimate=_read_csv(directory / "revenue_estimate.csv"),
        dividends=pd.Series(divs["Dividends"]) if "Dividends" in divs else pd.Series(dtype=float),
        info=json.loads(info_path.read_text()) if info_path.exists() else {},
    )


def save_market(market: MarketRaw, directory: Path) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    market.gspc_monthly.to_csv(directory / "gspc_monthly.csv")
    market.tnx_daily.to_csv(directory / "tnx_daily.csv")


def load_market(directory: Path) -> MarketRaw:
    return MarketRaw(
        gspc_monthly=_read_csv(directory / "gspc_monthly.csv"),
        tnx_daily=_read_csv(directory / "tnx_daily.csv"),
    )


# ---- network ----


def fetch(symbol: str) -> YfRaw:
    import yfinance as yf

    t = yf.Ticker(symbol)
    prices = t.history(period="6y", interval="1mo", auto_adjust=False)
    daily = t.history(period="10d", interval="1d", auto_adjust=False)
    info = t.info or {}
    return YfRaw(
        income_annual=t.income_stmt,
        income_quarterly=t.quarterly_income_stmt,
        balance_annual=t.balance_sheet,
        cashflow_annual=t.cashflow,
        prices_monthly=pd.DataFrame(prices[["Close", "Adj Close"]]),
        prices_daily=pd.DataFrame(daily[["Close"]]),
        revenue_estimate=t.revenue_estimate,
        dividends=t.dividends,
        info={k: info.get(k) for k in INFO_KEYS},
    )


def fetch_market() -> MarketRaw:
    import yfinance as yf

    gspc = yf.Ticker("^GSPC").history(period="6y", interval="1mo", auto_adjust=False)
    tnx = yf.Ticker("^TNX").history(period="5d")
    return MarketRaw(
        gspc_monthly=pd.DataFrame(gspc[["Close", "Adj Close"]]),
        tnx_daily=pd.DataFrame(tnx[["Close"]]),
    )
