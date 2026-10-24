"""Routing by GICS (SPEC.md, "Universe"; DATA.md C15). Counts are from the
constituents fixture."""

from collections import Counter
from pathlib import Path

import pandas as pd
import pytest

from fair_value.config import Parameters
from fair_value.data.universe import parse_constituents
from fair_value.screen.routing import route

P = Parameters()


@pytest.mark.parametrize(
    ("ticker", "sub_industry", "model"),
    [
        ("AAPL", "Technology Hardware, Storage & Peripherals", "operating"),
        ("JPM", "Diversified Banks", "financial"),
        ("AGNC", "Mortgage REITs", "financial"),  # mortgage REITs stay in Financials
        ("DUK", "Electric Utilities", "utility"),
        ("PLD", "Industrial REITs", "reit"),
        ("CBRE", "Real Estate Services", "operating"),  # C15: industry group 6020
        ("CSGP", "Real Estate Services", "operating"),
        ("BRK.B", "Multi-Sector Holdings", None),
        ("BRK.A", "Multi-Sector Holdings", None),
    ],
)
def test_route(ticker, sub_industry, model):
    assert route(ticker, sub_industry, P) == model


def test_fixture_routes():
    table = pd.read_csv(Path(__file__).parent / "fixtures" / "universe" / "sp500_wikipedia.csv")
    routed = Counter(route(c.ticker, c.sub_industry, P) for c in parse_constituents(table))
    sectors = Counter(table["GICS Sector"])
    # every Financials row except BRK.B; every Real Estate row except CBRE and CSGP
    assert routed["financial"] == sectors["Financials"] - 1
    assert routed["utility"] == sectors["Utilities"]
    assert routed["reit"] == sectors["Real Estate"] - 2
    assert routed[None] == 1  # only BRK.B is listed
