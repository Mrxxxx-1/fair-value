"""Three-stage FCFF model (SPEC.md, "Free cash flow to the firm"; DATA.md S1).
Expected values are worked out by hand in the comments."""

from datetime import date
from pathlib import Path

import pytest

from fair_value.config import Parameters
from fair_value.data import yf
from fair_value.data.edgar import Fact
from fair_value.valuation.bridge import BridgeInputs, Cash, Debt
from fair_value.valuation.common import NoFairValue
from fair_value.valuation.dcf import (
    DcfInputs,
    Growth,
    consensus_growth,
    dcf,
    project,
    sustainable_margin,
)

P = Parameters()
YF = Path(__file__).parent / "fixtures" / "yfinance"
CLAIMS = BridgeInputs(
    debt=Debt(date(2025, 12, 31), 300.0, "total debt tag"),
    cash=Cash(date(2025, 12, 31), 100.0, "cash, equivalents and short-term investments"),
    leases=0.0,
    pension=0.0,
    minority_interest=Fact(date(2025, 12, 31), 0.0, "MinorityInterest"),
    diluted_shares=10.0,
)


def revenue(*values: float) -> dict[date, float]:
    return {date(2020 + i, 12, 31): v for i, v in enumerate(values)}


class TestGrowth:
    def test_consensus_two_years(self):
        g = consensus_growth(yf.consensus(yf.load_raw(YF / "AAPL")), {}, P)
        # AAPL revenue_estimate.csv: 0y avg 477,621,412,260 on 416,161,000,000; +1y 527,257,593,570
        assert g.year1 == pytest.approx(477_621_412_260 / 416_161_000_000 - 1)
        assert g.year2 == pytest.approx(527_257_593_570 / 477_621_412_260 - 1)
        assert (g.source, g.substitutions) == ("consensus", ("S1",))

    def test_cagr_fallback(self):
        # 100 → 161.051 over five years: 1.1^5 = 1.61051 → 10%
        g = consensus_growth(None, revenue(100, 120, 130, 140, 150, 161.051), P)
        assert (g.year1, g.year2) == (pytest.approx(0.10), pytest.approx(0.10))
        assert g.source == "5-year revenue CAGR"

    def test_cagr_capped_at_15_percent(self):
        g = consensus_growth(None, revenue(100, 1, 1, 1, 1, 300), P)  # 3^(1/5) - 1 = 24.6%
        assert g.year1 == 0.15
        assert g.cagr == pytest.approx(3**0.2 - 1)

    def test_cagr_floored_at_zero(self):
        g = consensus_growth(None, revenue(100, 1, 1, 1, 1, 80), P)
        assert g.year1 == 0.0
        assert g.cagr is not None and g.cagr < 0

    def test_cagr_needs_six_fiscal_years(self):
        with pytest.raises(NoFairValue, match="6 fiscal years needed, 5"):
            consensus_growth(None, revenue(100, 110, 120, 130, 140), P)


def test_sustainable_margin_cap():
    assert sustainable_margin(0.25, 0.20, P).value == pytest.approx(0.22)  # capped at 20% + 2pp
    assert sustainable_margin(0.18, 0.20, P).value == 0.18  # median below the cap


def test_sustainable_margin_zero_when_median_not_positive():
    # C8: not min(-3%, 12%) = -3%, but 0, with the floor recorded
    s = sustainable_margin(-0.03, 0.10, P)
    assert (s.value, s.note is not None) == (0.0, True)
    assert sustainable_margin(0.0, 0.10, P).value == 0.0


def test_fade_to_zero_margin_leaves_no_terminal_value():
    # C8: current margin 10% held in years 1-2, fading to 0 by year 10.
    # Year 3: 10% x 7/8 = 8.75%; year 10 and year 11 margin 0 → FCFF 0 → TV 0.
    s = sustainable_margin(-0.03, 0.10, P)
    inputs = DcfInputs(
        1000.0, Growth(0.03, 0.03, "consensus"), 0.10, s.value, 0.25, 0.08, 500.0, s.note
    )
    r = dcf(inputs, CLAIMS, P)
    assert r.base is not None
    margins = [y.margin for y in r.base.years]
    assert margins[:2] == [0.10, 0.10]
    assert margins[2] == pytest.approx(0.0875)
    assert margins[9] == pytest.approx(0.0)
    assert r.base.terminal_value == pytest.approx(0.0)
    assert s.note in r.notes


