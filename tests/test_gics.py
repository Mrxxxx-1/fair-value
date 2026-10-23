"""Static GICS map (DATA.md, "GICS industry"). Expected codes are read from the
published GICS structure, not from the map."""

from dataclasses import replace
from pathlib import Path

import pandas as pd
import pytest

from fair_value.data.gics import SUB_INDUSTRIES, GicsMapError, check_constituents, industry_code
from fair_value.data.universe import Constituent, parse_constituents

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def constituents() -> list[Constituent]:
    return parse_constituents(pd.read_csv(FIXTURES / "universe" / "sp500_wikipedia.csv"))


def test_structure_size():
    # GICS 2023: 163 sub-industries in 74 industries, 11 sectors
    assert len(SUB_INDUSTRIES) == 163
    assert len({s.industry_code for s in SUB_INDUSTRIES.values()}) == 74
    assert len({s.sector for s in SUB_INDUSTRIES.values()}) == 11


def test_codes_nest():
    for entry in SUB_INDUSTRIES.values():
        assert len(entry.code) == 8 and len(entry.industry_code) == 6
        assert entry.code.startswith(entry.industry_code)


def test_known_industries():
    assert industry_code("Semiconductors") == "453010"
    assert industry_code("Semiconductor Materials & Equipment") == "453010"
    assert industry_code("Broadline Retail") == "255030"
    assert industry_code("Transaction & Payment Processing Services") == "402010"
    assert industry_code("Data Center REITs") == "601080"


def test_every_fixture_constituent_is_mapped(constituents):
    check_constituents(constituents)  # all 503 rows, 126 sub-industry strings


def test_unknown_string_stops_the_run(constituents):
    renamed = replace(constituents[0], sub_industry="Industrial Conglomerates & Holdings")
    with pytest.raises(
        GicsMapError, match="not in the GICS map: 'Industrial Conglomerates & Holdings'"
    ):
        check_constituents([*constituents, renamed])


def test_sector_disagreement_stops_the_run(constituents):
    moved = replace(constituents[0], sub_industry="Semiconductors", sector="Industrials")
    with pytest.raises(GicsMapError, match="'Semiconductors': Wikipedia 'Industrials'"):
        check_constituents([moved])


def test_all_problems_listed_at_once():
    a = Constituent("AAA", "A", "Energy", "Space Mining", 1, 1)
    b = Constituent("BBB", "B", "Energy", "Semiconductors", 2, 2)
    with pytest.raises(GicsMapError) as err:
        check_constituents([a, b])
    assert "'Space Mining'" in str(err.value)
    assert "'Semiconductors'" in str(err.value)
