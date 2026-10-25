"""Normalized earnings (SPEC.md, "Normalized earnings"; DATA.md S5, S6, S7, S8).
Fixture expectations come from the raw 10-K values in tests/fixtures/edgar and the
yfinance CSVs, divided by hand."""

from datetime import date
from pathlib import Path

import pytest

from fair_value.config import Parameters
from fair_value.data import yf
from fair_value.data.edgar import Fact
from fair_value.valuation.common import NoFairValue
from fair_value.valuation.normalize import (
    complete_ebit,
    complete_interest,
    complete_interest_income,
    normalized_earnings,
    normalized_margin,
    uses_median_margin,
)

P = Parameters()
YF = Path(__file__).parent / "fixtures" / "yfinance"
ENDS = [date(y, 12, 31) for y in range(2019, 2026)]  # 7 fiscal years
LAST = ENDS[-1]


def ebit_facts(values: list[float], sub: str | None = None) -> dict[date, Fact]:
    return {d: Fact(d, v, "OperatingIncomeLoss", sub) for d, v in zip(ENDS, values, strict=True)}


REVENUE = dict.fromkeys(ENDS, 100.0)
# margins 10, 12, 8, 11, 9, 10, X% → median of the first six + latest decides
HISTORY = [10.0, 12.0, 8.0, 11.0, 9.0, 10.0]


def test_median_margin_routing():
    assert uses_median_margin("Energy", "Integrated Oil & Gas", P)
    assert uses_median_margin("Materials", "Specialty Chemicals", P)
    assert uses_median_margin("Information Technology", "Semiconductors", P)
    assert uses_median_margin("Consumer Discretionary", "Automobile Manufacturers", P)
    assert not uses_median_margin("Information Technology", "Systems Software", P)


