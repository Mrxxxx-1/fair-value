"""Sector multiples leg (SPEC.md, "Sector multiples"). Worked by hand."""

from datetime import date

import pytest

from fair_value.config import Parameters
from fair_value.data.edgar import Fact
from fair_value.valuation.bridge import BridgeInputs, Cash, Debt
from fair_value.valuation.multiples import (
    PeerMetrics,
    enterprise_value,
    multiples,
    peer_metrics,
    peer_set,
)

P = Parameters()
D = date(2025, 12, 31)
# debt 30, cash 10, no other claims, 10 shares: equity = EV - 20, per share / 10
CLAIMS = BridgeInputs(
    Debt(D, 30.0, "total debt tag"),
    Cash(D, 10.0, "cash, equivalents and short-term investments"),
    0.0,
    0.0,
    Fact(D, 0.0, "MinorityInterest"),
    10.0,
)
SUB, IND, SEC = "Soft Drinks & Non-alcoholic Beverages", "302010", "Consumer Staples"


KO_CIK = 21344


def peer(
    ticker, pe=None, ev_ebitda=None, ev_sales=None, margin=0.1, sub=SUB, ind=IND, sec=SEC, cik=None
):
    cik = cik if cik is not None else sum(ord(c) * 31**i for i, c in enumerate(ticker))
    return PeerMetrics(ticker, cik, sub, ind, sec, pe, ev_ebitda, ev_sales, margin)


def run(universe, eps=2.0, ebitda=30.0, ebit=20.0, revenue=100.0, margin=0.2):
    return multiples(KO_CIK, SUB, IND, SEC, eps, ebitda, ebit, revenue, margin, CLAIMS, universe, P)


def test_enterprise_value_and_peer_multiples():
    claims = BridgeInputs(
        Debt(D, 30.0, "total debt tag"),
        Cash(D, 10.0, "cash"),
        5.0,
        None,
        Fact(D, 2.0, "MinorityInterest"),
        10.0,
    )
    # 50 x 10 + (30 - 10) + 5 + 0 + 2 = 527
    assert enterprise_value(50.0, claims) == pytest.approx(527.0)
    m = peer_metrics("PEP", 77476, SUB, IND, SEC, 50.0, 4.0, 50.0, 0.0, 0.15, claims)
    assert (m.pe, m.ev_ebitda, m.ev_sales) == (12.5, pytest.approx(10.54), None)
    assert m.substitutions == ("S10", "S11", "S4")  # pension not reported
    loss = peer_metrics("X", 1, SUB, IND, SEC, 50.0, -1.0, 0.0, 100.0, -0.05, claims)
    assert (loss.pe, loss.ev_ebitda, loss.ev_sales) == (None, None, pytest.approx(5.27))


class TestPeerSet:
    def test_sub_industry_when_five_names(self):
        universe = [peer("KO", cik=KO_CIK)] + [peer(t) for t in ("A", "B", "C", "D", "E")]
        s = peer_set(KO_CIK, SUB, IND, SEC, universe, P)
        assert (s.level, len(s.peers)) == ("sub-industry", 5)  # KO itself excluded

    def test_widens_to_industry_then_sector(self):
        universe = [peer(t) for t in ("A", "B", "C")] + [
            peer("X", sub="Brewers"),
            peer("Y", sub="Distillers & Vintners"),
        ]
        assert peer_set(KO_CIK, SUB, IND, SEC, universe, P).level == "industry"
        sector_only = [peer(t) for t in ("A", "B")] + [
            peer(t, sub="Tobacco", ind="302030") for t in ("M", "N", "O")
        ]
        assert peer_set(KO_CIK, SUB, IND, SEC, sector_only, P).level == "sector"

    def test_small_sector_is_used_as_is(self):
        s = peer_set(KO_CIK, SUB, IND, SEC, [peer("A")], P)
        assert (s.level, len(s.peers)) == ("sector", 1)

    def test_share_classes_are_one_company(self):
        # GOOGL's set excludes GOOG; a two-class peer counts once (its first class)
        universe = [
            peer("GOOG", cik=1652044),
            peer("META", cik=1326801),
            peer("NWSA", cik=1564708),
            peer("NWS", cik=1564708),
        ]
        s = peer_set(1652044, SUB, IND, SEC, universe, P)
        assert [p.ticker for p in s.peers] == ["META", "NWSA"]


