"""Discount-rate rules (SPEC.md, "Discount rate"; DATA.md S2). Expected values are
worked out by hand in the comments, or with an independent numpy fit for beta."""

from datetime import date
from pathlib import Path
from typing import ClassVar

import numpy as np
import pandas as pd
import pytest

from fair_value.config import Parameters
from fair_value.data import yf
from fair_value.valuation.common import NoFairValue
from fair_value.valuation.market import (
    a_rated_yield,
    beta,
    cost_of_debt,
    cost_of_equity,
    debt_weight,
    market_equity,
    opening_and_closing_debt,
    tax_rate,
    wacc,
)

P = Parameters()
YF = Path(__file__).parent / "fixtures" / "yfinance"


def months(last: date, n: int) -> list[date]:
    """n consecutive month starts ending at `last`."""
    out = []
    y, m = last.year, last.month
    for _ in range(n):
        out.append(date(y, m, 1))
        y, m = (y, m - 1) if m > 1 else (y - 1, 12)
    return out[::-1]


def closes_from_returns(returns: list[float], keys: list[date]) -> dict[date, float]:
    price, out = 100.0, {keys[0]: 100.0}
    for key, r in zip(keys[1:], returns, strict=True):
        price *= 1 + r
        out[key] = price
    return out


def by_month(closes: pd.Series) -> dict[date, float]:
    return {d: float(v) for d, v in closes.items() if isinstance(d, date)}


class TestBeta:
    LAST = date(2026, 9, 1)

    def test_stock_moving_twice_the_index_has_beta_two(self):
        keys = months(self.LAST, 61)
        index_r = [0.02 if i % 3 else -0.03 for i in range(60)]
        stock_r = [0.001 + 2 * r for r in index_r]  # alpha doesn't change beta
        b = beta(
            closes_from_returns(stock_r, keys), closes_from_returns(index_r, keys), self.LAST, P
        )
        assert b.raw == pytest.approx(2.0)
        assert b.adjusted == pytest.approx(0.67 * 2 + 0.33)  # 1.67
        assert b.first_month == date(2021, 9, 1)

    def test_only_the_last_60_returns_count(self):
        keys = months(self.LAST, 70)
        index_r = [0.02 if i % 2 else -0.01 for i in range(69)]
        # The 9 oldest returns move against the index; they are outside the window.
        stock_r = [-5 * r for r in index_r[:9]] + [0.5 * r for r in index_r[9:]]
        b = beta(
            closes_from_returns(stock_r, keys), closes_from_returns(index_r, keys), self.LAST, P
        )
        assert b.raw == pytest.approx(0.5)

    def test_short_history_has_no_beta(self):
        keys = months(self.LAST, 41)  # KVUE-like: 41 monthly closes
        closes = closes_from_returns([0.01] * 40, keys)
        with pytest.raises(NoFairValue, match="60 monthly returns"):
            beta(closes, closes, self.LAST, P)

    def test_fixture_matches_independent_regression(self):
        stock = yf.monthly_adj_close(yf.load_raw(YF / "KO").prices_monthly)
        index = yf.monthly_adj_close(yf.load_market(YF / "_market").gspc_monthly)
        last = date(2026, 9, 1)  # last complete month before the 2026-10-22 capture
        b = beta(by_month(stock), by_month(index), last, P)
        s = stock.loc[date(2021, 9, 1) : last].to_numpy()
        x = index.loc[date(2021, 9, 1) : last].to_numpy()
        slope = np.polyfit(x[1:] / x[:-1] - 1, s[1:] / s[:-1] - 1, 1)[0]
        assert len(s) == 61
        assert b.raw == pytest.approx(slope)


def test_cost_of_equity():
    # 4.953% + 1.67 x 5% = 0.04953 + 0.0835 = 0.13303
    assert cost_of_equity(0.04953, 1.67, P) == pytest.approx(0.13303)


class TestARatedYield:
    def test_treasury_plus_one_point(self):
        a = a_rated_yield(0.04953, P)
        assert a.value == pytest.approx(0.05953)
        assert (a.overridden, a.substitution) == (False, "S2")

    def test_override_replaces_the_computed_yield(self):
        a = a_rated_yield(0.04953, Parameters(a_rated_yield=0.055))
        assert a.value == 0.055
        assert a.overridden


