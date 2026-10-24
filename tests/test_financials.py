"""Justified price to book (SPEC.md, "Financials"). Worked by hand; JPM values are
the raw 10-K figures in tests/fixtures/edgar."""

from datetime import date

import pytest

from fair_value.config import Parameters
from fair_value.valuation.common import NoFairValue
from fair_value.valuation.financials import justified_price_to_book

P = Parameters()
ENDS = [date(y, 12, 31) for y in range(2019, 2026)]
LAST = ENDS[-1]
# ROE 10, 12, 8, 11, 9, 10, 13% on equity 100 → median 10%
NET_INCOME = dict(zip(ENDS, [10.0, 12.0, 8.0, 11.0, 9.0, 10.0, 13.0], strict=True))
EQUITY = dict.fromkeys(ENDS, 100.0)


def run(eps=5.0, dps=2.0, ke=0.09, net_income=NET_INCOME, shares=10.0):
    return justified_price_to_book(
        net_income, EQUITY, {LAST: eps}, {LAST: dps}, LAST, shares, ke, P
    )


def test_growth_capped_at_two_and_a_half_percent():
    r = run()
    # retention 1 - 2/5 = 0.6; 0.6 x 10% = 6% → g = 2.5%
    # P/B = (0.10 - 0.025) / (0.09 - 0.025) = 1.153846; BVPS 10 → 11.53846
    assert r.normalized_roe == pytest.approx(0.10)
    assert (r.retention, r.growth) == (pytest.approx(0.6), 0.025)
    assert r.price_to_book == pytest.approx(0.075 / 0.065)
    assert r.value == pytest.approx(11.53846, rel=1e-6)


def test_growth_from_retention():
    r = run(dps=4.5)  # retention 0.1 → g = 1%; P/B = 0.09 / 0.08 = 1.125 → 11.25
    assert r.growth == pytest.approx(0.01)
    assert r.value == pytest.approx(11.25)


def test_cost_of_equity_must_exceed_growth():
    with pytest.raises(NoFairValue, match="not above g"):
        run(ke=0.025)


def test_normalized_roe_must_be_positive():
    with pytest.raises(NoFairValue, match="normalized ROE"):
        run(net_income={d: -v for d, v in NET_INCOME.items()})


def test_retention_inputs():
    with pytest.raises(NoFairValue, match="not positive"):
        run(eps=-1.0)


def test_untagged_dividend_counts_as_zero():
    # C12: retention 100%, g = min(2.5%, 10%) = 2.5% → same as test 1: 11.53846
    r = justified_price_to_book(NET_INCOME, EQUITY, {LAST: 5.0}, {}, LAST, 10.0, 0.09, P)
    assert (r.retention, r.growth) == (1.0, 0.025)
    assert r.value == pytest.approx(11.53846, rel=1e-6)
    assert r.notes == ("C12: no dividend tagged for 2025-12-31; counted as 0",)


def test_untagged_dividend_with_low_roe():
    # C12: ROE 2% → g = min(2.5%, 1 x 2%) = 2% = ROE → P/B 0 → no fair value
    low = dict.fromkeys(ENDS, 2.0)
    with pytest.raises(NoFairValue, match="not positive"):
        justified_price_to_book(low, EQUITY, {LAST: 5.0}, {}, LAST, 10.0, 0.09, P)


def test_book_value_must_be_positive():
    negative = dict(EQUITY) | {LAST: -100.0}
    # ROE median stays 10% (latest -13%), so the book-value test is what fails
    with pytest.raises(NoFairValue, match="book value per share not positive"):
        justified_price_to_book(NET_INCOME, negative, {LAST: 5.0}, {LAST: 2.0}, LAST, 10.0, 0.09, P)


def test_jpm_fixture(facts):
    f = facts("JPM")
    v = {
        c: {d: x.value for d, x in f.concept(c).items()}
        for c in ("net_income", "eps_diluted", "dividends_per_share")
    }
    equity = {d: x.value for d, x in f.book_equity().items()}
    r = justified_price_to_book(
        v["net_income"], equity, v["eps_diluted"], v["dividends_per_share"], LAST, 2.8e9, 0.10, P
    )
    # FY2019-25 ROE on year-end equity; the median is FY2023's 49,552 / 327,878 = 15.11%
    assert r.normalized_roe == pytest.approx(49_552 / 327_878)
    # retention 1 - 5.80 / 20.02 = 0.7103 → 10.7% > 2.5% cap
    assert r.retention == pytest.approx(1 - 5.8 / 20.02)
    assert r.growth == 0.025


def test_negative_retention_lowers_growth():
    # DPS 6 > EPS 5: retention -0.2 → g = -0.2 x 10% = -2%
    # P/B = (0.10 + 0.02) / (0.09 + 0.02) = 1.0909 → 10.909
    r = run(dps=6.0)
    assert r.growth == pytest.approx(-0.02)
    assert r.value == pytest.approx(10 * 0.12 / 0.11)


def test_zero_book_equity_in_window():
    zero = dict(EQUITY) | {ENDS[3]: 0.0}
    with pytest.raises(NoFairValue, match="book equity is 0"):
        justified_price_to_book(NET_INCOME, zero, {LAST: 5.0}, {LAST: 2.0}, LAST, 10.0, 0.09, P)


def test_zero_book_equity_outside_the_window_is_ignored():
    older = {date(2010, 12, 31): 5.0} | NET_INCOME
    r = justified_price_to_book(
        older, {date(2010, 12, 31): 0.0} | EQUITY, {LAST: 5.0}, {LAST: 2.0}, LAST, 10.0, 0.09, P
    )
    assert r.value == pytest.approx(11.53846, rel=1e-6)


def test_zero_eps_is_no_fair_value():
    with pytest.raises(NoFairValue, match="C13"):
        run(eps=0.0)


def test_missing_latest_eps():
    with pytest.raises(NoFairValue, match="no diluted EPS"):
        justified_price_to_book(NET_INCOME, EQUITY, {}, {LAST: 2.0}, LAST, 10.0, 0.09, P)
