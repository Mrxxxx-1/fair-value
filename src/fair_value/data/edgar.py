"""SEC EDGAR company facts: fetch, cache, and turn into annual series.

Parsing (`CompanyFacts`) is pure and works on the JSON the API returns, so tests
run on tests/fixtures/edgar. Fetching (`EdgarClient`) is the only part that
touches the network. Rules are in docs/DATA.md, "EDGAR handling rules", and
substitutions S5, S7 and S9.
"""

import json
import os
import time
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import httpx

from fair_value.data.edgar_tags import CONCEPTS, UNIT_PREFERENCE

ANNUAL_FORMS = frozenset({"10-K", "10-K/A", "10-KT"})
# Duration facts must span about one year: keeps 52/53-week years, drops quarters.
MIN_ANNUAL_DAYS, MAX_ANNUAL_DAYS = 350, 380


@dataclass(frozen=True)
class Fact:
    """One annual value and where it came from."""

    end: date
    value: float
    source: str  # the XBRL tag, or the formula used to derive the value
    substitution: str | None = None  # DATA.md substitution ID, when one applied
    filed: date | None = None  # filing date of the 10-K the value came from (C24)
    note: str | None = None  # a recorded choice behind the value (e.g. a C26 tag skip)


Series = dict[date, Fact]


def _pick_unit(units: dict[str, list[dict[str, Any]]]) -> list[dict[str, Any]]:
    for unit in UNIT_PREFERENCE:
        if unit in units:
            return units[unit]
    return next(iter(units.values()), [])  # a tag can carry an empty units block (CAH)


def _annual_records(
    records: list[dict[str, Any]], as_of: date | None = None
) -> dict[date, tuple[str, float]]:
    """Fiscal-year (filing date, value) from 10-K filings, keyed by period end. Latest
    filing wins. With `as_of` (a backtest date), only filings on or before it are seen,
    so a later restatement or a later year can't leak in."""
    cutoff = None if as_of is None else as_of.isoformat()
    best: dict[date, tuple[str, float]] = {}
    for rec in records:
        if rec.get("form") not in ANNUAL_FORMS:
            continue
        if cutoff is not None and rec["filed"] > cutoff:
            continue
        end = date.fromisoformat(rec["end"])
        start = rec.get("start")
        if start is not None:
            days = (end - date.fromisoformat(start)).days
            if not MIN_ANNUAL_DAYS <= days <= MAX_ANNUAL_DAYS:
                continue
        filed = rec["filed"]
        if end not in best or filed >= best[end][0]:
            best[end] = (filed, float(rec["val"]))
    return best


def _annual_values(records: list[dict[str, Any]]) -> dict[date, float]:
    """Fiscal-year values from 10-K filings, keyed by period end. Latest filing wins."""
    return {end: val for end, (_, val) in _annual_records(records).items()}