class TestSteadyState:
    """Growth 2.5% throughout, margin and ROIC already at their targets: the model
    collapses to a growing perpetuity, EV = FCFF1 / (WACC - g)."""

    # NOPAT0 = 1000 x 20% x 75% = 150; IC = 150 / 9% → ROIC0 = WACC + 1% = 9%
    INPUTS = DcfInputs(
        1000.0, Growth(0.025, 0.025, "consensus"), 0.20, 0.20, 0.25, 0.08, 150 / 0.09
    )

    def test_enterprise_value_is_a_growing_perpetuity(self):
        p = project(self.INPUTS, 0.08, 0.025, P)
        # FCFF1 = 1025 x 20% x 75% x (1 - 2.5% / 9%) = 153.75 x 0.72222 = 111.041667
        assert p.years[0].fcff == pytest.approx(111.041667)
        assert p.enterprise_value == pytest.approx(111.041667 / 0.055)  # 2018.9394
        # terminal share = (1.025 / 1.08)^10
        assert p.terminal_share == pytest.approx((1.025 / 1.08) ** 10)

    def test_equity_per_share(self):
        r = dcf(self.INPUTS, CLAIMS, P)
        # (2018.9394 - (300 - 100)) / 10 = 181.89394
        assert r.per_share == pytest.approx((111.041667 / 0.055 - 200) / 10)
        assert r.substitutions == ("S1", "S10", "S11")


class TestFades:
    # IC 1000, NOPAT0 = 1000 x 20% x 75% = 150 → ROIC0 15%; mature ROIC 9%
    INPUTS = DcfInputs(1000.0, Growth(0.10, 0.06, "consensus"), 0.20, 0.15, 0.25, 0.08, 1000.0)

    def test_year_one(self):
        y1 = project(self.INPUTS, 0.08, 0.025, P).years[0]
        # C1: margin and ROIC held in years 1-2.
        # revenue 1100; margin 20%; EBIT 220; NOPAT 165; ROIC 15%; IC = 165 / 0.15 = 1100
        # reinvestment uses next year's growth: 6% x 1100 = 66; FCFF 99
        assert y1.revenue == pytest.approx(1100.0)
        assert y1.margin == pytest.approx(0.20)
        assert y1.nopat == pytest.approx(165.0)
        assert y1.roic == pytest.approx(0.15)
        assert y1.reinvestment == pytest.approx(66.0)
        assert y1.fcff == pytest.approx(99.0)
        assert y1.discount_factor == pytest.approx(1 / 1.08)

    def test_margin_and_roic_hold_two_years_then_fade(self):
        years = project(self.INPUTS, 0.08, 0.025, P).years
        assert (years[1].margin, years[1].roic) == (0.20, 0.15)
        # year 3, first of 8 steps: 20% - 5pp / 8 = 19.375%; 15% - 6pp / 8 = 14.25%
        assert years[2].margin == pytest.approx(0.19375)
        assert years[2].roic == pytest.approx(0.1425)
        # year 6, 4 of 8 steps: halfway
        assert years[5].margin == pytest.approx(0.175)
        assert years[5].roic == pytest.approx(0.12)

    def test_growth_schedule(self):
        years = project(self.INPUTS, 0.08, 0.025, P).years
        g = [y.growth for y in years]
        assert g[:2] == [0.10, 0.06]  # consensus, years 1-2 (S1)
        assert g[2] == pytest.approx(0.06 + (0.025 - 0.06) / 8)  # 5.5625%, first fade step
        assert g[6] == pytest.approx(0.06 + (0.025 - 0.06) * 5 / 8)  # year 7: 3.8125%
        assert g[9] == pytest.approx(0.025)

    def test_year_ten_reaches_the_targets(self):
        p = project(self.INPUTS, 0.08, 0.025, P)
        y10 = p.years[9]
        assert (y10.margin, y10.roic) == (pytest.approx(0.15), pytest.approx(0.09))
        assert y10.reinvestment == pytest.approx(y10.nopat * 0.025 / 0.09)

    def test_terminal_value_from_year_eleven(self):
        p = project(self.INPUTS, 0.08, 0.025, P)
        y10, y11 = p.years[9], p.year11
        # year 11: revenue x 1.025 at the sustainable margin; reinvestment 2.5% / 9%
        assert y11.revenue == pytest.approx(y10.revenue * 1.025)
        assert y11.fcff == pytest.approx(y11.revenue * 0.15 * 0.75 * (1 - 0.025 / 0.09))
        assert p.terminal_value == pytest.approx(y11.fcff / 0.055)
        assert p.pv_terminal == pytest.approx(p.terminal_value / 1.08**10)
        expected = sum(y.fcff / 1.08**y.year for y in p.years) + p.pv_terminal
        assert p.enterprise_value == pytest.approx(expected)


class TestSensitivity:
    def test_grid(self):
        r = dcf(TestFades.INPUTS, CLAIMS, P)
        w = TestFades.INPUTS.wacc
        # WACC one point lower and higher x terminal growth 2%, 2.5% (base), 3%
        assert sorted(r.sensitivity) == [
            (wacc, g) for wacc in (w - 0.01, w, w + 0.01) for g in (0.02, 0.025, 0.03)
        ]
        assert r.sensitivity[(w, 0.025)] == pytest.approx(r.per_share)
        higher, lower = r.sensitivity[(w + 0.01, 0.025)], r.sensitivity[(w - 0.01, 0.025)]
        assert higher is not None and lower is not None and r.per_share is not None
        assert higher < r.per_share < lower
        assert r.base is not None and r.base.wacc == w  # the grid never changes the base


