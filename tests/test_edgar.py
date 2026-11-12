"""EDGAR parsing. Expected values were read from the raw 10-K records in
tests/fixtures/edgar, not from the parser's output."""

from datetime import date
from typing import Any

import pytest

from fair_value.data.edgar import CompanyFacts, sec_user_agent
from fair_value.data.edgar_tags import CONCEPTS


def make_facts(tags: dict[str, dict[str, list[dict[str, Any]]]]) -> CompanyFacts:
    """Build a tiny company-facts payload: {tag: {unit: [records]}}."""
    return CompanyFacts(
        {"facts": {"us-gaap": {tag: {"units": units} for tag, units in tags.items()}}}
    )


def rec(end: str, val: float, filed: str, start: str | None = None, form: str = "10-K"):
    r: dict[str, Any] = {"end": end, "val": val, "filed": filed, "form": form}
    if start:
        r["start"] = start
    return r


# ---- annual series rules (DATA.md, "EDGAR handling rules") ----


class TestAnnualRules:
    def test_latest_filing_wins_on_restatement(self):
        f = make_facts(
            {
                "Revenues": {
                    "USD": [
                        rec("2021-12-31", 100.0, "2022-02-01", "2021-01-01"),
                        rec("2021-12-31", 80.0, "2024-02-01", "2021-01-01"),
                        rec("2021-12-31", 100.0, "2023-02-01", "2021-01-01"),
                    ]
                }
            }
        )
        assert f.concept("revenue")[date(2021, 12, 31)].value == 80.0

    def test_quarterly_durations_and_10q_forms_are_dropped(self):
        f = make_facts(
            {
                "Revenues": {
                    "USD": [
                        rec("2021-12-31", 400.0, "2022-02-01", "2021-01-01"),
                        rec("2021-12-31", 110.0, "2022-02-01", "2021-10-01"),  # Q4 in a 10-K
                        rec("2022-03-31", 120.0, "2022-05-01", "2022-01-01", form="10-Q"),
                    ]
                }
            }
        )
        assert {d: x.value for d, x in f.concept("revenue").items()} == {date(2021, 12, 31): 400.0}

    def test_53_week_year_is_kept(self):
        f = make_facts({"Revenues": {"USD": [rec("2023-01-01", 5.0, "2023-02-01", "2021-12-27")]}})
        assert date(2023, 1, 1) in f.concept("revenue")  # 370 days

    def test_unit_preference_over_listing_order(self):
        f = make_facts(
            {
                "EarningsPerShareDiluted": {
                    "pure": [rec("2021-12-31", 999.0, "2022-02-01", "2021-01-01")],
                    "USD/shares": [rec("2021-12-31", 2.5, "2022-02-01", "2021-01-01")],
                }
            }
        )
        assert f.concept("eps_diluted")[date(2021, 12, 31)].value == 2.5

    def test_first_tag_in_priority_order_wins_per_year(self):
        f = make_facts(
            {
                "SalesRevenueNet": {
                    "USD": [
                        rec("2016-12-31", 1.0, "2017-02-01", "2016-01-01"),
                        rec("2017-12-31", 2.0, "2018-02-01", "2017-01-01"),
                    ]
                },
                "Revenues": {"USD": [rec("2017-12-31", 3.0, "2018-02-01", "2017-01-01")]},
            }
        )
        rev = f.concept("revenue")
        assert (rev[date(2016, 12, 31)].source, rev[date(2016, 12, 31)].value) == (
            "SalesRevenueNet",
            1.0,
        )
        assert (rev[date(2017, 12, 31)].source, rev[date(2017, 12, 31)].value) == ("Revenues", 3.0)


# ---- real fixtures ----


class TestRealFixtures:
    def test_aapl_fy2025_revenue(self, facts):
        fact = facts("AAPL").concept("revenue")[date(2025, 9, 27)]
        assert fact.value == 416_161_000_000
        assert fact.source == "RevenueFromContractWithCustomerExcludingAssessedTax"

    def test_jnj_2021_revenue_uses_restated_value_after_kenvue_spin(self, facts):
        # Filed as 93,775M in 2022 and 2023; restated to 78,740M in the 2024 10-K.
        assert facts("JNJ").concept("revenue")[date(2022, 1, 2)].value == 78_740_000_000

    def test_ko_revenue_tag_switch(self, facts):
        rev = facts("KO").concept("revenue")
        assert rev[date(2015, 12, 31)].source == "SalesRevenueGoodsNet"
        assert rev[date(2015, 12, 31)].value == 44_294_000_000
        assert rev[date(2016, 12, 31)].source == "Revenues"
        assert rev[date(2017, 12, 31)].value == 36_212_000_000  # restated in the 2019 10-K

    def test_mature_companies_have_ten_years_of_diluted_eps(self, facts):
        for ticker in ("AAPL", "MSFT", "NVDA", "XOM", "JNJ", "KO", "CAT", "DUK"):
            assert len(facts(ticker).concept("eps_diluted")) >= 10, ticker


