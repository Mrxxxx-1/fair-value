"""Debt, cash, excess cash, invested capital and the EV → equity bridge (SPEC.md;
DATA.md S4, S9, S10, S11). Fixture expectations are the raw 10-K values in
tests/fixtures/edgar and the yfinance balance-sheet CSVs, added by hand."""

from datetime import date
from pathlib import Path

import pytest

from fair_value.config import Parameters
from fair_value.data import yf
from fair_value.data.edgar import CompanyFacts, Fact
from fair_value.valuation.bridge import (
    BridgeInputs,
    Cash,
    Debt,
    DebtParts,
    cash_balance,
    equity_bridge,
    excess_cash,
    interest_bearing_debt,
    invested_capital,
)
from fair_value.valuation.common import NoFairValue

P = Parameters()
D = date(2025, 12, 31)
YF = Path(__file__).parent / "fixtures" / "yfinance"


def debt(value: float, *zero: str) -> Debt:
    return Debt(D, value, "total debt tag", assumed_zero=zero)


def cash(value: float, note: str | None = None) -> Cash:
    return Cash(D, value, "cash, equivalents and short-term investments", note=note)


def parts(**series: float) -> DebtParts:
    """DebtParts with one value per concept at D."""
    return DebtParts({name: {D: v} for name, v in series.items()})


def load(ticker: str) -> yf.YfRaw:
    return yf.load_raw(YF / ticker)


def values(f: CompanyFacts, concept: str) -> dict[date, float]:
    return {d: x.value for d, x in f.concept(concept).items()}