class TestTaxRate:
    @staticmethod
    def years(*values: float) -> dict[date, float]:
        return {date(2019 + i, 12, 31): v for i, v in enumerate(values)}

    def test_median_of_latest_five_years(self):
        pretax = self.years(100, 100, 100, 100, 100, 100)
        # 2019 is outside the window; 2020-2024 rates: 30%, 20%, 25%, 22%, 18% → median 22%
        tax = self.years(90, 30, 20, 25, 22, 18)
        t = tax_rate(pretax, tax, P)
        assert t.median == pytest.approx(0.22)
        assert t.value == pytest.approx(0.22)
        assert date(2019, 12, 31) not in t.rates

    def test_floor_and_cap(self):
        pretax = self.years(100, 100, 100, 100, 100)
        assert tax_rate(pretax, self.years(5, 8, 10, 12, 40), P).value == 0.15  # median 10%
        assert tax_rate(pretax, self.years(30, 31, 35, 12, 40), P).value == 0.28  # median 31%

    def test_fewer_than_five_years(self):
        with pytest.raises(NoFairValue, match="5 fiscal years needed, 4"):
            tax_rate(self.years(1, 1, 1, 1), self.years(1, 1, 1, 1), P)


class TestCapitalStructure:
    def test_market_equity_uses_the_month_containing_the_year_end(self):
        closes = {date(2026, 1, 1): 190.0, date(2025, 12, 1): 186.0}
        # NVDA-style fiscal year ending 2026-01-25: January close x shares
        assert market_equity(closes, {date(2026, 1, 25): 24.5}) == {date(2026, 1, 25): 4655.0}
        assert market_equity(closes, {date(2020, 1, 26): 24.5}) == {}

    def test_five_year_average(self):
        ends = [date(y, 12, 31) for y in range(2020, 2026)]
        debt = dict(zip(ends, [50, 10, 20, 30, 40, 50], strict=True))
        equity = dict(zip(ends, [50, 90, 80, 70, 60, 50], strict=True))
        w = debt_weight(debt, equity, ends, cash=5.0, params=P)
        # 2021-2025: 0.1, 0.2, 0.3, 0.4, 0.5 → 0.3 (2020's 0.5 is outside the window)
        assert w.average == pytest.approx(0.3)
        assert w.value == pytest.approx(0.3)
        assert not w.net_cash

    def test_net_cash_company_gets_zero_debt_weight(self):
        ends = [date(y, 12, 31) for y in range(2021, 2026)]
        debt = dict.fromkeys(ends, 10.0)
        equity = dict.fromkeys(ends, 90.0)
        w = debt_weight(debt, equity, ends, cash=10.5, params=P)
        assert w.average == pytest.approx(0.1)
        assert (w.net_cash, w.value) == (True, 0.0)


TWO_ENDS = [date(2024, 12, 31), date(2025, 12, 31)]


def two_years(opening: float, closing: float) -> dict[date, float]:
    return dict(zip(TWO_ENDS, [opening, closing], strict=True))


class TestCostOfDebt:
    def test_interest_over_average_debt(self):
        # 6 / ((90 + 110) / 2) = 6%, above the 5.953% A yield
        k = cost_of_debt(6.0, two_years(90.0, 110.0), TWO_ENDS, 0.05953)
        assert (k.average_debt, k.implied, k.value) == (100.0, 0.06, 0.06)

    def test_floored_at_a_rated_yield(self):
        k = cost_of_debt(3.0, two_years(100.0, 100.0), TWO_ENDS, 0.05953)  # 3% < A yield
        assert k.value == 0.05953

    def test_no_debt_uses_the_a_yield(self):
        k = cost_of_debt(0.0, two_years(0.0, 0.0), TWO_ENDS, 0.05953)
        assert (k.implied, k.value) == (None, 0.05953)


class TestWacc:
    def test_blend(self):
        # 0.10 x 0.7 + 0.06 x (1 - 0.25) x 0.3 = 0.07 + 0.0135 = 0.0835
        w = wacc(0.10, 0.06, 0.25, 0.3, P)
        assert w.computed == pytest.approx(0.0835)
        assert w.value == pytest.approx(0.0835)
        assert not w.floored

    def test_floor_at_terminal_growth_plus_four_points(self):
        # 0.06 x 0.5 + 0.05 x 0.8 x 0.5 = 0.03 + 0.02 = 0.05 → floored to 0.065
        w = wacc(0.06, 0.05, 0.20, 0.5, P)
        assert w.computed == pytest.approx(0.05)
        assert w.value == pytest.approx(0.065)
        assert w.floored


