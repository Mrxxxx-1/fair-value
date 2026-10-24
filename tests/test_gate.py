"""Quality gate (SPEC.md, "Quality gate"). Worked by hand."""

from datetime import date

import pytest

from fair_value.config import Parameters
from fair_value.screen.gate import (
    ShareGrowth,
    fcf_per_share,
    financial_gate,
    operating_gate,
    reit_gate,
    share_growth,
)

P = Parameters()
CALM = ShareGrowth(0.01, None)
ENDS = [date(y, 12, 31) for y in range(2022, 2026)]  # 4 year-ends = 3 years of growth


def op(**kw):
    args = {
        "normalized_ebit": 100.0,
        "normalized_ebitda": 150.0,
        "fiscal_ebit": 100.0,
        "net_debt": 300.0,  # 2.0x
        "interest_expense": 20.0,  # 5.0x
        "terminal_share": 0.60,
        "growth": CALM,
        "params": P,
    }
    return operating_gate(**(args | kw))


def test_operating_pass():
    g = op()
    assert g.passed and g.failed == ()


@pytest.mark.parametrize(
    ("overrides", "failed"),
    [
        ({"normalized_ebit": 0.0}, "normalized EBIT positive"),
        ({"net_debt": 525.0}, "net debt / EBITDA < 3.5x"),  # exactly 3.5x isn't under
        ({"interest_expense": 100 / 3}, "interest coverage > 3.0x"),  # exactly 3x isn't above
        ({"terminal_share": 0.75}, "terminal value < 75% of EV"),
        ({"normalized_ebitda": -1.0}, "net debt / EBITDA < 3.5x"),  # debt, no EBITDA
    ],
)
def test_operating_boundaries(overrides, failed):
    assert failed in op(**overrides).failed


def test_net_cash_and_no_interest_pass():
    g = op(net_debt=-50.0, normalized_ebitda=-1.0, interest_expense=0.0)
    assert "net debt / EBITDA < 3.5x" not in g.failed
    assert "interest coverage > 3.0x" not in g.failed


def test_utility_limits():
    # 4.0x leverage and 2.8x coverage fail an operating company, pass a utility
    kw = {"net_debt": 600.0, "interest_expense": 100 / 2.8}
    assert len(op(**kw).failed) == 2
    utility = op(**kw, utility=True, terminal_share=None)
    assert utility.passed
    assert next(c for c in utility.checks if c.name.startswith("terminal")).passed is None


class TestShareGrowth:
    def test_exactly_three_percent_passes(self):
        shares = dict(zip(ENDS, [100.0, 101.0, 105.0, 100 * 1.03**3], strict=True))
        growth = share_growth(shares, None, ENDS[-1], P)
        assert growth.share_cagr == pytest.approx(0.03)
        assert op(growth=growth).passed

    def test_faster_dilution_fails_without_fcf(self):
        shares = dict(zip(ENDS, [100.0, 104.0, 108.0, 100 * 1.04**3], strict=True))
        g = op(growth=share_growth(shares, None, ENDS[-1], P))
        assert g.failed == ("diluted shares grew <= 3% a year over 3 years",)
        assert "not available" in g.checks[-1].detail

    def test_fcf_per_share_growing_three_percent_rescues(self):
        shares = dict(zip(ENDS, [100.0, 104.0, 108.0, 100 * 1.04**3], strict=True))
        fcf = {ENDS[0]: 1.0, ENDS[-1]: 1.03**3}  # exactly 3% a year
        growth = share_growth(shares, fcf, ENDS[-1], P)
        assert growth.fcf_per_share_cagr == pytest.approx(0.03)
        assert op(growth=growth).passed
        slow = share_growth(shares, {ENDS[0]: 1.0, ENDS[-1]: 1.05}, ENDS[-1], P)
        assert not op(growth=slow).passed  # 1.05^(1/3) - 1 = 1.6%


def test_reit_gate():
    # C19: EBITDA = fiscal EBIT 80 + D&A 20 = 100
    assert reit_gate(1.2, 600.0, 80.0, 20.0, P).passed  # 6.0x
    assert reit_gate(1.2, 650.0, 80.0, 20.0, P).failed == ("net debt / EBITDA < 6.5x",)
    assert reit_gate(-0.1, 0.0, 80.0, 20.0, P).failed == ("normalized FFO positive",)


def test_financial_gate():
    # C20: normalized earnings = 12% x book equity 500 = 60
    assert financial_gate(0.12, 500.0, 50.0).passed
    assert financial_gate(0.12, -10.0, -1.0).failed == (
        "normalized earnings positive",
        "book value per share positive",
    )


def test_coverage_uses_fiscal_ebit():
    # C18: fiscal EBIT 90 / interest 35 = 2.57x fails, though normalized 150 / 35 passes
    g = op(normalized_ebit=150.0, fiscal_ebit=90.0, interest_expense=35.0)
    assert g.failed == ("interest coverage > 3.0x",)


