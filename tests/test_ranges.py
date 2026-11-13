"""Buy and sell ranges (SPEC.md, "Price ranges"). Worked by hand; the lower buy end
is checked against the high-conviction rule it is read from."""

import pytest

from fair_value.config import Parameters
from fair_value.screen.combine import combine_operating, combine_utility
from fair_value.screen.ranges import price_ranges
from fair_value.screen.rule import high_conviction_operating, high_conviction_utility

P = Parameters()


def operating(dcf: float | None, multiples: float | None, graham: float | None = None):
    c = combine_operating(dcf, multiples, graham, P)
    legs = {"DCF value": dcf, "multiples value": multiples}
    return c, price_ranges(c.status, c.value, legs, graham, P)


def test_legs_agree_without_graham():
    # fair value 0.60 x 104 + 0.40 x 94 = 100
    c, r = operating(104.0, 94.0)
    assert r is not None and (c.status, c.value) == ("ok", pytest.approx(100.0))
    # buy: 0.75 x 94 = 70.50 up to 0.75 x 100 = 75
    assert (r.buy.low, r.buy.high) == (pytest.approx(70.5), pytest.approx(75.0))
    assert (r.buy.low_basis, r.buy.high_basis) == (
        "75% of the multiples value",
        "75% of fair value",
    )
    # sell: fair value up to the higher leg
    assert (r.sell.low, r.sell.high) == (pytest.approx(100.0), 104.0)
    assert (r.sell.low_basis, r.sell.high_basis) == ("fair value", "the DCF value")
    assert not r.buy.single and not r.sell.single
    # the lower buy end is the highest high-conviction price
    assert high_conviction_operating(True, "ok", 70.5, 104.0, 94.0, None, P)
    assert not high_conviction_operating(True, "ok", 70.51, 104.0, 94.0, None, P)


def test_graham_sets_the_lower_buy_end():
    # fair value 0.60 x 104 + 0.25 x 94 + 0.15 x 60 = 62.4 + 23.5 + 9 = 94.9
    c, r = operating(104.0, 94.0, 60.0)
    assert r is not None and c.value == pytest.approx(94.9)
    # min(0.75 x 94.9 = 71.175, 0.75 x 104 = 78, 0.75 x 94 = 70.5, Graham 60) = 60
    assert (r.buy.low, r.buy.high) == (60.0, pytest.approx(71.175))
    assert r.buy.low_basis == "the Graham number" and r.buy_low_is_graham
    assert (r.sell.low, r.sell.high) == (pytest.approx(94.9), 104.0)
    # high conviction needs the price below the Graham number, not at it
    assert not high_conviction_operating(True, "ok", 60.0, 104.0, 94.0, 60.0, P)
    assert high_conviction_operating(True, "ok", 59.99, 104.0, 94.0, 60.0, P)


def test_graham_names_the_lower_buy_end_on_a_tie():
    # Graham 70.5 = 0.75 x 94; fair value 62.4 + 23.5 + 0.15 x 70.5 = 96.475
    c, r = operating(104.0, 94.0, 70.5)
    assert r is not None and c.value == pytest.approx(96.475)
    assert (r.buy.low, r.buy.high) == (pytest.approx(70.5), pytest.approx(72.35625))
    assert r.buy.low_basis == "the Graham number" and r.buy_low_is_graham
    # at 70.5 the price is not below the Graham number
    assert not high_conviction_operating(True, "ok", 70.5, 104.0, 94.0, 70.5, P)
    assert high_conviction_operating(True, "ok", 70.49, 104.0, 94.0, 70.5, P)


def test_graham_lifts_the_blend_above_both_legs():
    # fair value 0.60 x 100 + 0.25 x 100 + 0.15 x 200 = 115
    c, r = operating(100.0, 100.0, 200.0)
    assert r is not None and c.value == pytest.approx(115.0)
    # buy: min(86.25, 75, 75, 200) = 75 up to 0.75 x 115 = 86.25
    assert (r.buy.low, r.buy.high) == (pytest.approx(75.0), pytest.approx(86.25))
    assert r.buy.low_basis == "75% of the DCF value" and not r.buy_low_is_graham
    # sell: Graham is not a leg, and the upper end is never below fair value
    assert (r.sell.low, r.sell.high) == (pytest.approx(115.0), pytest.approx(115.0))
    assert r.sell.single and r.sell.high_basis == "fair value"


