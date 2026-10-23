"""Leg combination (SPEC.md, "Combining the legs"; DATA.md C3). Worked by hand."""

import pytest

from fair_value.config import Parameters
from fair_value.screen.combine import combine_operating

P = Parameters()


def test_blend_with_graham():
    # gap 110 / 100 - 1 = 10%; 0.60 x 100 + 0.25 x 110 + 0.15 x 80 = 60 + 27.5 + 12 = 99.5
    c = combine_operating(100.0, 110.0, 80.0, P)
    assert (c.status, c.value, c.gap) == ("ok", pytest.approx(99.5), pytest.approx(0.10))
    assert c.weights == {"DCF": 0.60, "multiples": pytest.approx(0.25), "Graham": 0.15}


def test_blend_without_graham():
    # 0.60 x 100 + 0.40 x 110 = 104
    c = combine_operating(100.0, 110.0, None, P)
    assert (c.status, c.value) == ("ok", pytest.approx(104.0))


def test_gap_of_exactly_25_percent_still_agrees():
    c = combine_operating(100.0, 125.0, None, P)  # 0.60 x 100 + 0.40 x 125 = 110
    assert (c.status, c.value) == ("ok", pytest.approx(110.0))


def test_exactly_25_percent_despite_float_rounding():
    # 0.6125 / 0.49 - 1 = 0.25 in decimal, 0.2500000000000002 in binary
    assert combine_operating(0.49, 0.6125, None, P).status == "ok"


def test_gap_over_25_percent_takes_the_lower_leg():
    c = combine_operating(130.0, 100.0, 90.0, P)  # gap 30%; Graham stays out
    assert (c.status, c.value, c.weights) == ("disputed", 100.0, {"multiples": 1.0})


def test_non_positive_leg_takes_the_other():
    c = combine_operating(-20.0, 100.0, 90.0, P)
    assert (c.status, c.value, c.gap) == ("disputed", 100.0, None)


def test_empty_dcf_leg_counts_as_not_positive():
    # C3: normalized EBIT <= 0 → empty DCF; a positive multiples leg is the fair value
    c = combine_operating(None, 80.0, None, P)
    assert (c.status, c.value) == ("disputed", 80.0)
    assert c.reason == "DCF leg not positive"


def test_empty_multiples_leg_gives_a_disputed_dcf_value():
    # C10: no peer multiple or empty EV/Sales band → the DCF alone, when positive
    c = combine_operating(120.0, None, 90.0, P)
    assert (c.status, c.value, c.weights) == ("disputed", 120.0, {"DCF": 1.0})
    assert c.reason == "multiples leg not positive"


def test_both_legs_empty():
    assert combine_operating(None, None, None, P).status == "no fair value"


def test_no_positive_leg():
    c = combine_operating(None, -5.0, None, P)
    assert (c.status, c.value) == ("no fair value", None)