class TestNormalizedMargin:
    def test_sector_rule_takes_the_seven_year_median(self):
        m = normalized_margin(ebit_facts([*HISTORY, 30.0]), REVENUE, {}, {}, True, P)
        # 8, 9, 10, 10, 11, 12, 30 → 10%
        assert m.value == pytest.approx(0.10)
        assert m.rule == "7-year median (sector rule)"

    def test_sector_rule_still_records_the_current_margin(self):
        # C2: the latest margin after S8 caps the DCF's sustainable margin, even
        # where the median sets the normalized margin. 30 - (-2) = 32 → 32%.
        m = normalized_margin(ebit_facts([*HISTORY, 30.0]), REVENUE, {LAST: -2.0}, {}, True, P)
        assert (m.value, m.latest_margin) == (pytest.approx(0.10), pytest.approx(0.32))
        assert m.substitutions == ("S8",)

    def test_latest_margin_after_removing_special_charges(self):
        # Latest EBIT 11 on operating income, includes a -2 charge → 13 → 13%.
        # Median of 10,12,8,11,9,10,11 = 10%; 13% is inside 5%-15%.
        m = normalized_margin(
            ebit_facts([*HISTORY, 11.0]), REVENUE, {LAST: -2.0}, {LAST: 50.0}, False, P
        )
        assert m.value == pytest.approx(0.13)
        assert (m.rule, m.one_off, m.one_off_row) == (
            "latest fiscal",
            -2.0,
            "Special Income Charges",
        )
        assert m.substitutions == ("S8",)

    def test_s5_base_removes_total_unusual_items(self):
        ebit = ebit_facts([*HISTORY, 14.0])
        ebit[LAST] = Fact(LAST, 14.0, "pretax_income + interest_expense", "S5")
        m = normalized_margin(ebit, REVENUE, {LAST: -1.0}, {LAST: 3.0}, False, P)
        # 14 - 3 (a gain below operating income) = 11 → 11%
        assert m.value == pytest.approx(0.11)
        assert m.one_off_row == "Total Unusual Items"
        assert m.substitutions == ("S5", "S8")

    def test_missing_one_off_row_removes_nothing(self):
        m = normalized_margin(ebit_facts([*HISTORY, 11.0]), REVENUE, {}, {}, False, P)
        assert (m.value, m.one_off) == (pytest.approx(0.11), None)
        assert "nothing removed" in m.notes[0]

    def test_guard_above_one_and_a_half_times_median(self):
        # latest 16% > 1.5 x 10% → median. Median of 10,12,8,11,9,10,16 = 10%.
        m = normalized_margin(ebit_facts([*HISTORY, 16.0]), REVENUE, {}, {}, False, P)
        assert (m.rule, m.value, m.latest_margin) == ("7-year median (guard)", 0.10, 0.16)

    def test_guard_below_half_the_median(self):
        # latest 4.9% < 0.5 x 10% → median. 4.9 is the lowest, median stays 10%.
        m = normalized_margin(ebit_facts([*HISTORY, 4.9]), REVENUE, {}, {}, False, P)
        assert m.value == pytest.approx(0.10)
        assert m.rule == "7-year median (guard)"

    def test_guard_boundaries_are_kept(self):
        # exactly 1.5 x median isn't "above": median of 10,12,8,11,9,10,15 = 10%
        m = normalized_margin(ebit_facts([*HISTORY, 15.0]), REVENUE, {}, {}, False, P)
        assert m.rule == "latest fiscal"

    def test_short_history(self):
        ebit = dict(list(ebit_facts([*HISTORY, 10.0]).items())[2:])  # 5 years
        with pytest.raises(NoFairValue, match="7 fiscal years needed, 5"):
            normalized_margin(ebit, REVENUE, {}, {}, False, P)

    def test_latest_ebit_missing(self):
        ebit = ebit_facts([*HISTORY, 10.0])
        del ebit[LAST]
        revenue = {date(2018, 12, 31): 100.0, **REVENUE}
        ebit[date(2018, 12, 31)] = Fact(date(2018, 12, 31), 10.0, "OperatingIncomeLoss")
        with pytest.raises(NoFairValue, match="latest fiscal year"):
            normalized_margin(ebit, revenue, {}, {}, False, P)

    def test_nvda_semiconductor_median(self, facts):
        f = facts("NVDA")
        revenue = {d: x.value for d, x in f.concept("revenue").items()}
        m = normalized_margin(f.ebit(), revenue, {}, {}, True, P)
        # FY2020-FY2026 margins: .2607 .2718 .3731 .1566 .5412 .6242 .6038 → FY2022's
        assert m.value == pytest.approx(10_041 / 26_914)

    def test_msft_latest_year_with_special_charges(self, facts):
        f = facts("MSFT")
        revenue = {d: x.value for d, x in f.concept("revenue").items()}
        raw = yf.load_raw(YF / "MSFT")
        ends = list(revenue)
        sic = yf.non_recurring_items(raw, True, ends)
        tui = yf.non_recurring_items(raw, False, ends)
        m = normalized_margin(f.ebit(), revenue, sic, tui, False, P)
        # FY2026: (155,237 - (-178)) / 331,839; median (FY2022) 83,383 / 198,270
        assert m.median == pytest.approx(83_383 / 198_270)
        assert m.value == pytest.approx(155_415 / 331_839)
        assert m.one_off == -178e6


class TestS5S6Completion:
    def test_implied_interest_for_missing_years(self):
        interest = {date(2023, 9, 30): Fact(date(2023, 9, 30), 3.9, "InterestExpense")}
        debt = {date(2023, 9, 30): 105.0, date(2024, 9, 28): 97.0, date(2025, 9, 27): 91.0}
        out = complete_interest(interest, debt, debt.keys(), 0.06)
        # FY2024: 0.06 x (105 + 97) / 2 = 6.06; FY2025: 0.06 x (97 + 91) / 2 = 5.64
        assert out[date(2024, 9, 28)].value == pytest.approx(6.06)
        assert out[date(2025, 9, 27)].value == pytest.approx(5.64)
        assert out[date(2025, 9, 27)].substitution == "S6"
        assert out[date(2023, 9, 30)].value == 3.9  # reported value kept

    def test_no_opening_debt_no_implied_interest(self):
        out = complete_interest({}, {LAST: 10.0}, [LAST], 0.06)
        assert out == {}

    def test_ebit_from_pretax_plus_implied_interest(self):
        pretax = {LAST: Fact(LAST, 50.0, "pretax")}
        interest = {LAST: Fact(LAST, 4.0, "implied", "S6")}
        out = complete_ebit({}, pretax, interest)
        assert (out[LAST].value, out[LAST].substitution) == (54.0, "S5+S6")


