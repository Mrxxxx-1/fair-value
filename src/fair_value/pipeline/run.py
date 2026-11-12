"""The full screen: fetch (or read from the run-date cache), value, rank.

Raw provider data goes to data/raw/<source>/<run date>/ (DATA.md, "Caching and
keys"), so a re-run on the same date never refetches. Steps:

1. S&P 500 constituents from Wikipedia; `gics.check_constituents` stops the run on
   any unknown sub-industry string or sector mismatch.
2. Per constituent: EDGAR company facts and yfinance data, then pass 1
   (`company.prepare`).
3. Pass 2: value every company against everyone's peer metrics; rank undervalued
   names by discount, largest first.
"""

from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import date
from io import StringIO
from pathlib import Path

import pandas as pd

from fair_value.config import Parameters
from fair_value.data import yf
from fair_value.data.edgar import CompanyFacts, EdgarClient, sec_user_agent
from fair_value.data.gics import check_constituents
from fair_value.data.universe import (
    Constituent,
    cik_flags,
    fetch_wikipedia_table,
    parse_constituents,
)
from fair_value.pipeline import company as pc
from fair_value.screen.routing import route
from fair_value.valuation.common import NoFairValue

Progress = Callable[[str], None]
# A constituent's EDGAR facts and yfinance data; raising drops that name, not the run.
Loader = Callable[[Constituent], tuple[CompanyFacts, yf.YfRaw]]
# CIK review notes for a constituent, given its facts (live run: universe.cik_flags).
Review = Callable[[Constituent, CompanyFacts], list[str]]


@dataclass(frozen=True)
class RunResult:
    run_date: date
    params: Parameters
    market: pc.MarketInputs
    rows: list[pc.Row]  # undervalued first by discount, then the rest by ticker


def _universe(run_date: date, cache_root: Path, user_agent: str) -> list[Constituent]:
    path = cache_root / "universe" / run_date.isoformat() / "sp500_wikipedia.csv"
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        fetch_wikipedia_table(user_agent).to_csv(path, index=False)
    return parse_constituents(pd.read_csv(StringIO(path.read_text(encoding="utf-8"))))


def _yf(symbol: str, run_date: date, cache_root: Path) -> yf.YfRaw:
    directory = cache_root / "yfinance" / run_date.isoformat() / symbol
    if directory.exists():
        raw = yf.load_raw(directory)
        if not (directory / "splits.csv").exists():  # cached before C24: fetch splits only
            splits = yf.fetch_splits(symbol)
            splits.to_csv(directory / "splits.csv")
            raw = replace(raw, splits=splits)
        return raw
    raw = yf.fetch(symbol, run_date)
    yf.save_raw(raw, directory)
    return raw


def _market(run_date: date, cache_root: Path) -> yf.MarketRaw:
    directory = cache_root / "yfinance" / run_date.isoformat() / "_market"
    if directory.exists():
        return yf.load_market(directory)
    market = yf.fetch_market(run_date)
    yf.save_market(market, directory)
    return market


def _sort(rows: list[pc.Row]) -> list[pc.Row]:
    passing = sorted((r for r in rows if r.undervalued), key=lambda r: -(r.discount or 0.0))
    rest = sorted((r for r in rows if not r.undervalued), key=lambda r: r.ticker)
    return passing + rest


def run(
    run_date: date,
    params: Parameters | None = None,
    cache_root: Path = Path("data/raw"),
    progress: Progress = lambda _: None,
) -> RunResult:
    params = params or Parameters()
    user_agent = sec_user_agent()
    constituents = _universe(run_date, cache_root, user_agent)
    check_constituents(constituents)  # stops the run on unknown GICS strings
    market = pc.market_inputs(_market(run_date, cache_root), run_date, params)

    edgar = EdgarClient(run_date, cache_root)
    try:
        sec_ciks = edgar.ticker_ciks()

        def load(c: Constituent) -> tuple[CompanyFacts, yf.YfRaw]:
            return edgar.company_facts(c.cik), _yf(c.yf_symbol, run_date, cache_root)

        def review(c: Constituent, facts: CompanyFacts) -> list[str]:
            return cik_flags(c, sec_ciks, len(facts.concept("revenue")))

        rows = screen(constituents, load, market, params, progress, review)
    finally:
        edgar.close()
    return RunResult(run_date, params, market, rows)


def screen(
    constituents: list[Constituent],
    load: Loader,
    market: pc.MarketInputs,
    params: Parameters,
    progress: Progress = lambda _: None,
    review: Review | None = None,
) -> list[pc.Row]:
    """Both passes over a universe, ranked: the live run and every backtest date."""
    data: dict[str, tuple[CompanyFacts, yf.YfRaw]] = {}
    prepared: dict[str, pc.Prepared] = {}
    rows: dict[str, pc.Row] = {}
    flags: dict[str, list[str]] = {}
    for i, c in enumerate(constituents, 1):
        progress(f"[{i}/{len(constituents)}] {c.ticker}")
        model = route(c.ticker, c.sub_industry, params)
        if model is None:
            rows[c.ticker] = pc.no_fair_value_row(c, None, None, "excluded (SPEC.md, Universe)")
            continue
        try:
            facts, raw = load(c)
        except Exception as error:  # a provider failure drops this name, not the run
            rows[c.ticker] = pc.no_fair_value_row(c, model, None, f"data fetch failed: {error}")
            continue
        if review is not None:
            flags[c.ticker] = review(c, facts)
        data[c.ticker] = (facts, raw)
        try:
            ready = pc.prepare(c, facts, raw, market, params)
        except NoFairValue as missing:
            rows[c.ticker] = pc.failed_row(c, model, facts, raw, market, str(missing), params)
            continue
        except Exception as error:  # malformed provider data for this name
            rows[c.ticker] = pc.failed_row(
                c, model, facts, raw, market, f"data error: {error!r}", params
            )
            continue
        if ready is not None:
            prepared[c.ticker] = ready

    peers = [p.peer for p in prepared.values() if p.peer is not None]
    reit_peers = [p.reit_peer for p in prepared.values() if p.reit_peer is not None]
    for ticker, prep in prepared.items():
        facts, raw = data[ticker]
        try:
            rows[ticker] = pc.value(prep, facts, raw, market, peers, reit_peers, params)
        except Exception as error:  # malformed provider data for this name
            c, model = prep.common.constituent, prep.common.model
            reason = f"data error: {error!r}"
            row = pc.no_fair_value_row(c, model, prep.common.price, reason)
            row.notes.extend(prep.common.split_notes + prep.common.revenue_notes)
            try:
                row.flags = pc.data_flags(
                    prep.common.fiscal_ends,
                    prep.common.revenue,
                    prep.common.revenue_rejected,
                    None,
                    None,
                    prep.common.shares,
                    None,
                    row.price,
                    params,
                )
            except Exception as flag_error:
                row.notes.append(f"flags not computed: {flag_error!r}")
            rows[ticker] = row
    for ticker, notes in flags.items():
        rows[ticker].notes.extend(f"CIK review: {n}" for n in notes)
    return _sort(list(rows.values()))
