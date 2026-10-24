"""Utilities: DDM, sector P/E and their combination (SPEC.md, "Utilities"). Worked
by hand; DUK values are the raw 10-K figures and yfinance info.json."""

from datetime import date
from pathlib import Path

import pytest

from fair_value.config import Parameters
from fair_value.data import yf
from fair_value.screen.combine import combine_utility
from fair_value.valuation.multiples import PeerMetrics
from fair_value.valuation.utilities import dividend_discount, sector_pe_value

P = Parameters()
ENDS = [date(y, 12, 31) for y in range(2018, 2026)]  # 8 years → 7 growth rates
LAST = ENDS[-1]
DPS = dict(zip(ENDS, [1.00, 1.02, 1.05, 1.06, 1.10, 1.12, 1.15, 1.20], strict=True))


class TestDdm:
    def test_growth_capped(self):
        # rates 2.0, 2.9, 1.0, 3.8, 1.8, 2.7, 4.3% → median 1.15/1.12 - 1 = 2.68% → g 2.5%
        d = dividend_discount(DPS, LAST, 2.0, 0.08, P)
        assert d.median_growth == pytest.approx(1.15 / 1.12 - 1)
        assert d.growth == 0.025
        assert d.value == pytest.approx(2.0 / 0.055)  # 36.36

    def test_duk_fixture(self, facts):
        f = facts("DUK")
        dps = {d: x.value for d, x in f.concept("dividends_per_share").items()}
        next_dps = yf.dividend_rate(
            yf.load_raw(Path(__file__).parent / "fixtures" / "yfinance" / "DUK")
        )
        d = dividend_discount(dps, LAST, next_dps, 0.08, P)
        # 2018-25 DPS 3.64 ... 4.22; median growth is 2022→23: 4.06 / 3.98 - 1 = 2.01%
        g = 4.06 / 3.98 - 1
        assert d.growth == pytest.approx(g)
        assert d.value == pytest.approx(4.34 / (0.08 - g))

    def test_growth_must_sit_three_points_below_cost_of_equity(self):
        d = dividend_discount(DPS, LAST, 2.0, 0.05, P)  # 5% - 2.5% < 3 points
        assert d.value is None and d.reason is not None
        exact = dividend_discount(DPS, LAST, 2.0, 0.055, P)  # exactly 3 points is enough
        assert exact.value == pytest.approx(2.0 / 0.03)

    def test_no_dividend(self):
        d = dividend_discount(DPS, LAST, None, 0.08, P)
        assert (d.value, d.reason) == (None, "no dividend: no DDM value")

    def test_short_dividend_history_empties_the_leg(self):
        # C14: not no fair value; the window isn't shortened
        d = dividend_discount(dict(list(DPS.items())[2:]), LAST, 2.0, 0.08, P)
        assert d.value is None
        assert d.reason is not None and "8 fiscal years needed" in d.reason

    def test_series_ending_early_empties_the_leg(self):
        # 8 years 2017-2024, but nothing for the latest fiscal year 2025
        stopped = {date(2017, 12, 31): 0.98} | {k: v for k, v in DPS.items() if k != LAST}
        d = dividend_discount(stopped, LAST, 2.0, 0.08, P)
        assert d.value is None and "latest fiscal year" in (d.reason or "")

    def test_gap_empties_the_leg(self):
        gap = {k: v for k, v in DPS.items() if k.year != 2021}
        older = {date(2017, 12, 31): 0.98} | gap
        d = dividend_discount(older, LAST, 2.0, 0.08, P)
        assert d.value is None and "not consecutive" in (d.reason or "")


def peer(ticker, cik, pe, sector="Utilities"):
    return PeerMetrics(ticker, cik, "Electric Utilities", "551010", sector, pe, None, None, 0.2)


def test_sector_pe_value():
    universe = [
        peer("DUK", 1, 99.0),  # the company itself
        peer("SO", 2, 15.0),
        peer("NEE", 3, 17.0),
        peer("AEP", 4, 19.0),
        peer("PCG", 5, None),  # non-positive EPS
        peer("JPM", 6, 12.0, sector="Financials"),
    ]
    s = sector_pe_value(1, "Utilities", 3.0, universe)
    assert (s.median_pe, s.value) == (17.0, 51.0)
    assert s.peers_used == ("SO", "NEE", "AEP")
    assert sector_pe_value(1, "Utilities", -1.0, universe).value is None


class TestCombineUtility:
    def test_equal_weights_when_within_25_percent(self):
        c = combine_utility(100.0, 110.0, P)  # 0.5 x 100 + 0.5 x 110 = 105
        assert (c.status, c.value) == ("ok", pytest.approx(105.0))

    def test_apart_takes_the_lower(self):
        c = combine_utility(100.0, 130.0, P)
        assert (c.status, c.value) == ("disputed", 100.0)

    def test_no_ddm_takes_pe(self):
        c = combine_utility(None, 80.0, P)
        assert (c.status, c.value, c.weights) == ("disputed", 80.0, {"P/E": 1.0})

    def test_neither(self):
        assert combine_utility(None, -1.0, P).status == "no fair value"


def test_suspended_dividend_year_empties_the_leg():
    # C14 (PG&E-style suspension): no growth across the zero; P/E alone carries the name
    suspended = DPS | {ENDS[3]: 0.0}
    d = dividend_discount(suspended, LAST, 2.0, 0.08, P)
    assert d.value is None and "non-positive dividend" in (d.reason or "")
    c = combine_utility(d.value, 51.0, P)
    assert (c.status, c.value) == ("disputed", 51.0)
    assert combine_utility(d.value, None, P).status == "no fair value"


def test_sector_pe_counts_share_classes_once_and_needs_a_peer():
    universe = [peer("A", 2, 15.0), peer("A2", 2, 99.0), peer("B", 3, 17.0)]
    s = sector_pe_value(1, "Utilities", 2.0, universe)
    assert (s.peers_used, s.median_pe) == (("A", "B"), 16.0)
    assert sector_pe_value(1, "Utilities", 2.0, [peer("C", 4, None)]).value is None


def test_combine_utility_edges():
    c = combine_utility(100.0, 125.0, P)  # exactly 25% apart: 0.5 x 100 + 0.5 x 125
    assert (c.status, c.value) == ("ok", pytest.approx(112.5))
    assert combine_utility(None, None, P).status == "no fair value"
