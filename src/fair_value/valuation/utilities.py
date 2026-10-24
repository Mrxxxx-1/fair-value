"""Utilities (GICS 55): dividend discount, cross-checked with sector P/E. SPEC.md,
"Utilities".

    g   = minimum(7-year median dividend growth, 2.5%)
    DDM = next year's dividend per share / (cost of equity - g)

g must sit at least 3 percentage points below the cost of equity. A utility with
no dividend has no DDM value. The multiples value is the sector-median trailing P/E
on the utility's normalized EPS (operating-company normalization). Combining the
two is screen.combine.combine_utility.

The 7-year median is of the 7 annual growth rates in the 8 consecutive fiscal years
of dividends per share ending at the latest year. When g isn't 3 points below the
cost of equity the dividend leg is empty (g isn't lowered to fit; C22). When the 7 rates
can't be formed, the dividend leg is empty, not `no fair value` (C14).
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from itertools import pairwise
from statistics import median

from fair_value.config import Parameters
from fair_value.valuation.common import NoFairValue, at_most, last_n, median_of
from fair_value.valuation.multiples import PeerMetrics


@dataclass(frozen=True)
class DividendDiscount:
    growth_rates: dict[date, float]  # annual DPS growth, keyed by the later year
    median_growth: float | None
    growth: float | None  # g after the 2.5% cap
    cost_of_equity: float
    next_dividend: float | None  # yfinance dividendRate
    value: float | None  # None when there is no DDM value
    reason: str | None = None


def dividend_discount(
    dividends_per_share: Mapping[date, float],
    latest_end: date,
    next_dividend: float | None,
    cost_of_equity: float,
    params: Parameters,
) -> DividendDiscount:
    """DDM value per share, or no value with the reason."""
    if next_dividend is None or next_dividend <= 0:
        return DividendDiscount(
            {}, None, None, cost_of_equity, next_dividend, None, "no dividend: no DDM value"
        )
    # C14: without 7 growth rates (short history, a gap, a zero year) the dividend leg
    # is empty; the window isn't shortened and growth isn't computed across a zero.
    try:
        years = last_n(
            dividends_per_share,
            params.utility_dividend_growth_years + 1,
            "dividends per share",
            latest_end,
        )
    except NoFairValue as missing:
        return DividendDiscount(
            {}, None, None, cost_of_equity, next_dividend, None, f"C14: {missing}"
        )
    if any(dps <= 0 for _, dps in years):
        reason = "C14: a non-positive dividend in the window; no growth across it"
        return DividendDiscount({}, None, None, cost_of_equity, next_dividend, None, reason)
    rates = {b: v_b / v_a - 1 for (_, v_a), (b, v_b) in pairwise(years)}
    mid = median_of(list(rates.values()))
    growth = min(mid, params.utility_growth_cap)
    if not at_most(params.utility_min_spread, cost_of_equity - growth):
        reason = f"g {growth:.4f} not 3 points below cost of equity {cost_of_equity:.4f}"
        return DividendDiscount(rates, mid, growth, cost_of_equity, next_dividend, None, reason)
    value = next_dividend / (cost_of_equity - growth)
    return DividendDiscount(rates, mid, growth, cost_of_equity, next_dividend, value)


@dataclass(frozen=True)
class SectorPe:
    peers_used: tuple[str, ...]
    median_pe: float | None
    value: float | None
    reason: str | None = None


def sector_pe_value(cik: int, sector: str, eps: float, universe: Sequence[PeerMetrics]) -> SectorPe:
    """Sector-median trailing P/E (peers' normalized earnings) x normalized EPS. Other
    companies in the sector, one per CIK; a peer counts when its EPS is positive."""
    seen: set[int] = {cik}
    usable: list[tuple[str, float]] = []
    for p in universe:
        if p.sector == sector and p.cik not in seen:
            seen.add(p.cik)
            if p.pe is not None:
                usable.append((p.ticker, p.pe))
    if not usable:
        return SectorPe((), None, None, "no sector peer with positive normalized EPS")
    m = float(median(v for _, v in usable))
    tickers = tuple(t for t, _ in usable)
    if eps <= 0:
        return SectorPe(tickers, m, None, "normalized EPS not positive")
    return SectorPe(tickers, m, m * eps)