def test_fcf_per_share():
    fcf = {ENDS[0]: 100.0, ENDS[-1]: 150.0, date(2019, 12, 31): 5.0}
    shares = {ENDS[0]: 100.0, ENDS[-1]: 0.0}
    assert fcf_per_share(fcf, shares) == {ENDS[0]: 1.0}  # zero shares left out


def test_fcf_from_yfinance_fixture(facts):
    from pathlib import Path

    from fair_value.data import yf

    f = facts("KO")
    ends = list(f.concept("revenue"))
    fcf = yf.free_cash_flow(
        yf.load_raw(Path(__file__).parent / "fixtures" / "yfinance" / "KO"), ends
    )
    shares = {d: x.value for d, x in f.diluted_shares().items()}
    per_share = fcf_per_share(fcf, shares)
    # FY2025: 5,296 / 4,313 diluted shares
    assert per_share[date(2025, 12, 31)] == pytest.approx(5_296 / 4_313)
    assert date(2022, 12, 31) in per_share  # the 3-year growth start


def test_strict_limits_survive_float_rounding():
    # 0.35 / 0.1 = 3.4999999999999996 in binary: still not under 3.5x
    g = op(net_debt=0.35, normalized_ebitda=0.1, fiscal_ebit=0.27, interest_expense=0.09)
    # 0.27 / 0.09 = 3.0000000000000004 in binary: still not above 3x
    assert "net debt / EBITDA < 3.5x" in g.failed
    assert "interest coverage > 3.0x" in g.failed


def test_operating_company_without_terminal_share_fails():
    assert "terminal value < 75% of EV" in op(terminal_share=None).failed


def test_short_share_history_fails_the_dilution_check():
    # C23: not no fair value; the dilution check fails and names the reason
    short = share_growth(dict.fromkeys(ENDS[1:], 1.0), None, ENDS[-1], P)
    assert short.share_cagr is None
    assert short.reason is not None and "4 fiscal years needed, 3" in short.reason
    g = op(growth=short)
    assert g.failed == ("diluted shares grew <= 3% a year over 3 years",)
    assert "C23" in g.checks[-1].detail
    zero_start = share_growth(dict(zip(ENDS, [0.0, 1.0, 1.0, 1.0], strict=True)), None, ENDS[-1], P)
    assert zero_start.share_cagr is None and "not positive" in (zero_start.reason or "")
    shares = dict(zip(ENDS, [100.0, 104.0, 108.0, 112.0], strict=True))
    # a negative FCF endpoint gives no FCF growth rate
    assert (
        share_growth(shares, {ENDS[0]: -1.0, ENDS[-1]: 2.0}, ENDS[-1], P).fcf_per_share_cagr is None
    )


def test_reit_gate_net_cash_and_no_ebitda():
    assert reit_gate(1.0, -10.0, -10.0, 5.0, P).passed  # net cash
    assert reit_gate(1.0, 100.0, -20.0, 20.0, P).failed == ("net debt / EBITDA < 6.5x",)


def test_fcf_endpoint_missing_from_the_series():
    # C17: FCF has the latest year but not the start year → no rescue
    shares = dict(zip(ENDS, [100.0, 104.0, 108.0, 100 * 1.04**3], strict=True))
    growth = share_growth(shares, {ENDS[-1]: 5.0}, ENDS[-1], P)
    assert growth.fcf_per_share_cagr is None
    assert not op(growth=growth).passed


def test_financial_earnings_value():
    g = financial_gate(0.12, 500.0, 50.0)
    assert g.checks[0].detail == "60"  # 12% x 500
    # negative ROE x negative equity is positive, but the book-value check still fails
    assert financial_gate(-0.10, -100.0, -1.0).failed == ("book value per share positive",)


@pytest.mark.parametrize(
    ("shares", "reason"),
    [
        # 4 consecutive years ending 2024, but the latest fiscal year is 2025
        ({date(y, 12, 31): 1.0 for y in range(2021, 2025)}, "no value for the latest fiscal year"),
        # 2021, 2022, 2024, 2025: four years, but 2023 is missing
        ({date(y, 12, 31): 1.0 for y in (2021, 2022, 2024, 2025)}, "not consecutive"),
        (
            {
                date(y, 12, 31): v
                for y, v in zip(range(2022, 2026), [-1.0, 1.0, 1.0, 1.0], strict=True)
            },
            "not positive",
        ),
    ],
)
def test_other_c23_cases_fail_the_check(shares, reason):
    growth = share_growth(shares, None, date(2025, 12, 31), P)
    assert growth.share_cagr is None
    g = op(growth=growth)
    assert g.failed == ("diluted shares grew <= 3% a year over 3 years",)
    assert reason in g.checks[-1].detail and "C23" in g.checks[-1].detail
