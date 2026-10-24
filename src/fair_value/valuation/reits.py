"""REITs (GICS 60): sector price to FFO on synthetic FFO. SPEC.md, "REITs"; DATA.md S3.

    FFO           = net income + D&A - gains on sale of real estate   (S3)
    FFO per share = FFO / diluted shares
    fair value    = sector median trailing P/FFO x normalized FFO per share

Normalized FFO per share is the latest value when it sits within 20% of the 5-year
average, otherwise the 5-year average. Peers are the other S&P 500 REITs; their P/FFO
uses the same synthetic, normalized FFO (S3).

The 5-year average is the mean of the 5 fiscal years ending at the latest one, latest
included; "within 20%" is |latest / average - 1| <= 20% with a positive average.
Peers are equity REITs (industry group 6010, C15); their trailing P/FFO is the
current price over their normalized synthetic FFO per share (C16).
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from statistics import mean, median

from fair_value.config import Parameters
from fair_value.valuation.common import NoFairValue, at_most, last_n


@dataclass(frozen=True)
class Ffo:
    end: date
    value: float
    gains_adjusted: bool  # False when gains on property sales weren't broken out (S3)
    substitution: str = "S3"


def synthetic_ffo(
    net_income: Mapping[date, float],
    d_and_a: Mapping[date, float],
    gains_on_sale: Mapping[date, float],
) -> dict[date, Ffo]:
    """S3, per fiscal year with both net income and D&A. A year without a gains value
    uses net income + D&A, recorded as not gains-adjusted."""
    out: dict[date, Ffo] = {}
    for end in sorted(net_income.keys() & d_and_a.keys()):
        base = net_income[end] + d_and_a[end]
        if end in gains_on_sale:
            out[end] = Ffo(end, base - gains_on_sale[end], True)
        else:
            out[end] = Ffo(end, base, False)
    return out


@dataclass(frozen=True)
class NormalizedFfo:
    per_share: dict[date, float]  # the 5 fiscal years behind the average
    latest: float
    average: float
    rule: str  # "latest" or "5-year average"
    value: float
    notes: tuple[str, ...]
    substitution: str = "S3"


def normalized_ffo_per_share(
    ffo: Mapping[date, Ffo],
    diluted_shares: Mapping[date, float],
    latest_end: date,
    params: Parameters,
) -> NormalizedFfo:
    years = dict.fromkeys(ffo.keys() & diluted_shares.keys(), 0.0)
    ends = [d for d, _ in last_n(years, params.reit_ffo_years, "FFO per share", latest_end)]
    if any(diluted_shares[d] <= 0 for d in ends):
        raise NoFairValue("FFO per share: diluted shares not positive in the window")
    window = {d: ffo[d].value / diluted_shares[d] for d in ends}
    latest = window[latest_end]
    average = mean(window.values())
    within = average > 0 and at_most(abs(latest / average - 1), params.reit_ffo_band)
    notes = tuple(
        f"S3: {d} FFO not adjusted for gains on property sales"
        for d in window
        if not ffo[d].gains_adjusted
    )
    if within:
        return NormalizedFfo(window, latest, average, "latest", latest, notes)
    return NormalizedFfo(window, latest, average, "5-year average", average, notes)


@dataclass(frozen=True)
class ReitPeer:
    ticker: str
    cik: int
    p_ffo: float | None  # price / normalized FFO per share; None unless FFO > 0


def reit_peer(ticker: str, cik: int, price: float, normalized_ffo: float) -> ReitPeer:
    """Trailing P/FFO (C16): the current price over the peer's synthetic normalized FFO
    per share, the same measure the target's value uses. Non-positive FFO leaves the
    peer out of the median."""
    return ReitPeer(ticker, cik, price / normalized_ffo if normalized_ffo > 0 else None)


@dataclass(frozen=True)
class PriceToFfo:
    peers_used: tuple[str, ...]
    median_p_ffo: float
    normalized_ffo: float
    value: float
    substitution: str = "S3"


def price_to_ffo_value(cik: int, normalized_ffo: float, peers: Sequence[ReitPeer]) -> PriceToFfo:
    """Sector-median P/FFO of the other REITs (one per CIK) x normalized FFO per share.
    Non-positive normalized FFO has no positive value: no fair value (as C10)."""
    if normalized_ffo <= 0:
        raise NoFairValue(f"P/FFO: normalized FFO per share {normalized_ffo:.4f} not positive")
    seen: set[int] = {cik}
    usable: list[tuple[str, float]] = []
    for p in peers:
        if p.cik not in seen:
            seen.add(p.cik)
            if p.p_ffo is not None:
                usable.append((p.ticker, p.p_ffo))
    if not usable:
        raise NoFairValue("P/FFO: no peer REIT with positive normalized FFO")
    m = float(median(v for _, v in usable))
    return PriceToFfo(tuple(t for t, _ in usable), m, normalized_ffo, m * normalized_ffo)