class TestEdgeRows:
    def test_non_positive_ebit_gives_an_empty_leg(self):
        # C3: not `no fair value`; combining treats the empty leg as not positive.
        inputs = DcfInputs(1000.0, Growth(0.05, 0.05, "consensus"), -0.02, 0.1, 0.25, 0.08, 500.0)
        r = dcf(inputs, CLAIMS, P)
        assert (r.per_share, r.base, r.sensitivity) == (None, None, {})
        assert r.notes

    def test_negative_invested_capital_snaps_roic_to_mature(self):
        # C3: ROIC = WACC + 1% = 9% from year 1. Growth 2.5% throughout and margin at
        # target, so EV = FCFF1 / (WACC - g) as in TestSteadyState: 2018.9394.
        inputs = DcfInputs(1000.0, Growth(0.025, 0.025, "consensus"), 0.2, 0.2, 0.25, 0.08, -5.0)
        r = dcf(inputs, CLAIMS, P)
        assert r.base is not None
        assert r.base.starting_roic is None
        assert [y.roic for y in r.base.years] == pytest.approx([0.09] * 10)
        assert r.base.enterprise_value == pytest.approx(111.041667 / 0.055)
        assert r.notes

    def test_grid_cell_by_hand(self):
        # Same snapped model at WACC 9%, g 2.5%: mature ROIC 10%;
        # FCFF1 = 153.75 x (1 - 0.025 / 0.10) = 115.3125; EV = 115.3125 / 0.065 = 1774.0385
        inputs = DcfInputs(1000.0, Growth(0.025, 0.025, "consensus"), 0.2, 0.2, 0.25, 0.08, -5.0)
        cell = dcf(inputs, CLAIMS, P).sensitivity[(0.08 + 0.01, 0.025)]
        assert cell == pytest.approx((115.3125 / 0.065 - 200) / 10)

    def test_grid_is_not_floored_but_needs_half_a_point_over_growth(self):
        # C5: base WACC 4% (as if unfloored): the 3% row runs; cells with
        # WACC <= g + 0.5% are empty.
        inputs = DcfInputs(1000.0, Growth(0.025, 0.025, "consensus"), 0.2, 0.2, 0.25, 0.04, 400.0)
        low_floor = Parameters(wacc_floor_spread=0.0)  # floor 2.5%, so a 4% base is allowed
        grid = dcf(inputs, CLAIMS, low_floor).sensitivity
        w = 0.04 - 0.01
        assert grid[(w, 0.02)] is not None  # 3% > 2.5%
        assert grid[(w, 0.025)] is None  # 3% <= 3%
        assert grid[(w, 0.03)] is None
        assert grid[(0.04, 0.03)] is not None  # 4% > 3.5%

    def test_snapped_roic_uses_next_years_growth(self):
        # C3 snap with S1 growth 10%, 6%: year 1 revenue 1100, NOPAT 1100 x 20% x 75% = 165;
        # reinvestment = 6% (year 2 growth) x 165 / 9% = 110; FCFF 55
        inputs = DcfInputs(1000.0, Growth(0.10, 0.06, "consensus"), 0.2, 0.2, 0.25, 0.08, -5.0)
        y1 = project(inputs, 0.08, 0.025, P).years[0]
        assert y1.reinvestment == pytest.approx(110.0)
        assert y1.fcff == pytest.approx(55.0)

    def test_zero_invested_capital_snaps(self):
        inputs = DcfInputs(1000.0, Growth(0.025, 0.025, "consensus"), 0.2, 0.2, 0.25, 0.08, 0.0)
        r = dcf(inputs, CLAIMS, P)
        assert r.base is not None and r.base.starting_roic is None

    def test_zero_margin_gives_an_empty_leg(self):
        inputs = DcfInputs(1000.0, Growth(0.05, 0.05, "consensus"), 0.0, 0.1, 0.25, 0.08, 500.0)
        assert dcf(inputs, CLAIMS, P).per_share is None

    def test_unfloored_wacc_is_rejected(self):
        inputs = DcfInputs(1000.0, Growth(0.05, 0.05, "consensus"), 0.2, 0.2, 0.25, 0.06, 500.0)
        with pytest.raises(ValueError, match="floor"):
            dcf(inputs, CLAIMS, P)

    def test_cagr_needs_consecutive_years(self):
        # FY2021 missing: the last six values span seven years
        revenue = {date(y, 12, 31): 100.0 + y for y in (2019, 2020, 2022, 2023, 2024, 2025)}
        with pytest.raises(NoFairValue, match="not consecutive"):
            consensus_growth(None, revenue, P)

    def test_wacc_not_above_terminal_growth(self):
        with pytest.raises(NoFairValue, match="WACC"):
            project(TestFades.INPUTS, 0.025, 0.025, P)


def test_terminal_share_undefined_without_positive_ev():
    from dataclasses import replace

    p = project(TestSteadyState.INPUTS, 0.08, 0.025, P)
    assert replace(p, enterprise_value=0.0).terminal_share is None
    assert replace(p, enterprise_value=-5.0).terminal_share is None
