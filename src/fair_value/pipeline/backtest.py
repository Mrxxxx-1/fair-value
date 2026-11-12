"""Backtest: the live screen run as of every quarter-end, with forward 12-month returns.

Rules: docs/DATA.md, "Backtest substitutions" (B1-B7). Per as-of date D:

1. Members: today's S&P 500 list with every Wikipedia change effective after D undone
   (`universe.members_as_of`).
2. Coverage (B7): a continuing member is covered when yfinance has a close before D. A
   removed member also needs a CIK and GICS strings from a past Wikipedia revision, the
   same CIK in SEC's current ticker map (so the ticker's price history is the same
   company's), and GICS strings the 2023 map knows. Every other member is a coverage
   gap, counted and listed per date; nothing is dropped silently.
3. Screen: `run.screen` over the covered members, with EDGAR facts filed on or before D
   and yfinance data cut before D (`history.as_of_raw`).
4. Returns: each covered member's total return from the last close before D to the last
   close before D + 12 months. The picks (undervalued rows) are equal-weighted and
   compared with ^SP500TR, ^GSPC and the equal-weighted covered universe.

Fetching and caching live in `run_backtest`; the rest is pure.
"""

import json
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import date, timedelta
from io import StringIO
from pathlib import Path
from statistics import mean
from typing import Literal

import pandas as pd

from fair_value.config import Parameters
from fair_value.data import history as hist
from fair_value.data import yf
from fair_value.data.edgar import CompanyFacts, EdgarClient, slim
from fair_value.data.gics import SUB_INDUSTRIES
from fair_value.data.universe import (
    CIK_OVERRIDES,
    Change,
    Constituent,
    Listed,
    cik_flags,
    fetch_changes_table,
    fetch_revision_table,
    fetch_wikipedia_table,
    members_as_of,
    parse_changes,
    parse_constituents,
    parse_snapshot,
)
from fair_value.pipeline import company as pc
from fair_value.pipeline.run import Progress, Review, screen
from fair_value.screen.routing import Model

WIKIPEDIA_UA = "fair-value-backtest/0.1 (research script)"  # not SEC: no contact address
BENCHMARK = "^SP500TR"  # S&P 500 total return: the picks' returns include dividends
PRICE_INDEX = "^GSPC"
MODELS: tuple[Model, ...] = ("operating", "financial", "utility", "reit")


def quarter_ends(start: date, end: date) -> list[date]:
    """Calendar quarter-ends from `start` through `end`, both included when they are one."""
    out: list[date] = []
    year, quarter = start.year, (start.month - 1) // 3
    while True:
        month = 3 * (quarter + 1)
        day = 31 if month in (3, 12) else 30
        when = date(year, month, day)
        if when > end:
            return out
        if when >= start:
            out.append(when)
        quarter += 1
        if quarter == 4:
            year, quarter = year + 1, 0


add_months = hist.add_months


# ---- coverage (B7) ----

Status = Literal["covered", "gap"]


@dataclass(frozen=True)
class Member:
    ticker: str
    name: str
    status: Status
    source: str  # "today's list" or "revision <date>"
    reason: str | None = None  # why it is a gap
    constituent: Constituent | None = None


def removal_after(changes: Iterable[Change], ticker: str, as_of: date) -> date | None:
    """The first date after `as_of` on which `ticker` left the index."""
    dates = [c.effective for c in changes if c.removed == ticker and c.effective > as_of]
    return min(dates, default=None)


def listed_row(
    snapshots: dict[date, dict[str, Listed]], ticker: str, as_of: date, removed: date | None
) -> tuple[date, Listed] | None:
    """The removed member's row in the latest quarter-end revision while it was still in
    the index (from `as_of` up to its removal): the GICS strings closest to today's map."""
    found = [
        (when, rows[ticker])
        for when, rows in snapshots.items()
        if ticker in rows and when >= as_of and (removed is None or when < removed)
    ]
    return max(found, key=lambda x: x[0], default=None)


def gics_problem(sector: str, sub_industry: str) -> str | None:
    entry = SUB_INDUSTRIES.get(sub_industry)
    if entry is None:
        return f"GICS sub-industry {sub_industry!r} not in the 2023 map"
    if entry.sector != sector:
        return f"GICS sector {sector!r} differs from the map's {entry.sector!r}"
    return None