class TestNormalizedEarnings:
    def test_formulas(self):
        m = normalized_margin(ebit_facts([*HISTORY, 12.0]), REVENUE, {}, {}, False, P)
        d_and_a = {LAST: Fact(LAST, 5.0, "DepreciationDepletionAndAmortization")}
        expense = {LAST: Fact(LAST, 2.0, "InterestExpense")}
        income = {LAST: Fact(LAST, 1.5, "InvestmentIncomeInterest")}
        shares = {LAST: Fact(LAST, 4.0, "WeightedAverageNumberOfSharesOutstandingBasic", "S7")}
        e = normalized_earnings(m, REVENUE, 120.0, d_and_a, 0.25, expense, income, shares)
        # EBIT = 12% x 120 (TTM) = 14.4; EBITDA = 19.4
        # net interest 2 - 1.5 = 0.5; after tax 0.375
        # EPS = (14.4 x 0.75 - 0.375) / 4 = (10.8 - 0.375) / 4 = 2.60625
        assert e.ebit == pytest.approx(14.4)
        assert e.ebitda == pytest.approx(19.4)
        assert e.after_tax_net_interest == pytest.approx(0.375)
        assert e.eps == pytest.approx(2.60625)
        assert e.revenue_source == "trailing four quarters"
        assert e.substitutions == ("S8", "S12", "S7")

    def test_net_interest_income_is_not_floored(self):
        m = normalized_margin(ebit_facts([*HISTORY, 12.0]), REVENUE, {}, {}, False, P)
        one = {LAST: Fact(LAST, 1.0, "x")}
        income = {LAST: Fact(LAST, 3.0, "InvestmentIncomeInterest")}
        e = normalized_earnings(
            m, REVENUE, None, one, 0.25, one, income, {LAST: Fact(LAST, 2.0, "x")}
        )
        # net interest 1 - 3 = -2; after tax -1.5; EPS = (12 x 0.75 + 1.5) / 2 = 5.25
        assert e.net_interest == pytest.approx(-2.0)
        assert e.eps == pytest.approx(5.25)

    def test_missing_interest_income_counts_as_zero_under_s12(self):
        m = normalized_margin(ebit_facts([*HISTORY, 12.0]), REVENUE, {}, {}, False, P)
        one = {LAST: Fact(LAST, 1.0, "x")}
        e = normalized_earnings(m, REVENUE, None, one, 0.25, one, {}, one)
        # (12 x 0.75 - 1 x 0.75) / 1 = 8.25
        assert e.eps == pytest.approx(8.25)
        assert "S12" in e.substitutions
        assert e.notes

    def test_interest_income_from_yfinance(self):
        edgar = {date(2024, 12, 31): Fact(date(2024, 12, 31), 0.9, "InvestmentIncomeInterest")}
        out = complete_interest_income(edgar, {date(2024, 12, 31): 5.0, LAST: 0.8})
        assert out[date(2024, 12, 31)].value == 0.9  # EDGAR first
        assert (out[LAST].value, out[LAST].substitution) == (0.8, "S12")

    def test_fiscal_revenue_without_ttm(self):
        m = normalized_margin(ebit_facts([*HISTORY, 12.0]), REVENUE, {}, {}, False, P)
        one = {LAST: Fact(LAST, 1.0, "x")}
        e = normalized_earnings(m, REVENUE, None, one, 0.2, one, one, one)
        assert (e.revenue, e.ebit) == (100.0, pytest.approx(12.0))

    def test_missing_latest_d_and_a(self):
        m = normalized_margin(ebit_facts([*HISTORY, 12.0]), REVENUE, {}, {}, False, P)
        one = {LAST: Fact(LAST, 1.0, "x")}
        with pytest.raises(NoFairValue, match="D&A"):
            normalized_earnings(m, REVENUE, None, {}, 0.2, one, one, one)