class CompanyFacts:
    """Annual series for one company, built from its `companyfacts` JSON."""

    def __init__(self, raw: dict[str, Any], as_of: date | None = None) -> None:
        """`as_of` makes every series point-in-time: only 10-Ks filed on or before it
        count (backtest). None, the live screen, sees every filing."""
        self.as_of = as_of
        self.cik: int | None = raw.get("cik")
        self.name: str | None = raw.get("entityName")
        self._gaap: dict[str, Any] = raw.get("facts", {}).get("us-gaap", {})

    def concept(self, name: str) -> Series:
        """Values for a concept in `CONCEPTS`; per year, the first tag with a value wins."""
        merged: Series = {}
        for tag in CONCEPTS[name]:
            body = self._gaap.get(tag)
            if body is None:
                continue
            for end, (filed, value) in _annual_records(
                _pick_unit(body["units"]), self.as_of
            ).items():
                if end not in merged:
                    merged[end] = Fact(end, value, tag, filed=date.fromisoformat(filed))
        return dict(sorted(merged.items()))

    def revenue(self) -> tuple[Series, list[date]]:
        """Revenue by fiscal year with C26's tag rules, keeping the tag order.

        - A value of zero or less doesn't count; the next tag fills the year.
        - A positive value below that year's operating income loses to a later, larger
          tag (GIS tagged a ~$2B partial `Revenues` beside ~$19B total revenue).
        Each skip is recorded in `Fact.note`. Returns the series and the years whose
        every tag was non-positive, which stay missing.
        """
        per_tag: list[tuple[str, dict[date, tuple[str, float]]]] = []
        for tag in CONCEPTS["revenue"]:
            body = self._gaap.get(tag)
            if body is not None:
                per_tag.append((tag, _annual_records(_pick_unit(body["units"]), self.as_of)))
        operating = self.concept("operating_income")
        out: Series = {}
        rejected: list[date] = []
        for end in sorted({d for _, records in per_tag for d in records}):
            found = [(tag, rec[end]) for tag, rec in per_tag if end in rec]
            notes: list[str] = []
            chosen: tuple[str, tuple[str, float]] | None = None
            for i, (tag, (filed, value)) in enumerate(found):
                if value <= 0:
                    notes.append(f"C26: {end} {tag} {value:,.0f} not positive; skipped")
                    continue
                oi = operating.get(end)
                if oi is not None and value < oi.value:
                    larger = next((x for x in found[i + 1 :] if x[1][1] > value), None)
                    if larger is not None:
                        notes.append(
                            f"C26: {end} {tag} {value:,.0f} below operating income "
                            f"{oi.value:,.0f}; {larger[0]} used"
                        )
                        chosen = larger
                        break
                chosen = (tag, (filed, value))
                break
            if chosen is None:
                rejected.append(end)
                continue
            tag, (filed, value) = chosen
            note = "; ".join(notes) or None
            out[end] = Fact(end, value, tag, filed=date.fromisoformat(filed), note=note)
        return out, rejected

    def interest_expense(self, fallback: dict[date, float] | None = None) -> Series:
        """EDGAR interest expense; else `fallback` (yfinance, keyed by EDGAR fiscal-year
        end) per S6's second step. S6's implied interest is left to the valuation layer,
        which has the A yield and the debt."""
        out = self.concept("interest_expense")
        for end, value in (fallback or {}).items():
            if end not in out:
                out[end] = Fact(end, value, "yfinance Interest Expense", "S6")
        return dict(sorted(out.items()))

    def ebit(self, interest_fallback: dict[date, float] | None = None) -> Series:
        """Operating income; else pretax income + interest expense (S5).

        Interest follows S6 via `interest_expense(interest_fallback)`. Years with
        pretax income but no interest from either source are left out here; the
        valuation layer adds them with implied interest (S5 + S6), using
        `concept("pretax_income")`.
        """
        out = self.concept("operating_income")
        pretax, interest = self.concept("pretax_income"), self.interest_expense(interest_fallback)
        for end in pretax.keys() - out.keys():
            if end in interest:
                value = pretax[end].value + interest[end].value
                subs = "S5" if interest[end].substitution is None else "S5+S6"
                out[end] = Fact(end, value, "pretax_income + interest_expense", subs)
        return dict(sorted(out.items()))

    def d_and_a(self) -> Series:
        """Combined D&A tag; else depreciation + amortization of intangibles (DATA.md rule)."""
        out = self.concept("d_and_a")
        dep, amort = self.concept("depreciation"), self.concept("amortization")
        for end in (dep.keys() & amort.keys()) - out.keys():
            value = dep[end].value + amort[end].value
            out[end] = Fact(end, value, "depreciation + amortization")
        return dict(sorted(out.items()))

    def diluted_shares(self) -> Series:
        """Diluted weighted-average shares; else basic (S7)."""
        out = self.concept("diluted_shares")
        for end, fact in self.concept("basic_shares").items():
            if end not in out:
                out[end] = Fact(end, fact.value, fact.source, "S7", fact.filed)
        return dict(sorted(out.items()))

    def minority_interest(self) -> Series:
        """Tag; else equity incl. NCI - equity; else 0 (S9). One value per balance-sheet date."""
        tagged = self.concept("minority_interest")
        equity, incl = self.concept("stockholders_equity"), self.concept("equity_including_nci")
        out: Series = {}
        for end in sorted(tagged.keys() | equity.keys() | incl.keys()):
            if end in tagged:
                out[end] = tagged[end]
            elif end in equity and end in incl:
                value = incl[end].value - equity[end].value
                out[end] = Fact(end, value, "equity_including_nci - stockholders_equity", "S9")
            else:
                out[end] = Fact(end, 0.0, "not reported", "S9")
        return out

    def book_equity(self) -> Series:
        """Stockholders' equity; else equity incl. NCI - minority interest (DATA.md rule)."""
        out = self.concept("stockholders_equity")
        minority = self.minority_interest()
        for end, fact in self.concept("equity_including_nci").items():
            if end not in out:
                mi = minority[end]
                out[end] = Fact(
                    end,
                    fact.value - mi.value,
                    "equity_including_nci - minority_interest",
                    mi.substitution,
                )
        return dict(sorted(out.items()))

    def pension_liability(self) -> Series:
        """Net unfunded pension liability, positive. Tag; else -funded status, floored at 0.

        The floor follows SPEC.md's bridge, which deducts *unfunded* pensions only: an
        overfunded plan (JPM: +$8.9B funded status) isn't added back as an asset.
        Missing years stay missing here; the EV → equity bridge treats them as 0 (S4).
        """
        out = self.concept("pension_liability")
        for end, fact in self.concept("pension_funded_status").items():
            if end not in out:
                out[end] = Fact(end, max(0.0, -fact.value), f"-{fact.source}")
        return dict(sorted(out.items()))