def test_lower_buy_end_is_capped_at_the_screen_threshold():
    # fair value 0.60 x 100 + 0.25 x 100 + 0.15 x 90 = 98.5; 0.75 x 98.5 = 73.875
    # is below 0.75 x 100 = 75 and below Graham 90: high conviction needs undervalued
    c, r = operating(100.0, 100.0, 90.0)
    assert r is not None and c.value == pytest.approx(98.5)
    assert r.buy.low == r.buy.high == pytest.approx(73.875)
    assert r.buy.single and r.buy.low_basis == "75% of fair value"
    assert (r.sell.low, r.sell.high) == (pytest.approx(98.5), 100.0)


def test_disputed_has_one_buy_price_and_sells_up_to_the_higher_leg():
    # gap 150 / 100 - 1 = 50% > 25%: fair value is the lower leg, 100; Graham stays out
    c, r = operating(150.0, 100.0, 50.0)
    assert r is not None and (c.status, c.value) == ("disputed", 100.0)
    assert r.buy.low == r.buy.high == pytest.approx(75.0)
    assert r.buy.single and r.buy.low_basis == "75% of fair value"
    assert (r.sell.low, r.sell.high, r.sell.high_basis) == (100.0, 150.0, "the DCF value")


@pytest.mark.parametrize("multiples", [None, -5.0, 0.0])
def test_disputed_with_one_positive_leg(multiples):
    # the DCF alone is the fair value (C3, C10); the other leg is left out
    c, r = operating(80.0, multiples)
    assert r is not None and (c.status, c.value) == ("disputed", 80.0)
    assert r.buy.single and r.buy.high == pytest.approx(60.0)
    assert r.sell.single and (r.sell.low, r.sell.high) == (80.0, 80.0)


def test_utility():
    # gap 100 / 92 - 1 = 8.7%: fair value 0.50 x 100 + 0.50 x 92 = 96
    c = combine_utility(100.0, 92.0, P)
    r = price_ranges(c.status, c.value, {"DDM value": 100.0, "P/E value": 92.0}, None, P)
    assert r is not None and c.value == pytest.approx(96.0)
    # buy: 0.75 x 92 = 69 up to 0.75 x 96 = 72; sell: 96 up to 100
    assert (r.buy.low, r.buy.high) == (pytest.approx(69.0), pytest.approx(72.0))
    assert r.buy.low_basis == "75% of the P/E value"
    assert (r.sell.low, r.sell.high, r.sell.high_basis) == (
        pytest.approx(96.0),
        100.0,
        "the DDM value",
    )
    assert high_conviction_utility(True, "ok", 69.0, 100.0, 92.0, P)
    assert not high_conviction_utility(True, "ok", 69.01, 100.0, 92.0, P)


def test_disputed_utility():
    # gap 130 / 100 - 1 = 30% > 25%: fair value is the lower value, 100
    c = combine_utility(130.0, 100.0, P)
    r = price_ranges(c.status, c.value, {"DDM value": 130.0, "P/E value": 100.0}, None, P)
    assert r is not None and (c.status, c.value) == ("disputed", 100.0)
    assert r.buy.single and r.buy.high == pytest.approx(75.0)
    assert (r.sell.low, r.sell.high, r.sell.high_basis) == (100.0, 130.0, "the DDM value")
    # an empty dividend leg (C14, C22): the P/E value alone, 50; 0.75 x 50 = 37.50
    c = combine_utility(None, 50.0, P)
    r = price_ranges(c.status, c.value, {"DDM value": None, "P/E value": 50.0}, None, P)
    assert r is not None and (c.status, c.value) == ("disputed", 50.0)
    assert r.buy.single and r.buy.high == pytest.approx(37.5)
    assert r.sell.single and (r.sell.low, r.sell.high) == (50.0, 50.0)


def test_single_leg_has_one_buy_and_one_sell_price():
    # a REIT or a financial: the one leg is the fair value, 40; 0.75 x 40 = 30
    r = price_ranges("ok", 40.0, {"P/FFO value": 40.0}, None, P)
    assert r is not None
    assert r.buy.single and (r.buy.low, r.buy.high) == (pytest.approx(30.0), pytest.approx(30.0))
    assert r.buy.low_basis == "75% of fair value"
    assert r.sell.single and (r.sell.low, r.sell.high) == (40.0, 40.0)


def test_no_fair_value_has_no_ranges():
    assert price_ranges("no fair value", None, {"DCF value": None}, None, P) is None
    assert price_ranges("disputed", None, {"DCF value": 10.0}, None, P) is None
    assert price_ranges("disputed", 0.0, {"DCF value": 0.0}, None, P) is None