class TestInterestBearingDebt:
    def test_total_debt_tag_first(self):
        d = interest_bearing_debt(parts(debt_total=89.8, long_term_debt=87.2), {}, {})[D]
        assert (d.value, d.formula, d.substitution) == (89.8, "total debt tag", "S10")

    def test_noncurrent_plus_debt_current(self):
        # LongTermDebt (incl. current) + ShortTermBorrowings would count JNJ-style
        # current maturities twice; the balance-sheet split comes first.
        p = parts(
            long_term_debt=41.0,
            long_term_debt_noncurrent=39.0,
            long_term_debt_current=2.0,
            debt_current=8.5,
            short_term_borrowings=8.5,
        )
        assert interest_bearing_debt(p, {}, {})[D].value == 47.5

    def test_long_term_debt_already_includes_current_portion(self):
        p = parts(
            long_term_debt=87.0,
            long_term_debt_noncurrent=80.0,
            long_term_debt_current=7.0,
            short_term_borrowings=2.5,
        )
        assert interest_bearing_debt(p, {}, {})[D].value == 89.5  # not 87 + 7 + 2.5

    def test_short_term_from_its_parts(self):
        # KO-style: no ShortTermBorrowings tag; commercial paper + other borrowings
        p = parts(
            long_term_debt_noncurrent=42.0,
            long_term_debt_current=1.8,
            commercial_paper=1.5,
            other_short_term_borrowings=0.1,
        )
        d = interest_bearing_debt(p, {}, {})[D]
        assert d.value == pytest.approx(45.4)
        assert d.assumed_zero == ()

    def test_residual_plug(self):
        # LongTermDebt 90 incl. 5 current; DebtCurrent 12 = 5 + 7 short-term
        p = parts(long_term_debt=90.0, long_term_debt_current=5.0, debt_current=12.0)
        d = interest_bearing_debt(p, {D: 999.0}, {})[D]
        assert d.value == 97.0
        assert d.formula == "LongTermDebt + (DebtCurrent - current maturities)"

    def test_zero_residual_is_plugged(self):
        p = parts(long_term_debt=90.0, long_term_debt_current=5.0, debt_current=5.0)
        d = interest_bearing_debt(p, {D: 101.0}, {})[D]
        assert (d.value, d.formula) == (90.0, "LongTermDebt + (DebtCurrent - current maturities)")

    def test_negative_residual_is_not_plugged(self):
        p = parts(long_term_debt=90.0, long_term_debt_current=5.0, debt_current=4.0)
        d = interest_bearing_debt(p, {D: 101.0}, {})[D]
        assert (d.value, d.formula) == (101.0, "yfinance Total Debt")

    def test_incomplete_edgar_replaced_whole_by_yfinance(self):
        # CAT-style: noncurrent + short-term, current maturities untagged. yfinance
        # replaces the balance; it's never added to the partial 30 + 5.5.
        p = parts(long_term_debt_noncurrent=30.0, short_term_borrowings=5.5)
        d = interest_bearing_debt(p, {D: 43.3}, {})[D]
        assert (d.value, d.assumed_zero) == (43.3, ())

    def test_short_term_zero_only_without_yfinance(self):
        d = interest_bearing_debt(parts(long_term_debt=90.0), {}, {})[D]
        assert (d.value, d.assumed_zero) == (90.0, ("ShortTermBorrowings",))

    def test_no_zero_fill_without_long_term_debt_tag(self):
        # CAT FY2020-21 style: noncurrent + short-term, no current maturities, no
        # yfinance year. Zero-filling needs LongTermDebt itself, so no value.
        p = parts(long_term_debt_noncurrent=26.0, short_term_borrowings=5.4)
        assert interest_bearing_debt(p, {}, {}) == {}

    def test_capital_leases_stripped_from_yfinance(self):
        p = parts(long_term_debt_noncurrent=30.0)
        d = interest_bearing_debt(p, {D: 56.8}, {D: 16.5})[D]
        assert d.value == pytest.approx(40.3)  # 56.8 - 16.5
        assert (d.formula, d.lease_strip) == (
            "yfinance Total Debt - Capital Lease Obligations",
            16.5,
        )

    def test_leases_equal_to_total_debt_leave_zero(self):
        # "exceeds" is strict: equal amounts give a yfinance value of 0, no fall-through
        d = interest_bearing_debt(parts(long_term_debt=90.0), {D: 5.0}, {D: 5.0})[D]
        assert (d.value, d.formula) == (0.0, "yfinance Total Debt - Capital Lease Obligations")

    def test_lease_strip_is_noted_on_the_result(self):
        stripped = Debt(
            D, 40.3, "yfinance Total Debt - Capital Lease Obligations", lease_strip=16.5
        )
        mi = Fact(D, 0.0, "MinorityInterest")
        b = equity_bridge(100.0, BridgeInputs(stripped, cash(0.0), 0.0, 0.0, mi, 1.0))
        assert "S10: removed capital lease obligations 16" in b.notes[2]
        ic = invested_capital(1.0, stripped, cash(0.0), 10.0, P)
        assert any("removed capital lease obligations" in n for n in ic.notes)

    def test_negative_lease_row_is_not_stripped(self):
        d = interest_bearing_debt(parts(long_term_debt_noncurrent=30.0), {D: 38.4}, {D: -0.1})[D]
        assert (d.value, d.lease_strip) == (38.4, None)

    def test_leases_above_total_debt_fall_through(self):
        # no yfinance value; LongTermDebt tagged → zero-filled short-term
        d = interest_bearing_debt(parts(long_term_debt=90.0), {D: 5.0}, {D: 6.0})[D]
        assert (d.value, d.assumed_zero) == (90.0, ("ShortTermBorrowings",))
        p = parts(long_term_debt_noncurrent=30.0)
        assert interest_bearing_debt(p, {D: 5.0}, {D: 6.0}) == {}

    def test_no_long_term_debt_anywhere_no_value(self):
        p = parts(debt_current=9.3, long_term_debt_current=6.2)
        assert interest_bearing_debt(p, {}, {}) == {}

    @pytest.mark.parametrize(
        ("ticker", "end", "expected"),
        [
            ("AAPL", date(2025, 9, 27), 90_678e6 + 7_979e6),  # LongTermDebt + commercial paper
            ("MSFT", date(2026, 6, 30), 56_826e6 - 16_532e6),  # yfinance less capital leases
            ("NVDA", date(2026, 1, 25), 7_469e6 + 999e6),  # noncurrent + DebtCurrent
            ("XOM", date(2025, 12, 31), 34_241e6 + 9_296e6),  # LTD incl. leases + DebtCurrent
            ("JNJ", date(2025, 12, 28), 39_438e6 + 8_500e6),  # noncurrent + DebtCurrent
            ("KO", date(2025, 12, 31), 42_119e6 + 1_822e6 + 1_495e6 + 56e6),  # parts
            ("CAT", date(2025, 12, 31), 43_330e6 - 6e6),  # yfinance less capital leases
            ("DUK", date(2025, 12, 31), 89_836e6),  # DebtAndCapitalLeaseObligations
            ("KVUE", date(2025, 12, 28), 8_524e6),  # DebtLongtermAndShorttermCombinedAmount
        ],
    )
    def test_fixtures(self, facts, ticker, end, expected):
        f = facts(ticker)
        ends = list(values(f, "revenue"))
        raw = load(ticker)
        yf_debt, yf_leases = yf.total_debt(raw, ends), yf.capital_lease_obligations(raw, ends)
        debt = interest_bearing_debt(DebtParts.from_facts(f), yf_debt, yf_leases)
        assert debt[end].value == pytest.approx(expected)