class TestWindowEdges:
    """Reviewer findings: windows must end at the latest year; boundaries."""

    ENDS: ClassVar[list[date]] = [date(y, 12, 31) for y in range(2019, 2026)]

    def test_tax_rate_with_a_loss_year(self):
        pretax = dict(zip(self.ENDS[2:], [100, -100, 100, 100, 100], strict=True))
        tax = dict(zip(self.ENDS[2:], [20, 10, 22, 25, 30], strict=True))
        # rates 20%, -10%, 22%, 25%, 30% → median 22%
        assert tax_rate(pretax, tax, P).median == pytest.approx(0.22)

    def test_tax_rate_zero_pretax(self):
        pretax = dict.fromkeys(self.ENDS[2:], 100.0) | {self.ENDS[4]: 0.0}
        tax = dict.fromkeys(self.ENDS[2:], 20.0)
        with pytest.raises(NoFairValue, match="pretax income is 0"):
            tax_rate(pretax, tax, P)

    def test_tax_rate_latest_year_missing(self):
        pretax = dict.fromkeys(self.ENDS, 100.0)
        tax = dict.fromkeys(self.ENDS[:-1], 20.0)  # 2025 tax missing
        with pytest.raises(NoFairValue, match="latest fiscal year 2025-12-31"):
            tax_rate(pretax, tax, P)

    def test_stale_debt_is_missing_not_reused(self):
        # KO-like: debt stops in 2023, market equity runs to 2025
        debt = dict.fromkeys(self.ENDS[:5], 10.0)
        equity = dict.fromkeys(self.ENDS, 90.0)
        with pytest.raises(NoFairValue, match="at 2025-12-31"):
            debt_weight(debt, equity, self.ENDS, cash=0.0, params=P)

    def test_four_of_five_years_count(self):
        # C7: 2023 has no market equity; 2021, 2022, 2024, 2025 → 0.1, 0.2, 0.4, 0.5 → 0.3.
        # 2020 (outside the window) is never used to fill the gap.
        debt = dict(zip(self.ENDS[1:], [99.0, 10.0, 20.0, 30.0, 40.0, 50.0], strict=True))
        equity = dict(zip(self.ENDS[1:], [1.0, 90.0, 80.0, 70.0, 60.0, 50.0], strict=True))
        del equity[date(2023, 12, 31)]
        w = debt_weight(debt, equity, self.ENDS, cash=0.0, params=P)
        assert w.average == pytest.approx(0.3)
        assert w.dropped == (date(2023, 12, 31),)
        assert w.notes == ("C7: 2023-12-31 dropped from the debt-weight average",)

    def test_three_of_five_is_no_fair_value(self):
        debt = dict.fromkeys(self.ENDS, 10.0)
        equity = dict.fromkeys(self.ENDS[2:], 90.0)
        for y in (2022, 2023, 2024):  # only 2021 and 2025 of the 2021-2025 window count
            del equity[date(y, 12, 31)]
        with pytest.raises(NoFairValue, match="2 of 5 fiscal years"):
            debt_weight(debt, equity, self.ENDS, cash=0.0, params=P)

    def test_latest_year_cannot_be_the_dropped_one(self):
        debt = dict.fromkeys(self.ENDS, 10.0)
        equity = dict.fromkeys(self.ENDS[:-1], 90.0)
        with pytest.raises(NoFairValue, match="at 2025-12-31"):
            debt_weight(debt, equity, self.ENDS, cash=0.0, params=P)

    def test_debt_weight_needs_five_fiscal_years(self):
        four = dict.fromkeys(self.ENDS[3:], 10.0)
        with pytest.raises(NoFairValue, match="5 fiscal years needed, 4"):
            debt_weight(four, four, self.ENDS[3:], cash=0.0, params=P)

    def test_opening_and_closing_debt(self):
        # t-1 may lack market equity; cost of debt only needs its debt
        debt = {date(2024, 12, 31): 40.0, date(2025, 12, 31): 60.0}
        assert opening_and_closing_debt(debt, self.ENDS) == (40.0, 60.0)
        with pytest.raises(NoFairValue, match="no interest-bearing debt at 2024-12-31"):
            opening_and_closing_debt({date(2025, 12, 31): 60.0}, self.ENDS)
        with pytest.raises(NoFairValue, match="no interest-bearing debt at 2025-12-31"):
            cost_of_debt(3.0, {date(2024, 12, 31): 40.0}, self.ENDS, 0.06)

    def test_cash_equal_to_debt_is_not_net_cash(self):
        both = dict.fromkeys(self.ENDS[2:], 10.0)
        equity = dict.fromkeys(self.ENDS[2:], 90.0)
        w = debt_weight(both, equity, self.ENDS[2:], cash=10.0, params=P)
        assert (w.net_cash, w.value) == (False, pytest.approx(0.1))
