from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from fair_value.data.universe import Constituent, cik_flags, parse_constituents

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture(scope="module")
def constituents() -> dict[str, Constituent]:
    table = pd.read_csv(FIXTURES / "universe" / "sp500_wikipedia.csv")
    return {c.ticker: c for c in parse_constituents(table)}


def test_all_rows_parsed(constituents):
    assert len(constituents) == 503


def test_xom_cik_overridden_to_the_company_with_history(constituents):
    xom = constituents["XOM"]
    assert (xom.cik, xom.listed_cik, xom.cik_overridden) == (34088, 2115436, True)


def test_unaffected_ticker_keeps_listed_cik(constituents):
    aapl = constituents["AAPL"]
    assert (aapl.cik, aapl.cik_overridden) == (320193, False)


def test_share_class_symbol_for_yfinance(constituents):
    assert constituents["BRK.B"].yf_symbol == "BRK-B"


class TestCikFlags:
    def test_clean_company_has_no_flags(self, constituents):
        assert cik_flags(constituents["AAPL"], {"AAPL": 320193}, annual_years=19) == []

    def test_xom_holdco_listing_is_consistent_but_history_is_checked(self, constituents):
        # Both sources list the holdco 2115436; the override points at 34088 with 19 years.
        assert cik_flags(constituents["XOM"], {"XOM": 2115436}, annual_years=19) == []

    def test_new_holdco_without_override_is_flagged(self, constituents):
        # An XOM-style case nobody has overridden yet: the mapped CIK has no history.
        flags = cik_flags(constituents["KO"], {"KO": 21344}, annual_years=0)
        assert flags == ["only 0 annual years under CIK 21344; check for a predecessor"]

    def test_sources_disagree(self, constituents):
        flags = cik_flags(constituents["KO"], {"KO": 999}, annual_years=19)
        assert flags == ["Wikipedia CIK 21344 differs from SEC CIK 999"]

    def test_share_class_looked_up_with_dash(self, constituents):
        assert cik_flags(constituents["BRK.B"], {"BRK-B": 1067983}, annual_years=19) == []

    def test_missing_from_sec_map(self, constituents):
        assert cik_flags(constituents["KO"], {}, annual_years=19) == [
            "ticker not in SEC ticker map"
        ]


def test_gics_fields(constituents):
    jpm, duk, pld = constituents["JPM"], constituents["DUK"], constituents["PLD"]
    assert (jpm.sector, duk.sector, pld.sector) == ("Financials", "Utilities", "Real Estate")
    assert constituents["XOM"].sub_industry == "Integrated Oil & Gas"


class TestMembership:
    """Rebuilding past S&P 500 members from today's list and the changes table."""

    @staticmethod
    def changes():
        from fair_value.data.universe import parse_changes

        table = pd.DataFrame(
            {
                "date": ["October 30, 2026", "June 23, 2025", "March 31, 2016", "March 1, 2016"],
                "added": ["OKTA", "NEW", "LATE", "OLD"],
                "added_name": ["Okta", "New Co", "Late Co", "Old Co"],
                "removed": ["KVUE", None, "GONE", None],
                "removed_name": ["Kenvue", None, "Gone Co", None],
                "reason": ["Kimberly-Clark acquired Kenvue.", "Cap change", "x", "y"],
            }
        )
        return parse_changes(table)

    def test_parse(self):
        first = self.changes()[0]
        assert (first.effective, first.added, first.removed, first.removed_name) == (
            date(2026, 10, 30),
            "OKTA",
            "KVUE",
            "Kenvue",
        )
        assert self.changes()[1].removed is None  # an addition with no removal

    def test_changes_after_the_date_are_undone(self):
        from fair_value.data.universe import members_as_of

        today = {
            "OKTA": "Okta",
            "NEW": "New Co",
            "LATE": "Late Co",
            "OLD": "Old Co",
            "AAPL": "Apple",
        }
        # As of 2025-12-31: OKTA's addition is undone and Kenvue is back; NEW (2025-06-23) stays
        assert members_as_of(today, self.changes(), date(2025, 12, 31)) == {
            "NEW": "New Co",
            "LATE": "Late Co",
            "OLD": "Old Co",
            "AAPL": "Apple",
            "KVUE": "Kenvue",
        }

    def test_change_on_the_date_already_applies(self):
        from fair_value.data.universe import members_as_of

        today = {"LATE": "Late Co", "OLD": "Old Co"}
        # (Kenvue, removed in 2026, is back at both dates)
        # 2016-03-31: LATE replaced GONE that day, so at the close LATE is in, GONE out
        assert members_as_of(today, self.changes(), date(2016, 3, 31)) == today | {"KVUE": "Kenvue"}
        # a day earlier, GONE is back and LATE isn't in yet
        assert members_as_of(today, self.changes(), date(2016, 3, 30)) == {
            "OLD": "Old Co",
            "GONE": "Gone Co",
            "KVUE": "Kenvue",
        }