class TestS5Ebit:
    def test_xom_ebit_is_pretax_plus_interest(self, facts):
        fact = facts("XOM").ebit()[date(2025, 12, 31)]
        assert fact.value == 41_268_000_000 + 603_000_000
        assert fact.substitution == "S5"

    def test_jnj_uses_operating_income_while_tagged(self, facts):
        ebit = facts("JNJ").ebit()
        assert ebit[date(2014, 12, 28)].value == 21_590_000_000
        assert ebit[date(2014, 12, 28)].substitution is None
        assert ebit[date(2025, 12, 28)].substitution == "S5"

    def test_no_ebit_when_interest_missing_too(self):
        pretax_tag = CONCEPTS["pretax_income"][0]
        f = make_facts({pretax_tag: {"USD": [rec("2021-12-31", 50.0, "2022-02-01", "2021-01-01")]}})
        # S6's implied interest needs the A yield and debt; the valuation layer applies it.
        assert f.ebit() == {}


class TestDandA:
    def test_msft_d_and_a_from_parts(self, facts):
        fact = facts("MSFT").d_and_a()[date(2026, 6, 30)]
        assert fact.value == 34_300_000_000 + 4_700_000_000
        assert fact.source == "depreciation + amortization"

    def test_combined_tag_preferred_over_parts(self):
        f = make_facts(
            {
                "DepreciationDepletionAndAmortization": {
                    "USD": [rec("2021-12-31", 10.0, "2022-02-01", "2021-01-01")]
                },
                "Depreciation": {"USD": [rec("2021-12-31", 7.0, "2022-02-01", "2021-01-01")]},
                "AmortizationOfIntangibleAssets": {
                    "USD": [rec("2021-12-31", 1.0, "2022-02-01", "2021-01-01")]
                },
            }
        )
        assert f.d_and_a()[date(2021, 12, 31)].value == 10.0


class TestS7Shares:
    def test_xom_uses_basic_after_diluted_stops(self, facts):
        shares = facts("XOM").diluted_shares()
        assert shares[date(2013, 12, 31)].value == 4_419_000_000
        assert shares[date(2013, 12, 31)].substitution is None
        assert shares[date(2025, 12, 31)].value == 4_305_000_000
        assert shares[date(2025, 12, 31)].substitution == "S7"


class TestS9MinorityInterestAndEquity:
    def test_tag_used_when_present(self, facts):
        mi = facts("KO").minority_interest()[date(2025, 12, 31)]
        assert (mi.value, mi.substitution) == (2_106_000_000, None)

    def test_derived_from_two_equity_tags(self):
        f = make_facts(
            {
                "StockholdersEquity": {"USD": [rec("2021-12-31", 100.0, "2022-02-01")]},
                "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest": {
                    "USD": [rec("2021-12-31", 107.0, "2022-02-01")]
                },
            }
        )
        mi = f.minority_interest()[date(2021, 12, 31)]
        assert (mi.value, mi.substitution) == (7.0, "S9")

    def test_zero_when_nothing_tagged(self, facts):
        mi = facts("AAPL").minority_interest()[date(2025, 9, 27)]
        assert (mi.value, mi.substitution) == (0.0, "S9")

    def test_jnj_book_equity_from_equity_including_nci(self, facts):
        eq = facts("JNJ").book_equity()[date(2025, 12, 28)]
        assert eq.value == 81_544_000_000  # no MinorityInterest tag, so S9 gives 0
        assert eq.substitution == "S9"


class TestPension:
    def test_jnj_net_liability_tag(self, facts):
        assert facts("JNJ").pension_liability()[date(2025, 12, 28)].value == 6_957_000_000

    @pytest.mark.parametrize(("funded_status", "liability"), [(-40.0, 40.0), (15.0, 0.0)])
    def test_funded_status_fallback_is_negated_and_floored(self, funded_status, liability):
        f = make_facts(
            {
                "DefinedBenefitPlanFundedStatusOfPlan": {
                    "USD": [rec("2021-12-31", funded_status, "2022-02-01")]
                }
            }
        )
        assert f.pension_liability()[date(2021, 12, 31)].value == liability

    def test_missing_stays_missing_for_the_bridge(self, facts):
        assert facts("AAPL").pension_liability() == {}  # bridge applies S4


