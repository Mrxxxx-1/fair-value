"""C24: EDGAR share counts filed before a split are scaled to split-adjusted prices.
NVDA values are the raw 10-K figures and yfinance split history in tests/fixtures."""

from datetime import date
from pathlib import Path

import pytest

from fair_value.data import yf
from fair_value.data.edgar import Fact
from fair_value.valuation.common import split_adjusted, unit_repaired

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


class TestUnitRepair:
    """C30: share counts in the wrong unit are rescaled onto the latest year of 1M+ shares."""

    @staticmethod
    def series(*values):
        return {
            date(2016 + i, 12, 31): Fact(date(2016 + i, 12, 31), v, "Diluted")
            for i, v in enumerate(values)
        }

    def test_middle_run_in_thousands(self):
        # WRB-style: 2017-2018 in thousands between correct years
        out, notes = unit_repaired(self.series(390e6, 391e3, 392e3, 393e6), 10**2.5, 1e6)
        assert [x.value for x in out.values()] == [390e6, 391e6, 392e6, 393e6]
        assert notes == [
            "C30: 2017-12-31 diluted shares x1,000 (unit error)",
            "C30: 2018-12-31 diluted shares x1,000 (unit error)",
        ]

    def test_latest_years_small(self):
        # MCD-style: the recent counts are the small ones
        out, _ = unit_repaired(self.series(745e6, 747e6, 746e3, 744e3), 10**2.5, 1e6)
        assert [x.value for x in out.values()] == [745e6, 747e6, 746e6, 744e6]

    def test_millions_unit(self):
        # HST/PCAR-style: x1,000,000
        out, _ = unit_repaired(self.series(705.0, 706.0, 706e6), 10**2.5, 1e6)
        assert [x.value for x in out.values()] == pytest.approx([705e6, 706e6, 706e6])

    def test_real_jumps_are_left_alone(self):
        # a merger or IPO (here x15) is below the 316x break
        shares = self.series(100e6, 1_500e6, 1_510e6)
        out, notes = unit_repaired(shares, 10**2.5, 1e6)
        assert (out, notes) == (shares, [])

    def test_break_threshold(self):
        # 300x is below the 10^2.5 (316x) break and left alone; 320x rounds to x1,000
        left, _ = unit_repaired(self.series(400e3, 120e6), 10**2.5, 1e6)
        assert [x.value for x in left.values()] == [400e3, 120e6]
        fixed, _ = unit_repaired(self.series(400e3, 128e6), 10**2.5, 1e6)
        assert [x.value for x in fixed.values()] == [400e6, 128e6]

    def test_large_earlier_run_is_divided(self):
        # SHW 2007: a count 1,000x too large is divided onto the latest scale
        out, notes = unit_repaired(self.series(250.4e9, 251e6, 250.4e6), 10**2.5, 1e6)
        assert [x.value for x in out.values()] == pytest.approx([250.4e6, 251e6, 250.4e6])
        assert notes == ["C30: 2016-12-31 diluted shares /1,000 (unit error)"]
        # NTRS 2008: 1,000,000x too large
        out, notes = unit_repaired(self.series(192.2e12, 192.5e6, 192.2e6), 10**2.5, 1e6)
        assert next(iter(out.values())).value == pytest.approx(192.2e6)
        assert notes == ["C30: 2016-12-31 diluted shares /1,000,000 (unit error)"]

    def test_latest_under_a_million_does_not_set_the_scale(self):
        # MCD: the latest 716 goes onto 2020's 750.1 million (x1,000,000)
        out, notes = unit_repaired(self.series(760.0e6, 750.1e6, 716.0), 10**2.5, 1e6)
        assert [x.value for x in out.values()] == pytest.approx([760e6, 750.1e6, 716e6])
        assert notes == ["C30: 2018-12-31 diluted shares x1,000,000 (unit error)"]

    def test_zero_year_is_compared_across(self):
        out, _ = unit_repaired(self.series(390e6, 0.0, 391e3), 10**2.5, 1e6)
        assert [x.value for x in out.values()] == [390e6, 0.0, 391e6]

    def test_thousands_and_millions_together(self):
        # one run in millions, one in thousands, both raised to the full count
        out, _ = unit_repaired(self.series(500.0, 500e3, 500e6), 10**2.5, 1e6)
        assert [x.value for x in out.values()] == pytest.approx([500e6, 500e6, 500e6])

    def test_exactly_a_million_sets_the_scale(self):
        # "at or above": a latest count of exactly 1,000,000 sets the scale, so the
        # earlier 5e9 (1,000x too large) is divided; with ">" it would multiply 1e6 instead
        out, _ = unit_repaired(self.series(5e9, 1e6), 10**2.5, 1e6)
        assert [x.value for x in out.values()] == pytest.approx([5e6, 1e6])

    def test_no_year_reaches_a_million(self):
        # too small and too big can't be told apart: the counts stay as reported
        shares = self.series(500e3, 500.0)
        out, notes = unit_repaired(shares, 10**2.5, 1e6)
        assert (out, notes) == (shares, [])