class TestPeAndEvEbitda:
    UNIVERSE = (
        peer("A", pe=10.0, ev_ebitda=8.0),
        peer("B", pe=12.0, ev_ebitda=9.0),
        peer("C", pe=14.0, ev_ebitda=10.0),
        peer("D", pe=16.0, ev_ebitda=11.0),
        peer("E", pe=None, ev_ebitda=12.0),  # non-positive EPS: no P/E
    )

    def test_median_of_the_two_results(self):
        m = run(self.UNIVERSE)
        # P/E median 13 x EPS 2 = 26; EV/EBITDA median 10 x 30 = 300 → (300 - 20) / 10 = 28
        assert m.medians == {"P/E": 13.0, "EV/EBITDA": 10.0}
        assert m.per_share == {"P/E": pytest.approx(26.0), "EV/EBITDA": pytest.approx(28.0)}
        assert m.value == pytest.approx(27.0)
        assert m.peers_used["P/E"] == ("A", "B", "C", "D")

    def test_non_positive_ebitda_uses_pe_alone(self):
        m = run(self.UNIVERSE, ebitda=0.0)
        assert m.value == pytest.approx(26.0)
        assert "EV/EBITDA: normalized EBITDA not positive; not applied" in m.notes

    def test_no_usable_peer_multiple(self):
        m = run([peer(t) for t in "ABCDE"])
        assert m.value is None
        assert "P/E: no peer with positive normalized EPS" in m.notes

    def test_negative_eps_uses_ev_ebitda_alone(self):
        m = run(self.UNIVERSE, eps=-1.0)
        assert m.value == pytest.approx(28.0)
        assert "P/E: normalized EPS not positive; not applied" in m.notes


class TestEvSales:
    def test_peers_within_five_points_of_the_margin(self):
        universe = [
            peer("A", ev_sales=1.0, margin=-0.06),  # 4 pp away
            peer("B", ev_sales=2.0, margin=0.0),  # 2 pp
            peer("C", ev_sales=3.0, margin=0.025),  # 4.5 pp
            peer("D", ev_sales=4.0, margin=0.04),  # 6 pp: out
            peer("E", ev_sales=5.0, margin=0.10),  # out
        ]
        m = run(universe, ebit=-2.0, margin=-0.02)
        # median 2 x revenue 100 = EV 200 → (200 - 20) / 10 = 18; EV/EBITDA isn't used
        assert m.method == "EV/Sales"
        assert m.peers_used["EV/Sales"] == ("A", "B", "C")
        assert m.value == pytest.approx(18.0)
        assert list(m.per_share) == ["EV/Sales"]

    def test_band_applies_after_widening(self):
        # C11: 3 sub-industry names → widened to the industry (6 names); the band then
        # keeps 2 of them, and widening doesn't run again.
        universe = [peer(t, ev_sales=9.0, margin=0.25) for t in "ABC"] + [
            peer("X", ev_sales=1.0, margin=-0.03, sub="Brewers"),
            peer("Y", ev_sales=3.0, margin=0.01, sub="Brewers"),
            peer("Z", ev_sales=9.0, margin=0.30, sub="Distillers & Vintners"),
        ]
        m = run(universe, ebit=-2.0, margin=-0.02)
        assert m.peer_set.level == "industry"
        assert m.peers_used["EV/Sales"] == ("X", "Y")
        # median 2 x 100 = 200 → (200 - 20) / 10 = 18
        assert m.value == pytest.approx(18.0)

    def test_band_edge_is_inside(self):
        universe = [peer(t, ev_sales=1.5, margin=0.05) for t in "ABCDE"]
        m = run(universe, ebit=0.0, margin=0.0)  # EBIT 0 counts as not positive
        assert m.value == pytest.approx((150 - 20) / 10)

    def test_band_edge_survives_float_rounding(self):
        # -0.23 - (-0.28) is 0.05 in decimal, 0.050000000000000017 in binary
        universe = [peer(t, ev_sales=1.5, margin=-0.23) for t in "ABCDE"]
        m = run(universe, ebit=-28.0, margin=-0.28)
        assert m.value is not None

    def test_no_peer_in_band(self):
        universe = [peer(t, ev_sales=1.5, margin=0.30) for t in "ABCDE"]
        m = run(universe, ebit=-2.0, margin=-0.02)
        assert m.value is None
        assert m.notes


def test_ev_sales_needs_two_peers_in_the_band():
    # C27 (BA): one peer in the band → the leg has no value; the peer is still named
    universe = [peer("AXON", ev_sales=10.8, margin=-0.022)] + [
        peer(t, ev_sales=3.0, margin=0.20) for t in "ABCD"
    ]
    m = run(universe, ebit=-2.0, margin=-0.02)
    assert m.value is None
    assert m.peers_used["EV/Sales"] == ("AXON",)
    assert any(n.startswith("C27") for n in m.notes)
    two = run([*universe, peer("E", ev_sales=2.0, margin=-0.01)], ebit=-2.0, margin=-0.02)
    # median of 10.8 and 2.0 = 6.4 x revenue 100 = 640 → (640 - 20) / 10 = 62
    assert two.value == pytest.approx(62.0)
