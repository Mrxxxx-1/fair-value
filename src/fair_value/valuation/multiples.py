"""Sector multiples leg. SPEC.md, "Sector multiples".

- Peer set: other S&P 500 names in the same GICS sub-industry; with fewer than 5
  names, widen to the 6-digit industry (data/gics.py), then to the sector.
- On each peer, trailing P/E and EV/EBITDA from normalized earnings; the peer
  statistic is the median. Apply the medians to the company's own normalized
  diluted EPS and normalized EBITDA; EV goes to equity through the same bridge as
  the DCF. The leg's value is the median of the applicable per-share results.
- Normalized EBIT <= 0: EV/Sales replaces EV/EBITDA, peers are restricted to EBIT
  margins within 5 pp of the company's, and the leg is the EV/Sales result alone.

Readings of the text: the 5-name count is of companies, before dropping peers
without a usable multiple; a peer's multiple is usable only when its denominator
is positive; a company result applies only when its own EPS / EBITDA is positive.
The EV/Sales margin band applies after widening, which doesn't run again (C11).
A leg left with no value is combined as not positive (C10).
"""

from collections.abc import Sequence
from dataclasses import dataclass
from statistics import median
from typing import Literal

from fair_value.config import Parameters
from fair_value.valuation.bridge import BridgeInputs, EquityBridge, equity_bridge
from fair_value.valuation.common import at_most

Level = Literal["sub-industry", "industry", "sector"]


@dataclass(frozen=True)
class PeerMetrics:
    ticker: str
    cik: int  # identifies the company across share classes (GOOGL/GOOG)
    sub_industry: str
    industry_code: str
    sector: str
    pe: float | None  # price / normalized EPS; None unless EPS > 0
    ev_ebitda: float | None  # EV / normalized EBITDA; None unless EBITDA > 0
    ev_sales: float | None  # EV / latest revenue; None unless revenue > 0
    ebit_margin: float  # normalized EBIT margin
    substitutions: tuple[str, ...] = ()  # behind the peer's EV (S4, S9, S10, S11)


def enterprise_value(price: float, claims: BridgeInputs) -> float:
    """Market value of equity plus the bridge's claims: the bridge run in reverse."""
    mi = claims.minority_interest.value
    net_debt = claims.debt.value - claims.cash.value
    return (
        price * claims.diluted_shares
        + net_debt
        + (claims.leases or 0.0)
        + (claims.pension or 0.0)
        + mi
    )


def _claim_substitutions(claims: BridgeInputs) -> tuple[str, ...]:
    subs = [claims.debt.substitution, claims.cash.substitution]
    if claims.leases is None or claims.pension is None:
        subs.append("S4")
    if claims.minority_interest.substitution is not None:
        subs.append(claims.minority_interest.substitution)
    return tuple(subs)


def peer_metrics(
    ticker: str,
    cik: int,
    sub_industry: str,
    industry_code: str,
    sector: str,
    price: float,
    eps: float,
    ebitda: float,
    revenue: float,
    ebit_margin: float,
    claims: BridgeInputs,
) -> PeerMetrics:
    """A peer's trailing multiples on its normalized earnings."""
    ev = enterprise_value(price, claims)
    return PeerMetrics(
        ticker,
        cik,
        sub_industry,
        industry_code,
        sector,
        price / eps if eps > 0 else None,
        ev / ebitda if ebitda > 0 else None,
        ev / revenue if revenue > 0 else None,
        ebit_margin,
        _claim_substitutions(claims),
    )


@dataclass(frozen=True)
class PeerSet:
    level: Level
    peers: tuple[PeerMetrics, ...]


def peer_set(
    cik: int,
    sub_industry: str,
    industry_code: str,
    sector: str,
    universe: Sequence[PeerMetrics],
    params: Parameters,
) -> PeerSet:
    """Other companies in the sub-industry; widened to the industry, then the sector,
    while fewer than `peer_set_min`. The sector set is used even when it is smaller.

    Companies are told apart by CIK: the company's other share classes are excluded,
    and a peer with two share classes counts once (its first-listed class)."""
    seen: set[int] = {cik}
    others: list[PeerMetrics] = []
    for p in universe:
        if p.cik not in seen:
            seen.add(p.cik)
            others.append(p)
    levels: tuple[tuple[Level, list[PeerMetrics]], ...] = (
        ("sub-industry", [p for p in others if p.sub_industry == sub_industry]),
        ("industry", [p for p in others if p.industry_code == industry_code]),
        ("sector", [p for p in others if p.sector == sector]),
    )
    for level, peers in levels:
        if len(peers) >= params.peer_set_min or level == "sector":
            return PeerSet(level, tuple(peers))
    raise AssertionError("unreachable")


