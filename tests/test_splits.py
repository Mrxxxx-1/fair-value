"""C24: EDGAR share counts filed before a split are scaled to split-adjusted prices.
NVDA values are the raw 10-K figures and yfinance split history in tests/fixtures."""

from datetime import date
from pathlib import Path

import pytest

from fair_value.data import yf
from fair_value.data.edgar import Fact
from fair_value.valuation.common import split_adjusted

RUN = date(2026, 10, 22)


def test_scaled_by_splits_after_the_filing_date():
    shares = {
        date(2022, 1, 30): Fact(date(2022, 1, 30), 2_535.0, "Diluted", filed=date(2024, 2, 21)),
        date(2023, 1, 29): Fact(date(2023, 1, 29), 25_070.0, "Diluted", filed=date(2025, 2, 26)),
    }
    splits = {date(2021, 7, 20): 4.0, date(2024, 6, 10): 10.0}
    out, notes = split_adjusted(shares, splits, RUN)
    # filed 2024-02-21: only the 2024-06-10 10-for-1 split comes after → x10
    assert out[date(2022, 1, 30)].value == 25_350.0
    assert out[date(2023, 1, 29)].value == 25_070.0  # filed after both splits
    assert notes == ["C24: 2022-01-30 diluted shares x10 for splits after 2024-02-21"]


def test_reverse_split_and_run_date_bound():
    shares = {
        date(2010, 12, 31): Fact(date(2010, 12, 31), 1_320.0, "Diluted", filed=date(2011, 2, 28))
    }
    # a 1-for-3 reverse split divides; a split after the run date is ignored
    out, _ = split_adjusted(shares, {date(2012, 7, 3): 1 / 3, date(2027, 1, 1): 2.0}, RUN)
    assert out[date(2010, 12, 31)].value == pytest.approx(440.0)


def test_no_filing_date_is_left_alone():
    shares = {date(2020, 12, 31): Fact(date(2020, 12, 31), 100.0, "derived")}
    out, notes = split_adjusted(shares, {date(2024, 1, 1): 2.0}, RUN)
    assert (out[date(2020, 12, 31)].value, notes) == (100.0, [])


def test_nvda_fixture(facts):
    raw = yf.load_raw(Path(__file__).parent / "fixtures" / "yfinance" / "NVDA")
    splits = yf.split_history(raw)
    assert splits[date(2024, 6, 10)] == 10.0
    out, _ = split_adjusted(facts("NVDA").diluted_shares(), splits, RUN)
    # FY2021 (2,510M, filed 2023-02-24) and FY2022 (2,535M, filed 2024-02-21) predate the
    # 10-for-1; FY2023 onwards were last filed after it
    assert out[date(2021, 1, 31)].value == pytest.approx(25_100e6)
    assert out[date(2022, 1, 30)].value == pytest.approx(25_350e6)
    assert out[date(2023, 1, 29)].value == pytest.approx(25_070e6)


def test_facts_carry_their_filing_date(facts):
    f = facts("NVDA").diluted_shares()[date(2022, 1, 30)]
    assert f.filed == date(2024, 2, 21)


def test_split_dates_at_the_bounds():
    filed = date(2024, 6, 10)
    shares = {date(2024, 1, 31): Fact(date(2024, 1, 31), 100.0, "Diluted", filed=filed)}
    # a split on the filing date is already in the filing; one on the run date counts
    out, _ = split_adjusted(shares, {filed: 10.0, RUN: 2.0}, RUN)
    assert out[date(2024, 1, 31)].value == 200.0
