import json
from pathlib import Path

import pytest

from fair_value.data.edgar import CompanyFacts

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def facts():
    """Load a ticker's EDGAR fixture: facts("AAPL")."""

    def load(ticker: str) -> CompanyFacts:
        return CompanyFacts(json.loads((FIXTURES / "edgar" / f"{ticker}.json").read_text()))

    return load
