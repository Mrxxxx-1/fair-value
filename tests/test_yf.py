"""yfinance parsing. Expected values were read from the fixture CSVs by hand."""

from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from fair_value.data import yf

FIXTURES = Path(__file__).parent / "fixtures"


def raw(ticker: str) -> yf.YfRaw:
    return yf.load_raw(FIXTURES / "yfinance" / ticker)


def replace(r: yf.YfRaw, **changes) -> yf.YfRaw:
    return yf.YfRaw(**{**r.__dict__, **changes})


class TestLastClose:
    def test_skips_the_run_date_session(self):
        # prices_daily: 2026-10-21 close 343.99; 2026-10-22 (run date, maybe intraday) 348.22
        assert yf.last_close(raw("AAPL"), run_date=date(2026, 10, 22)) == pytest.approx(
            343.99, abs=0.01
        )

    def test_next_day_run_uses_that_close(self):
        assert yf.last_close(raw("AAPL"), run_date=date(2026, 10, 23)) == pytest.approx(
            348.22, abs=0.01
        )

    def test_no_session_before_run_date(self):
        with pytest.raises(ValueError, match="no daily close"):
            yf.last_close(raw("AAPL"), run_date=date(2026, 10, 1))


def test_monthly_adj_close_keyed_by_month_start():
    closes = yf.monthly_adj_close(raw("AAPL").prices_monthly)
    assert len(closes) == 72
    assert closes.index[0] == date(2020, 11, 1)


class TestTtmRevenue:
    def test_sums_latest_four_quarters(self):
        # 2026-06, 2026-03, 2025-12, 2025-09 quarters: 109,417 + 111,184 + 143,756 + 102,466 ($M)
        assert yf.ttm_revenue(raw("AAPL")) == 466_823_000_000

    def test_none_with_fewer_than_four_quarters(self):
        r = raw("AAPL")
        assert yf.ttm_revenue(replace(r, income_quarterly=r.income_quarterly.iloc[:, :3])) is None

    def test_none_when_a_quarter_in_between_is_missing(self):
        r = raw("AAPL")
        gap = r.income_quarterly.drop(columns=r.income_quarterly.columns[1])  # drop 2026-03
        assert yf.ttm_revenue(replace(r, income_quarterly=gap)) is None


class TestConsensus:
    def test_aapl_values_and_growth(self):
        c = yf.consensus(raw("AAPL"))
        assert c is not None
        assert (c.base_revenue, c.fy1_revenue, c.fy2_revenue) == (
            416_161_000_000,
            477_621_412_260,
            527_257_593_570,
        )
        assert c.fy1_growth == pytest.approx(477_621_412_260 / 416_161_000_000 - 1)
        assert c.fy2_growth == pytest.approx(527_257_593_570 / 477_621_412_260 - 1)

    def test_missing_rows_give_none(self):
        r = raw("AAPL")
        assert yf.consensus(replace(r, revenue_estimate=r.revenue_estimate.drop("+1y"))) is None


class TestFiscalYearAlignment:
    def test_month_end_label_maps_to_edgar_period_end(self):
        values = {date(2025, 12, 31): 1.0, date(2024, 12, 31): 2.0}
        ends = [date(2025, 12, 28), date(2024, 12, 29)]  # JNJ's 52/53-week year ends
        assert yf.align_to_fiscal_ends(values, ends) == {
            date(2025, 12, 28): 1.0,
            date(2024, 12, 29): 2.0,
        }

    def test_value_without_a_matching_fiscal_year_is_dropped(self):
        assert yf.align_to_fiscal_ends({date(2025, 6, 30): 1.0}, [date(2025, 12, 28)]) == {}


class TestS8NonRecurring:
    def test_operating_income_base_uses_special_income_charges(self):
        items = yf.non_recurring_items(raw("MSFT"), True, [date(2026, 6, 30)])
        assert items == {date(2026, 6, 30): -178_000_000}

    def test_pretax_base_uses_total_unusual_items(self):
        items = yf.non_recurring_items(raw("MSFT"), False, [date(2026, 6, 30)])
        assert items == {date(2026, 6, 30): 5_725_000_000}

    def test_jnj_gain_found_under_edgar_fiscal_end(self):
        # yfinance labels JNJ's year 2025-12-31; EDGAR's EBIT is keyed 2025-12-28.
        items = yf.non_recurring_items(raw("JNJ"), False, [date(2025, 12, 28)])
        assert items == {date(2025, 12, 28): 5_891_000_000}

    def test_missing_rows_mean_no_adjustment(self):
        assert yf.non_recurring_items(raw("AAPL"), True, [date(2025, 9, 27)]) == {}

    def test_blank_cell_means_no_adjustment(self):
        # CAT 2025 Special Income Charges is blank in yfinance.
        assert yf.non_recurring_items(raw("CAT"), True, [date(2025, 12, 31)]) == {}


def test_s6_interest_fallback_for_cat():
    interest = yf.interest_expense(raw("CAT"), [date(2025, 12, 31), date(2024, 12, 31)])
    assert interest == {date(2025, 12, 31): 502_000_000, date(2024, 12, 31): 512_000_000}


def test_dividend_rate():
    assert yf.dividend_rate(raw("KO")) == 2.12
    assert yf.dividend_rate(replace(raw("KO"), info={})) is None


class TestTnx:
    def test_last_close_before_the_run_date(self):
        # C25: tnx_daily.csv has 5.146 on 2026-10-21 and 4.953 (live) on the run date
        market = yf.load_market(FIXTURES / "yfinance" / "_market")
        assert yf.tnx_yield(market, date(2026, 10, 22)) == pytest.approx(0.05146, abs=1e-6)
        assert yf.tnx_yield(market, date(2026, 10, 23)) == pytest.approx(0.04953, abs=1e-6)

    def test_out_of_range_quote_fails_the_run(self):
        market = yf.MarketRaw(
            gspc_monthly=pd.DataFrame(),
            tnx_daily=pd.DataFrame({"Close": [42.5]}, index=["2026-10-21"]),
        )
        with pytest.raises(ValueError, match="quote scale"):
            yf.tnx_yield(market, date(2026, 10, 22))

    def test_no_close_before_the_run_date(self):
        market = yf.load_market(FIXTURES / "yfinance" / "_market")
        with pytest.raises(ValueError, match="no \\^TNX close"):
            yf.tnx_yield(market, date(2026, 10, 1))


def test_save_and_load_round_trip(tmp_path):
    original = raw("KO")
    yf.save_raw(original, tmp_path)
    again = yf.load_raw(tmp_path)
    assert yf.consensus(again) == yf.consensus(original)
    assert yf.ttm_revenue(again) == yf.ttm_revenue(original)
    assert yf.dividend_rate(again) == yf.dividend_rate(original)
    run = date(2026, 10, 22)
    assert yf.last_close(again, run) == yf.last_close(original, run)