class TestAnnualBoundaries:
    @pytest.mark.parametrize(("start", "kept"), [("2021-01-15", True), ("2021-01-16", False)])
    def test_duration_lower_bound(self, start, kept):
        # 2021-01-15 → 2021-12-31 = 350 days (kept); 2021-01-16 = 349 days (dropped).
        f = make_facts({"Revenues": {"USD": [rec("2021-12-31", 1.0, "2022-02-01", start)]}})
        assert (date(2021, 12, 31) in f.concept("revenue")) is kept

    @pytest.mark.parametrize(("start", "kept"), [("2020-12-16", True), ("2020-12-15", False)])
    def test_duration_upper_bound(self, start, kept):
        # 2020-12-16 → 2021-12-31 = 380 days (kept); 2020-12-15 = 381 days (dropped).
        f = make_facts({"Revenues": {"USD": [rec("2021-12-31", 1.0, "2022-02-01", start)]}})
        assert (date(2021, 12, 31) in f.concept("revenue")) is kept

    @pytest.mark.parametrize("form", ["10-K/A", "10-KT"])
    def test_amended_and_transition_forms_accepted(self, form):
        f = make_facts(
            {"Revenues": {"USD": [rec("2021-12-31", 9.0, "2022-02-01", "2021-01-01", form)]}}
        )
        assert f.concept("revenue")[date(2021, 12, 31)].value == 9.0


class TestS6Interest:
    def test_cat_takes_yfinance_interest_when_edgar_has_none(self, facts):
        cat = facts("CAT")
        assert cat.concept("interest_expense") == {}
        interest = cat.interest_expense({date(2025, 12, 31): 502_000_000})
        assert (interest[date(2025, 12, 31)].value, interest[date(2025, 12, 31)].substitution) == (
            502_000_000,
            "S6",
        )

    def test_edgar_value_beats_fallback(self, facts):
        interest = facts("XOM").interest_expense({date(2025, 12, 31): 1.0})
        assert interest[date(2025, 12, 31)].value == 603_000_000

    def test_s5_with_s6_interest_records_both(self):
        f = make_facts(
            {
                CONCEPTS["pretax_income"][0]: {
                    "USD": [rec("2021-12-31", 50.0, "2022-02-01", "2021-01-01")]
                }
            }
        )
        fact = f.ebit(interest_fallback={date(2021, 12, 31): 4.0})[date(2021, 12, 31)]
        assert (fact.value, fact.substitution) == (54.0, "S5+S6")


class TestEquityAndPensionPriority:
    def test_book_equity_subtracts_tagged_minority_interest(self):
        f = make_facts(
            {
                "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest": {
                    "USD": [rec("2021-12-31", 107.0, "2022-02-01")]
                },
                "MinorityInterest": {"USD": [rec("2021-12-31", 7.0, "2022-02-01")]},
            }
        )
        eq = f.book_equity()[date(2021, 12, 31)]
        assert (eq.value, eq.substitution) == (100.0, None)

    def test_net_liability_tag_beats_funded_status(self):
        f = make_facts(
            {
                "PensionAndOtherPostretirementDefinedBenefitPlansLiabilitiesNoncurrent": {
                    "USD": [rec("2021-12-31", 30.0, "2022-02-01")]
                },
                "DefinedBenefitPlanFundedStatusOfPlan": {
                    "USD": [rec("2021-12-31", -45.0, "2022-02-01")]
                },
            }
        )
        assert f.pension_liability()[date(2021, 12, 31)].value == 30.0


def test_user_agent_required(monkeypatch):
    monkeypatch.delenv("SEC_USER_AGENT", raising=False)
    with pytest.raises(RuntimeError, match="SEC_USER_AGENT"):
        sec_user_agent()


def test_empty_units_block_has_no_values():
    # CAH tags InterestExpenseNonoperating with an empty units block
    f = make_facts({"InterestExpense": {}})
    assert f.concept("interest_expense") == {}