def coverage(
    as_of: date,
    members: dict[str, str],
    current: dict[str, Constituent],
    changes: list[Change],
    snapshots: dict[date, dict[str, Listed]],
    sec_ciks: dict[str, int],
    has_price: Callable[[str, date], bool],
) -> list[Member]:
    """Each member at `as_of`, covered or a gap with the reason (B7)."""
    out: list[Member] = []
    for ticker, name in sorted(members.items()):
        removed = removal_after(changes, ticker, as_of)
        # a ticker that leaves the index after the date is a removed member there, even
        # when today's list holds it again: it may be a later holder of a recycled ticker
        # (DD: E.I. du Pont in 2016, today DuPont de Nemours under another CIK)
        c = current.get(ticker) if removed is None else None
        source = "today's list"
        if c is None:
            found = listed_row(snapshots, ticker, as_of, removed)
            if found is None:
                out.append(Member(ticker, name, "gap", "-", "not in any revision while a member"))
                continue
            when, row = found
            source = f"revision {when}"
            symbol = ticker.replace(".", "-")
            reason = gics_problem(row.sector, row.sub_industry)
            if row.cik is None:
                reason = "no CIK in the revision"
            elif symbol not in sec_ciks and ticker not in sec_ciks:
                reason = "ticker not in SEC's current map (delisted or renamed)"
            elif sec_ciks.get(symbol, sec_ciks.get(ticker)) != row.cik:
                now = sec_ciks.get(symbol, sec_ciks.get(ticker))
                reason = f"ticker now held by another filer (CIK {now}, was {row.cik})"
            if reason is not None:
                out.append(Member(ticker, row.name, "gap", source, reason))
                continue
            assert row.cik is not None
            cik = CIK_OVERRIDES.get(ticker, row.cik)
            c = Constituent(ticker, row.name, row.sector, row.sub_industry, cik, row.cik)
        if not has_price(c.yf_symbol, as_of):
            out.append(Member(ticker, c.name, "gap", source, f"no yfinance close before {as_of}"))
            continue
        out.append(Member(ticker, c.name, "covered", source, None, c))
    return out


# ---- per-date results ----


@dataclass
class DateResult:
    as_of: date
    end: date  # as_of + 12 months, or the last price date when partial
    complete: bool  # the 12-month window has ended
    members: list[Member]
    rows: list[pc.Row]
    returns: dict[str, float | None]  # covered tickers' forward total returns
    benchmark: float | None  # ^SP500TR
    price_index: float | None  # ^GSPC
    treasury: float | None = None
    error: str | None = None  # the date could not be screened (e.g. no ^TNX close)

    @property
    def covered(self) -> list[Member]:
        return [m for m in self.members if m.status == "covered"]

    @property
    def gaps(self) -> list[Member]:
        return [m for m in self.members if m.status == "gap"]

    @property
    def picks(self) -> list[pc.Row]:
        return [r for r in self.rows if r.undervalued]

    def mean_return(self, tickers: Iterable[str]) -> float | None:
        values = [v for t in tickers if (v := self.returns.get(t)) is not None]
        return mean(values) if values else None

    def model_of(self) -> dict[str, Model | None]:
        return {r.ticker: r.model for r in self.rows}

    def pick_return(self, model: Model | None = None) -> float | None:
        return self.mean_return(r.ticker for r in self.picks if model in (None, r.model))

    def universe_return(self, model: Model | None = None) -> float | None:
        models = self.model_of()
        return self.mean_return(
            m.ticker for m in self.covered if model is None or models.get(m.ticker) == model
        )


@dataclass(frozen=True)
class Summary:
    """Averages over complete dates that had picks (the partial last date is left out)."""

    label: str
    dates: int  # complete dates with at least one pick with a return
    picks: float  # average picks per such date
    pick_return: float | None
    hit_benchmark: float | None  # share of dates beating ^SP500TR
    excess_benchmark: float | None
    hit_universe: float | None  # share of dates beating the covered universe
    excess_universe: float | None


def summarize(results: list[DateResult], model: Model | None = None) -> Summary:
    rows = []
    for r in results:
        if not r.complete or r.error:
            continue
        pick = r.pick_return(model)
        if pick is None:
            continue
        n = sum(1 for p in r.picks if model in (None, p.model))
        rows.append((n, pick, r.benchmark, r.universe_return(model)))
    label = "all models" if model is None else model
    if not rows:
        return Summary(label, 0, 0.0, None, None, None, None, None)
    vs_b = [p - b for _, p, b, _ in rows if b is not None]
    vs_u = [p - u for _, p, _, u in rows if u is not None]
    return Summary(
        label,
        len(rows),
        mean(n for n, *_ in rows),
        mean(p for _, p, _, _ in rows),
        mean(x > 0 for x in vs_b) if vs_b else None,
        mean(vs_b) if vs_b else None,
        mean(x > 0 for x in vs_u) if vs_u else None,
        mean(vs_u) if vs_u else None,
    )


BACKTEST_NOTES = {
    "operating": ("B1", "B2", "B3"),
    "reit": ("B3",),
    "utility": ("B2", "B3", "B4"),  # the P/E leg uses the operating normalized EPS
    "financial": (),
}


