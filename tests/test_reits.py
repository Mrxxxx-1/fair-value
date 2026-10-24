"""REITs: synthetic FFO (S3), normalization and peer P/FFO (SPEC.md, "REITs"). Worked
by hand; PLD values are the raw 10-K figures."""

from datetime import date

import pytest

from fair_value.config import Parameters
from fair_value.valuation.common import NoFairValue
from fair_value.valuation.reits import (
    Ffo,
    ReitPeer,
    normalized_ffo_per_share,
    price_to_ffo_value,
    reit_peer,
    synthetic_ffo,
)

P = Parameters()
ENDS = [date(y, 12, 31) for y in range(2021, 2026)]
LAST = ENDS[-1]
SHARES = dict.fromkeys(ENDS, 1.0)


def ffo(values, adjusted=True):
    return {d: Ffo(d, v, adjusted) for d, v in zip(ENDS, values, strict=True)}


def test_synthetic_ffo():
    out = synthetic_ffo({LAST: 100.0}, {LAST: 50.0}, {LAST: 10.0})
    assert (out[LAST].value, out[LAST].gains_adjusted) == (140.0, True)  # 100 + 50 - 10
    skipped = synthetic_ffo({LAST: 100.0}, {LAST: 50.0}, {})
    assert (skipped[LAST].value, skipped[LAST].gains_adjusted) == (150.0, False)


def test_latest_within_twenty_percent():
    n = normalized_ffo_per_share(ffo([2.0, 2.1, 2.2, 2.3, 2.4]), SHARES, LAST, P)
    # average 2.2; 2.4 / 2.2 - 1 = 9.1% → latest
    assert (n.rule, n.value, n.average) == ("latest", 2.4, pytest.approx(2.2))


def test_outlier_uses_the_average():
    n = normalized_ffo_per_share(ffo([2.0, 2.1, 2.2, 2.3, 3.0]), SHARES, LAST, P)
    # average 2.32; 3.0 / 2.32 - 1 = 29.3% → average
    assert (n.rule, n.value) == ("5-year average", pytest.approx(2.32))


def test_twenty_percent_band():
    # average (1 x 4 + 1.25) / 5 = 1.05; 1.25 / 1.05 - 1 = 19.0% → latest
    assert (
        normalized_ffo_per_share(ffo([1.0, 1.0, 1.0, 1.0, 1.25]), SHARES, LAST, P).rule == "latest"
    )
    # average 1.0625; 1.3125 / 1.0625 - 1 = 23.5% → average
    outside = normalized_ffo_per_share(ffo([1.0, 1.0, 1.0, 1.0, 1.3125]), SHARES, LAST, P)
    assert outside.rule == "5-year average"


def test_exactly_twenty_percent_is_within():
    # average (0.95 x 4 + 1.2) / 5 = 1.0; 1.2 / 1.0 - 1 = 20% → latest
    n = normalized_ffo_per_share(ffo([0.95, 0.95, 0.95, 0.95, 1.2]), SHARES, LAST, P)
    assert (n.rule, n.value) == ("latest", 1.2)


def test_zero_shares():
    with pytest.raises(NoFairValue, match="diluted shares"):
        normalized_ffo_per_share(ffo([1.0] * 5), SHARES | {LAST: 0.0}, LAST, P)


def test_gains_skip_is_noted():
    n = normalized_ffo_per_share(ffo([2.0] * 5, adjusted=False), SHARES, LAST, P)
    assert len(n.notes) == 5 and n.notes[0].startswith("S3")


def test_short_history():
    with pytest.raises(NoFairValue, match="5 fiscal years needed, 3"):
        normalized_ffo_per_share(
            {d: f for d, f in ffo([2.0] * 5).items() if d.year >= 2023}, SHARES, LAST, P
        )


def test_price_to_ffo():
    peers = [
        ReitPeer("PLD", 1, 99.0),  # the company itself
        ReitPeer("SPG", 2, 20.0),
        ReitPeer("O", 3, 22.0),
        ReitPeer("PSA", 4, 24.0),
        ReitPeer("VTR", 5, None),
    ]
    v = price_to_ffo_value(1, 2.4, peers)
    assert (v.median_p_ffo, v.value) == (22.0, pytest.approx(52.8))
    with pytest.raises(NoFairValue, match="no peer"):
        price_to_ffo_value(1, 2.4, [ReitPeer("VTR", 5, None)])


def test_pld_fixture(facts):
    f = facts("PLD")
    values = {
        c: {d: x.value for d, x in f.concept(c).items()}
        for c in ("net_income", "gain_on_sale_real_estate")
    }
    d_and_a = {d: x.value for d, x in f.d_and_a().items()}
    shares = {d: x.value for d, x in f.diluted_shares().items()}
    out = synthetic_ffo(values["net_income"], d_and_a, values["gain_on_sale_real_estate"])
    # FY2025: 3,328,231k + 2,626,028k, no gains tag → not adjusted
    assert out[LAST].value == pytest.approx(3_328_231e3 + 2_626_028e3)
    assert not out[LAST].gains_adjusted
    n = normalized_ffo_per_share(out, shares, LAST, P)
    assert n.latest == pytest.approx((3_328_231e3 + 2_626_028e3) / 956_832e3)


def test_latest_far_below_average_uses_the_average():
    n = normalized_ffo_per_share(ffo([3.0, 3.0, 3.0, 3.0, 1.0]), SHARES, LAST, P)
    # average 2.6; 1.0 / 2.6 - 1 = -61.5% → average
    assert (n.rule, n.value) == ("5-year average", pytest.approx(2.6))


def test_non_positive_normalized_ffo_is_no_fair_value():
    n = normalized_ffo_per_share(ffo([-1.0, -1.0, -1.0, -1.0, 0.5]), SHARES, LAST, P)
    assert n.value == pytest.approx(-0.7)  # average, since it isn't positive
    with pytest.raises(NoFairValue, match="not positive"):
        price_to_ffo_value(1, n.value, [ReitPeer("SPG", 2, 20.0)])


def test_peer_share_classes_count_once():
    peers = [ReitPeer("A", 2, 20.0), ReitPeer("A2", 2, 99.0), ReitPeer("B", 3, 24.0)]
    v = price_to_ffo_value(1, 1.0, peers)
    assert (v.peers_used, v.median_p_ffo, v.substitution) == (("A", "B"), 22.0, "S3")


def test_reit_peer_trailing_p_ffo():
    # C16: current price over normalized FFO per share; non-positive FFO is left out
    assert reit_peer("SPG", 2, 150.0, 12.5).p_ffo == pytest.approx(12.0)
    assert reit_peer("X", 3, 20.0, -0.4).p_ffo is None


def test_zero_shares_outside_the_window_is_ignored():
    older = {date(2015, 12, 31): Ffo(date(2015, 12, 31), 1.0, True)} | ffo([2.0] * 5)
    n = normalized_ffo_per_share(older, SHARES | {date(2015, 12, 31): 0.0}, LAST, P)
    assert n.value == 2.0