class TestCash:
    def test_order(self):
        both = cash_balance({D: 10.0}, {D: 14.0}, {D: 5.0}, {D: 16.0})[D]
        assert (both.value, both.substitution) == (14.0, "S11")
        assert cash_balance({D: 10.0}, {}, {D: 5.0}, {D: 16.0})[D].value == 15.0
        assert cash_balance({D: 10.0}, {}, {}, {D: 16.0})[D].value == 16.0
        alone = cash_balance({D: 10.0}, {}, {}, {})[D]
        assert alone.value == 10.0
        assert alone.note is not None

    @pytest.mark.parametrize(
        ("ticker", "end", "expected"),
        [
            ("MSFT", date(2026, 6, 30), 76_843e6),  # combined tag
            ("KO", date(2025, 12, 31), 13_872e6),  # combined tag
            ("AAPL", date(2025, 9, 27), 35_934e6 + 18_763e6),  # cash + marketable securities
            ("NVDA", date(2026, 1, 25), 62_556e6),  # securities untagged in FY2026 → yfinance
            ("XOM", date(2025, 12, 31), 10_681e6),  # no securities → yfinance (= cash)
        ],
    )
    def test_fixtures(self, facts, ticker, end, expected):
        f = facts(ticker)
        yf_cash = yf.cash_and_short_term_investments(load(ticker), list(values(f, "revenue")))
        out = cash_balance(
            values(f, "cash"),
            values(f, "cash_and_short_term_investments"),
            values(f, "short_term_investments"),
            yf_cash,
        )
        assert out[end].value == pytest.approx(expected)


class TestInvestedCapital:
    def test_excess_cash_above_two_percent_of_revenue(self):
        assert excess_cash(30.0, 1000.0, P) == 10.0  # 30 - 0.02 x 1000
        assert excess_cash(15.0, 1000.0, P) == 0.0  # below the allowance

    def test_book_equity_plus_debt_minus_excess_cash(self):
        ic = invested_capital(73.733, debt(90.678), cash(35.934), 416.161, P)
        # excess = 35.934 - 8.32322 = 27.61078; IC = 73.733 + 90.678 - 27.61078 = 136.80022
        assert ic.excess_cash == pytest.approx(27.61078)
        assert ic.value == pytest.approx(136.80022)
        assert ic.substitutions == ("S10", "S11")

    def test_zero_filled_debt_and_cash_notes_are_carried(self):
        ic = invested_capital(1.0, debt(5.0, "ShortTermBorrowings"), cash(1.0, "none"), 10.0, P)
        assert any("ShortTermBorrowings" in n for n in ic.notes)
        assert "S11: none" in ic.notes


class TestEquityBridge:
    def test_all_claims_deducted(self):
        inputs = BridgeInputs(
            debt=debt(89.836),
            cash=cash(0.245),
            leases=1.271,
            pension=0.5,
            minority_interest=Fact(D, 1.177, "MinorityInterest"),
            diluted_shares=0.78,
        )
        b = equity_bridge(200.0, inputs)
        # 200 - (89.836 - 0.245) - 1.271 - 0.5 - 1.177 = 107.461; / 0.78 = 137.7705...
        assert b.net_debt == pytest.approx(89.591)
        assert b.equity_value == pytest.approx(107.461)
        assert b.per_share == pytest.approx(107.461 / 0.78)
        assert b.substitutions == ("S10", "S11")

    def test_missing_leases_and_pension_are_zero_under_s4(self):
        mi = Fact(D, 0.0, "not reported", "S9")
        inputs = BridgeInputs(debt(10.0), cash(30.0), None, None, mi, 2.0)
        b = equity_bridge(100.0, inputs)
        # 100 - (10 - 30) - 0 - 0 - 0 = 120; / 2 = 60
        assert b.per_share == 60.0
        assert b.substitutions == ("S10", "S11", "S4", "S9")
        assert len(b.notes) == 5  # debt and cash sources, lease, pension, minority

    def test_no_shares(self):
        mi = Fact(D, 0.0, "MinorityInterest")
        inputs = BridgeInputs(debt(0.0), cash(0.0), 0.0, 0.0, mi, 0.0)
        with pytest.raises(NoFairValue, match="diluted shares"):
            equity_bridge(1.0, inputs)


def test_cat_fy2021_has_no_debt_value(facts):
    # Only the noncurrent tag and short-term borrowings, no yfinance year: S10 step 4
    # zero-fills only on a LongTermDebt tag, so C7 drops this year from the window.
    f = facts("CAT")
    ends = list(values(f, "revenue"))
    raw = load("CAT")
    debt = interest_bearing_debt(
        DebtParts.from_facts(f), yf.total_debt(raw, ends), yf.capital_lease_obligations(raw, ends)
    )
    assert date(2021, 12, 31) not in debt
    assert date(2022, 12, 31) in debt
