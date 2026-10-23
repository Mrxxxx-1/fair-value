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
