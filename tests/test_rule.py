"""Screen rule and high conviction (SPEC.md, "Screen rule", "High conviction").
Worked by hand."""

import pytest

from fair_value.config import Parameters
from fair_value.screen.rule import (
    discount,
    high_conviction_operating,
    high_conviction_single_leg,
    high_conviction_utility,
    rank,
    undervalued,
)

P = Parameters()


def test_discount():
    assert discount(100.0, 75.0) == 0.25
    with pytest.raises(ValueError):
        discount(0.0, 10.0)


def test_undervalued_boundary():
    assert undervalued("ok", 100.0, 75.0, True, P)  # exactly 75% of fair value
    assert not undervalued("ok", 100.0, 75.01, True, P)
    assert undervalued("ok", 1.1, 0.825, True, P)  # 25% in decimal, 0.2499... in binary
    assert undervalued("disputed", 100.0, 60.0, True, P)  # a disputed value is a value


def test_undervalued_needs_gate_and_fair_value():
    assert not undervalued("ok", 100.0, 60.0, False, P)
    assert not undervalued("no fair value", None, 60.0, True, P)


class TestHighConviction:
    def test_operating(self):
        # 70 <= 0.75 x 100 and <= 0.75 x 95 = 71.25, and 70 < Graham 80
        assert high_conviction_operating(True, "ok", 70.0, 100.0, 95.0, 80.0, P)
        assert high_conviction_operating(True, "ok", 70.0, 100.0, 95.0, None, P)
        assert not high_conviction_operating(True, "ok", 70.0, 100.0, 95.0, 65.0, P)
        assert not high_conviction_operating(True, "ok", 70.0, 100.0, 90.0, None, P)  # 67.5
        assert not high_conviction_operating(True, "disputed", 70.0, 100.0, 95.0, None, P)
        assert not high_conviction_operating(False, "ok", 70.0, 100.0, 95.0, None, P)

    def test_utility(self):
        assert high_conviction_utility(True, "ok", 70.0, 100.0, 94.0, P)  # 70.5 >= 70
        assert not high_conviction_utility(True, "ok", 70.0, 100.0, 92.0, P)  # 69 < 70
        assert not high_conviction_utility(True, "ok", 70.0, None, 100.0, P)

    def test_single_leg(self):
        assert high_conviction_single_leg(True, "ok")
        assert not high_conviction_single_leg(True, "disputed")


def test_rank_by_discount():
    assert rank([("A", 0.30), ("B", 0.45), ("C", 0.26)]) == ["B", "A", "C"]


def test_more_high_conviction_edges():
    assert not high_conviction_utility(True, "disputed", 70.0, 100.0, 100.0, P)
    assert not high_conviction_utility(False, "ok", 70.0, 100.0, 100.0, P)
    assert not high_conviction_single_leg(False, "ok")


def test_undervalued_with_non_positive_fair_value():
    assert not undervalued("disputed", 0.0, 10.0, True, P)