def tag_row(row: pc.Row, member: Member, factor: float) -> None:
    """Record the backtest substitutions behind a row (DATA.md, "Backtest substitutions")."""
    subs = [*BACKTEST_NOTES.get(row.model or "", ()), "B5"]
    if factor != 1.0:
        subs.append("B6")
        row.notes.append(f"B6: prices and dividends x{factor:g} for splits after the as-of date")
    row.notes.append(f"B5: GICS from {member.source}")
    for s in subs:
        if s not in row.substitutions:
            row.substitutions.append(s)


def screen_date(
    as_of: date,
    members: list[Member],
    facts_raw: Callable[[int], dict | None],
    histories: Callable[[str], pd.DataFrame | None],
    gspc: pd.DataFrame,
    tnx: pd.DataFrame,
    benchmark: pd.DataFrame,
    last_price_day: date,
    params: Parameters,
    progress: Progress = lambda _: None,
    review: Review | None = None,
) -> DateResult:
    """The screen as of one date and the 12 months after it."""
    end = add_months(as_of, params.backtest_forward_months)
    complete = end <= last_price_day
    window_end = end if complete else last_price_day + timedelta(days=1)  # through that day
    stale = params.backtest_stale_days
    by_ticker = {m.ticker: m for m in members if m.constituent is not None}
    covered = [m.constituent for m in members if m.constituent is not None]
    returns: dict[str, float | None] = {}
    for c in covered:
        h = histories(c.yf_symbol)
        returns[c.ticker] = None if h is None else hist.forward_return(h, as_of, window_end, stale)
    bench = hist.forward_return(benchmark, as_of, window_end, stale)
    price_idx = hist.forward_return(gspc, as_of, window_end, stale)
    shown_end = end if complete else last_price_day
    result = DateResult(as_of, shown_end, complete, members, [], returns, bench, price_idx)
    try:
        market = pc.market_inputs(hist.as_of_market(gspc, tnx, as_of, stale), as_of, params)
    except ValueError as stop:  # no ^TNX close before the date
        result.error = str(stop)
        return result
    result.treasury = market.treasury
    factors: dict[str, float] = {}

    def load(c: Constituent) -> tuple[CompanyFacts, yf.YfRaw]:
        raw = facts_raw(c.cik)
        h = histories(c.yf_symbol)
        if raw is None or h is None:
            raise RuntimeError("no EDGAR facts" if raw is None else "no price history")
        factors[c.ticker] = hist.split_factor(h, as_of)
        return CompanyFacts(raw, as_of=as_of), hist.as_of_raw(
            h, as_of, params.backtest_dividend_months, stale
        )

    rows = screen(covered, load, market, params, progress, review)
    for row in rows:
        tag_row(row, by_ticker[row.ticker], factors.get(row.ticker, 1.0))
    result.rows = rows
    return result


# ---- fetch, cache, run ----


@dataclass
class BacktestResult:
    data_date: date  # the snapshot: prices before it, EDGAR and Wikipedia fetched then
    params: Parameters
    dates: list[DateResult]
    summaries: list[Summary] = field(default_factory=list)
    revisions: dict[date, int] = field(default_factory=dict)  # as-of date -> revision id
    rebuilt_vs_revision: dict[date, tuple[int, int]] = field(default_factory=dict)


def _cached_table(path: Path, fetch: Callable[[], pd.DataFrame]) -> pd.DataFrame:
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        fetch().to_csv(path, index=False)
    return pd.read_csv(StringIO(path.read_text(encoding="utf-8")))


def data_date_for(cache_root: Path, today: date) -> date:
    """The latest backtest snapshot already cached, else today."""
    root = cache_root / "backtest"
    found = sorted(p.name for p in root.iterdir() if p.is_dir()) if root.exists() else []
    for name in reversed(found):
        try:
            return date.fromisoformat(name)
        except ValueError:
            continue
    return today