class TestRevenueRules:
    """C26: the tag order stays; non-positive values and values below operating income
    (when a later tag is larger) are skipped, with the skip recorded."""

    Y = "2024-12-31"
    D = date(2024, 12, 31)

    def facts(self, **tags):
        return make_facts(
            {tag: {"USD": [rec(self.Y, v, "2025-02-01", "2024-01-01")]} for tag, v in tags.items()}
        )

    def test_partial_tag_below_operating_income_loses_to_a_larger_one(self):
        # GIS: Revenues 2.0 (a part) beside 19.5 total, operating income 3.3
        f = self.facts(
            Revenues=2.0,
            RevenueFromContractWithCustomerExcludingAssessedTax=19.5,
            OperatingIncomeLoss=3.3,
        )
        rev, rejected = f.revenue()
        assert (rev[self.D].value, rev[self.D].source) == (
            19.5,
            "RevenueFromContractWithCustomerExcludingAssessedTax",
        )
        note = rev[self.D].note
        assert note is not None and "below operating income" in note
        assert rejected == []

    def test_below_operating_income_without_a_larger_tag_is_kept(self):
        f = self.facts(Revenues=2.0, OperatingIncomeLoss=3.3)
        rev, _ = f.revenue()
        assert (rev[self.D].value, rev[self.D].note) == (2.0, None)

    def test_non_positive_tag_is_skipped_for_the_next(self):
        # ETN/VRT: Revenues tagged 0
        f = self.facts(Revenues=0.0, RevenueFromContractWithCustomerExcludingAssessedTax=24.9)
        rev, _ = f.revenue()
        assert rev[self.D].value == 24.9
        assert rev[self.D].note == "C26: 2024-12-31 Revenues 0 not positive; skipped"

    def test_every_tag_non_positive_stays_missing(self):
        f = self.facts(Revenues=0.0, RevenueFromContractWithCustomerExcludingAssessedTax=-1.0)
        rev, rejected = f.revenue()
        assert self.D not in rev
        assert rejected == [self.D]

    def test_first_tag_wins_when_it_is_positive_and_at_least_operating_income(self):
        f = self.facts(
            Revenues=3.3,
            RevenueFromContractWithCustomerExcludingAssessedTax=19.5,
            OperatingIncomeLoss=3.3,
        )
        rev, _ = f.revenue()
        assert (rev[self.D].value, rev[self.D].note) == (3.3, None)  # equal to OI is kept

    def test_zero_then_partial_then_total(self):
        f = self.facts(
            Revenues=0.0,
            RevenueFromContractWithCustomerExcludingAssessedTax=2.0,
            RevenueFromContractWithCustomerIncludingAssessedTax=19.5,
            OperatingIncomeLoss=3.3,
        )
        rev, _ = f.revenue()
        assert rev[self.D].value == 19.5
        note = rev[self.D].note or ""
        assert "not positive" in note and "below operating income" in note


class TestPointInTime:
    """Backtest as-of filtering: a filing after the as-of date is invisible."""

    def test_restatement_filed_after_as_of_is_not_visible(self):
        records = [
            rec("2021-12-31", 100.0, "2022-02-15", "2021-01-01"),
            rec("2021-12-31", 80.0, "2024-02-15", "2021-01-01"),  # restated later
        ]
        raw = {"facts": {"us-gaap": {"Revenues": {"units": {"USD": records}}}}}
        as_of_2023 = CompanyFacts(raw, as_of=date(2023, 6, 30))
        assert as_of_2023.concept("revenue")[date(2021, 12, 31)].value == 100.0
        assert CompanyFacts(raw).concept("revenue")[date(2021, 12, 31)].value == 80.0

    def test_filing_on_the_as_of_date_is_visible_and_later_years_are_not(self):
        records = [
            rec("2021-12-31", 100.0, "2022-02-15", "2021-01-01"),
            rec("2022-12-31", 110.0, "2023-02-15", "2022-01-01"),
        ]
        raw = {"facts": {"us-gaap": {"Revenues": {"units": {"USD": records}}}}}
        on_filing_day = CompanyFacts(raw, as_of=date(2022, 2, 15)).concept("revenue")
        assert list(on_filing_day) == [date(2021, 12, 31)]
        assert CompanyFacts(raw, as_of=date(2022, 2, 14)).concept("revenue") == {}

    def test_as_of_reaches_derived_series(self, facts):
        # NVDA's FY2022 diluted shares: 2,535M was filed 2024-02-21 (the latest 10-K
        # with that year); as of 2023-06-30 only earlier filings count
        import json
        from pathlib import Path

        raw = json.loads((Path(__file__).parent / "fixtures" / "edgar" / "NVDA.json").read_text())
        shares = CompanyFacts(raw, as_of=date(2023, 6, 30)).diluted_shares()
        assert all(f.filed is not None and f.filed <= date(2023, 6, 30) for f in shares.values())
        assert max(shares) <= date(2023, 1, 29)
        assert facts("NVDA").diluted_shares()[date(2022, 1, 30)].filed == date(2024, 2, 21)