@dataclass(frozen=True)
class Multiples:
    peer_set: PeerSet
    method: Literal["P/E + EV/EBITDA", "EV/Sales"]
    peers_used: dict[str, tuple[str, ...]]  # multiple → tickers in its median
    medians: dict[str, float]  # multiple → peer median
    per_share: dict[str, float]  # multiple → the company's per-share result
    bridges: dict[str, EquityBridge]  # EV-based multiples → their equity bridge
    value: float | None  # median of the per-share results; None when none apply
    notes: tuple[str, ...]


def _median_of(peers: Sequence[PeerMetrics], attr: str) -> tuple[float | None, tuple[str, ...]]:
    usable = [(p.ticker, getattr(p, attr)) for p in peers if getattr(p, attr) is not None]
    if not usable:
        return None, ()
    return float(median(v for _, v in usable)), tuple(t for t, _ in usable)


def multiples(
    cik: int,
    sub_industry: str,
    industry_code: str,
    sector: str,
    eps: float,
    ebitda: float,
    ebit: float,
    revenue: float,
    ebit_margin: float,
    claims: BridgeInputs,
    universe: Sequence[PeerMetrics],
    params: Parameters,
) -> Multiples:
    """The multiples leg for one company. `eps`, `ebitda`, `ebit` and `ebit_margin` are
    normalized; `revenue` is the latest revenue behind normalized EBIT."""
    peers = peer_set(cik, sub_industry, industry_code, sector, universe, params)
    used: dict[str, tuple[str, ...]] = {}
    medians: dict[str, float] = {}
    per_share: dict[str, float] = {}
    bridges: dict[str, EquityBridge] = {}
    notes: list[str] = []

    if ebit <= 0:
        band = params.ev_sales_margin_band
        close = [p for p in peers.peers if at_most(abs(p.ebit_margin - ebit_margin), band)]
        m, tickers = _median_of(close, "ev_sales")
        if m is None:
            notes.append(f"EV/Sales: no peer within {band:.0%} of EBIT margin {ebit_margin:.1%}")
        elif len(tickers) < params.ev_sales_min_peers:  # C27: a one-peer median isn't a leg
            used["EV/Sales"] = tickers
            notes.append(
                f"C27: EV/Sales needs {params.ev_sales_min_peers} peers in the band; "
                f"only {', '.join(tickers)}"
            )
        else:
            used["EV/Sales"], medians["EV/Sales"] = tickers, m
            bridges["EV/Sales"] = equity_bridge(m * revenue, claims)
            per_share["EV/Sales"] = bridges["EV/Sales"].per_share
        value = per_share.get("EV/Sales")
        return Multiples(peers, "EV/Sales", used, medians, per_share, bridges, value, tuple(notes))

    pe, pe_tickers = _median_of(peers.peers, "pe")
    if pe is None:
        notes.append("P/E: no peer with positive normalized EPS")
    else:
        used["P/E"], medians["P/E"] = pe_tickers, pe
        if eps > 0:
            per_share["P/E"] = pe * eps
        else:
            notes.append("P/E: normalized EPS not positive; not applied")
    ev_ebitda, ebitda_tickers = _median_of(peers.peers, "ev_ebitda")
    if ev_ebitda is None:
        notes.append("EV/EBITDA: no peer with positive normalized EBITDA")
    else:
        used["EV/EBITDA"], medians["EV/EBITDA"] = ebitda_tickers, ev_ebitda
        if ebitda > 0:
            bridges["EV/EBITDA"] = equity_bridge(ev_ebitda * ebitda, claims)
            per_share["EV/EBITDA"] = bridges["EV/EBITDA"].per_share
        else:
            notes.append("EV/EBITDA: normalized EBITDA not positive; not applied")
    value = float(median(per_share.values())) if per_share else None
    return Multiples(
        peers, "P/E + EV/EBITDA", used, medians, per_share, bridges, value, tuple(notes)
    )