def slim(raw: dict[str, Any]) -> dict[str, Any]:
    """Company facts reduced to what `CompanyFacts` reads: the us-gaap tags in `CONCEPTS`
    and their 10-K records. The backtest holds hundreds of companies in memory at once."""
    tags = {tag for names in CONCEPTS.values() for tag in names}
    gaap = raw.get("facts", {}).get("us-gaap", {})
    kept: dict[str, Any] = {}
    for tag in tags & gaap.keys():
        units = {
            unit: [r for r in records if r.get("form") in ANNUAL_FORMS]
            for unit, records in gaap[tag].get("units", {}).items()
        }
        kept[tag] = {"units": units}
    return {"cik": raw.get("cik"), "entityName": raw.get("entityName"), "facts": {"us-gaap": kept}}


def sec_user_agent() -> str:
    ua = os.environ.get("SEC_USER_AGENT", "").strip()
    if not ua:
        raise RuntimeError(
            'SEC_USER_AGENT is not set. SEC requires a contact, e.g. "fair-value you@example.com".'
        )
    return ua


class EdgarClient:
    """Fetches company facts with the required User-Agent, under 10 requests/second,
    caching each response under <cache_root>/edgar/<run_date>/."""

    FACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json"
    TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
    MIN_INTERVAL = 0.11  # seconds between requests

    def __init__(self, run_date: date, cache_root: Path = Path("data/raw")) -> None:
        self._dir = cache_root / "edgar" / run_date.isoformat()
        self._http = httpx.Client(
            headers={"User-Agent": sec_user_agent()}, timeout=30, follow_redirects=True
        )
        self._last = 0.0

    def _get_json(self, url: str, cache_name: str) -> Any:
        path = self._dir / cache_name
        if path.exists():
            return json.loads(path.read_text(encoding="utf-8"))
        wait = self.MIN_INTERVAL - (time.monotonic() - self._last)
        if wait > 0:
            time.sleep(wait)
        resp = self._http.get(url)
        self._last = time.monotonic()
        resp.raise_for_status()
        self._dir.mkdir(parents=True, exist_ok=True)
        path.write_text(resp.text, encoding="utf-8")
        return resp.json()

    def company_facts(self, cik: int) -> CompanyFacts:
        return CompanyFacts(self.company_facts_raw(cik))

    def company_facts_raw(self, cik: int) -> dict[str, Any]:
        return self._get_json(self.FACTS_URL.format(cik=cik), f"CIK{cik:010d}.json")

    def ticker_ciks(self) -> dict[str, int]:
        raw = self._get_json(self.TICKERS_URL, "company_tickers.json")
        return {v["ticker"]: int(v["cik_str"]) for v in raw.values()}

    def close(self) -> None:
        self._http.close()