def run_backtest(
    start: date,
    end: date,
    data_date: date,
    params: Parameters | None = None,
    cache_root: Path = Path("data/raw"),
    progress: Progress = lambda _: None,
) -> BacktestResult:
    params = params or Parameters()
    root = cache_root / "backtest" / data_date.isoformat()
    wiki = root / "wikipedia"
    dates = quarter_ends(start, end)
    # every quarter-end revision up to the data date: a removed member's B5 row is the
    # latest one while it was a member, which can lie after `end`
    revision_dates = quarter_ends(start, data_date - timedelta(days=1))

    current_table = _cached_table(wiki / "current.csv", lambda: fetch_wikipedia_table(WIKIPEDIA_UA))
    current = {c.ticker: c for c in parse_constituents(current_table)}
    changes = parse_changes(
        _cached_table(wiki / "changes.csv", lambda: fetch_changes_table(WIKIPEDIA_UA))
    )
    revisions: dict[date, int] = {}
    snapshots: dict[date, dict[str, Listed]] = {}
    for d in revision_dates:
        path = wiki / f"revision_{d}.csv"
        if not path.exists():
            progress(f"Wikipedia revision as of {d}")
            revid, table = fetch_revision_table(d, WIKIPEDIA_UA)
            path.parent.mkdir(parents=True, exist_ok=True)
            table.to_csv(path, index=False)
            (wiki / f"revision_{d}.id").write_text(str(revid), encoding="utf-8")
        snapshots[d] = parse_snapshot(pd.read_csv(path))
        id_path = wiki / f"revision_{d}.id"
        if id_path.exists():
            revisions[d] = int(id_path.read_text(encoding="utf-8"))

    names = {t: c.name for t, c in current.items()}
    members_by_date = {d: members_as_of(names, changes, d) for d in dates}

    # EDGAR: the latest company facts hold every past filing with its date
    edgar = EdgarClient(data_date, root)
    slim_dir = root / "edgar_slim"
    slim_dir.mkdir(parents=True, exist_ok=True)
    try:
        sec_ciks = edgar.ticker_ciks()
        no_price = lambda _symbol, _as_of: True  # noqa: E731 (prices checked below)
        candidates: dict[str, Constituent] = {}
        for d in dates:
            for m in coverage(
                d, members_by_date[d], current, changes, snapshots, sec_ciks, no_price
            ):
                if m.constituent is not None:
                    candidates.setdefault(m.constituent.yf_symbol, m.constituent)

        prices = root / "prices"
        histories: dict[str, pd.DataFrame | None] = {}
        for i, (symbol, _) in enumerate(sorted(candidates.items()), 1):
            path = prices / f"{symbol}.csv"
            if not path.exists():
                progress(f"prices [{i}/{len(candidates)}] {symbol}")
                try:
                    hist.save(hist.fetch_history(symbol, data_date - timedelta(days=1)), path)
                except Exception as error:  # an empty or failed fetch is a coverage gap
                    progress(f"  {symbol}: {error}")
                    hist.save(pd.DataFrame(columns=list(hist.COLUMNS)), path)
            frame = hist.load(path)
            histories[symbol] = frame if not frame.empty else None
        index: dict[str, pd.DataFrame] = {}
        for symbol in (PRICE_INDEX, BENCHMARK, "^TNX"):
            path = prices / f"{symbol}.csv"
            if not path.exists():
                hist.save(hist.fetch_index(symbol, data_date - timedelta(days=1)), path)
            index[symbol] = hist.load(path)

        facts: dict[int, dict | None] = {}
        for i, c in enumerate(sorted(candidates.values(), key=lambda c: c.cik), 1):
            if c.cik in facts:
                continue
            path = slim_dir / f"CIK{c.cik:010d}.json"
            if not path.exists():
                progress(f"EDGAR [{i}/{len(candidates)}] {c.ticker}")
                try:
                    raw = edgar.company_facts_raw(c.cik)
                except Exception as error:  # e.g. a CIK with no company facts
                    progress(f"  {c.ticker}: {error}")
                    facts[c.cik] = None
                    continue
                path.write_text(json.dumps(slim(raw)), encoding="utf-8")
            facts[c.cik] = json.loads(path.read_text(encoding="utf-8"))
    finally:
        edgar.close()

    stale = params.backtest_stale_days

    def has_price(symbol: str, as_of: date) -> bool:
        return hist.traded_before(histories.get(symbol), as_of, stale)

    def review(c: Constituent, f: CompanyFacts) -> list[str]:
        return cik_flags(c, sec_ciks, len(f.concept("revenue")))

    # prices before the data date only: a row on it can be an intraday quote
    last_price_day = hist.last_day_before(index[BENCHMARK], data_date)
    assert last_price_day is not None
    results: list[DateResult] = []
    rebuilt: dict[date, tuple[int, int]] = {}
    for d in dates:
        members = coverage(d, members_by_date[d], current, changes, snapshots, sec_ciks, has_price)
        rebuilt[d] = (len(members_by_date[d]), len(snapshots.get(d, {})))
        progress(f"as of {d}: {sum(m.status == 'covered' for m in members)} covered")
        results.append(
            screen_date(
                d,
                members,
                facts.get,
                histories.get,
                index[PRICE_INDEX],
                index["^TNX"],
                index[BENCHMARK],
                last_price_day,
                params,
                review=review,
            )
        )
    summaries = [summarize(results)] + [summarize(results, m) for m in MODELS]
    return BacktestResult(data_date, params, results, summaries, revisions, rebuilt)