class TestReviewEdges:
    def test_guard_skipped_when_median_not_positive(self):
        # C8: median of -10,-12,-8,-11,-9,-10,+5 = -10%. The latest +5% is kept, though
        # 5% > 1.5 x -10% would otherwise trigger the guard.
        ebit = ebit_facts([-10.0, -12.0, -8.0, -11.0, -9.0, -10.0, 5.0])
        m = normalized_margin(ebit, REVENUE, {}, {}, False, P)
        assert m.median == pytest.approx(-0.10)
        assert (m.rule, m.value) == ("latest fiscal (guard skipped)", pytest.approx(0.05))
        assert any(n.startswith("C8") for n in m.notes)

    def test_guard_skipped_at_a_zero_median(self):
        # median of -1,-2,0,0,0,1,5 = 0 → guard skipped; latest 5% kept, not zeroed
        ebit = ebit_facts([-1.0, -2.0, 0.0, 0.0, 0.0, 1.0, 5.0])
        m = normalized_margin(ebit, REVENUE, {}, {}, False, P)
        assert m.median == 0.0
        assert (m.rule, m.value) == ("latest fiscal (guard skipped)", pytest.approx(0.05))

    def test_guard_lower_boundary_is_kept(self):
        # exactly 0.5 x median isn't "below": median of 10,12,8,11,9,10,5 = 10%
        m = normalized_margin(ebit_facts([*HISTORY, 5.0]), REVENUE, {}, {}, False, P)
        assert (m.rule, m.value) == ("latest fiscal", pytest.approx(0.05))

    def test_median_margin_routing_edges(self):
        assert uses_median_margin("Consumer Discretionary", "Motorcycle Manufacturers", P)
        # C6: all of GICS 453010, equipment included
        assert uses_median_margin(
            "Information Technology", "Semiconductor Materials & Equipment", P
        )

    def test_s6_opening_debt_must_be_the_prior_fiscal_year(self):
        debt = {date(2019, 12, 31): 50.0, date(2025, 12, 31): 100.0}
        assert complete_interest({}, debt, [date(2025, 12, 31)], 0.06) == {}

    def test_eps_with_s6_implied_interest(self):
        m = normalized_margin(ebit_facts([*HISTORY, 12.0]), REVENUE, {}, {}, False, P)
        one = {LAST: Fact(LAST, 1.0, "x")}
        interest = complete_interest({}, {date(2024, 12, 31): 40.0, LAST: 60.0}, [LAST], 0.06)
        shares = {LAST: Fact(LAST, 2.0, "x")}
        e = normalized_earnings(m, REVENUE, None, one, 0.25, interest, {}, shares)
        # interest = 0.06 x (40 + 60) / 2 = 3, no income; EPS = (12 x 0.75 - 3 x 0.75) / 2
        assert e.interest_expense == pytest.approx(3.0)
        assert e.eps == pytest.approx(3.375)
        assert "S6" in e.substitutions

    def test_non_positive_shares(self):
        m = normalized_margin(ebit_facts([*HISTORY, 12.0]), REVENUE, {}, {}, False, P)
        one = {LAST: Fact(LAST, 1.0, "x")}
        with pytest.raises(NoFairValue, match="diluted shares"):
            normalized_earnings(m, REVENUE, None, one, 0.2, one, one, {LAST: Fact(LAST, 0.0, "x")})


class TestZeroRevenue:
    def test_zero_revenue_outside_the_window_is_ignored(self):
        # ETN-style: Revenues tagged 0 in old years
        old = date(2012, 12, 31)
        ebit = {old: Fact(old, 5.0, "OperatingIncomeLoss")} | ebit_facts([*HISTORY, 12.0])
        m = normalized_margin(ebit, {old: 0.0} | REVENUE, {}, {}, False, P)
        assert m.value == pytest.approx(0.12)

    def test_zero_revenue_inside_the_window_is_no_fair_value(self):
        # VRT-style: a 0 inside the 7 years is a missing year, not a division by zero
        revenue = dict(REVENUE) | {ENDS[2]: 0.0}
        with pytest.raises(NoFairValue, match="7 fiscal years needed, 6"):
            normalized_margin(ebit_facts([*HISTORY, 12.0]), revenue, {}, {}, False, P)
