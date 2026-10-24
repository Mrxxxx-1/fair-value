"""Screen rule and high conviction. SPEC.md, "Undervalued", "Screen rule", "High
conviction".

    discount = (fair value - price) / fair value

Undervalued when all three hold: fair value is defined, discount >= 25% (price at
most 75% of fair value), and the quality gate passes. Passing names sort by
discount, largest first.

High conviction, for an undervalued name with status `ok`:
- operating: price at least 25% below both the DCF and the multiples value, and
  below the Graham number where one exists;
- utility: at least 25% below both the DDM and the P/E value;
- financial, REIT: one leg, so `ok`, the gate and the 25% discount are enough.
"""

from collections.abc import Sequence

from fair_value.config import Parameters
from fair_value.screen.combine import Status
from fair_value.valuation.common import at_most


def discount(fair_value: float, price: float) -> float:
    """(fair value - price) / fair value; fair value must be positive."""
    if fair_value <= 0:
        raise ValueError(f"discount needs a positive fair value, got {fair_value}")
    return (fair_value - price) / fair_value


def at_least_25_below(value: float | None, price: float, params: Parameters) -> bool:
    """Price at least `screen_discount` below a positive value."""
    return (
        value is not None and value > 0 and at_most(params.screen_discount, discount(value, price))
    )


def undervalued(
    status: Status, fair_value: float | None, price: float, gate_passed: bool, params: Parameters
) -> bool:
    if status == "no fair value" or fair_value is None:
        return False
    return at_least_25_below(fair_value, price, params) and gate_passed


def high_conviction_operating(
    is_undervalued: bool,
    status: Status,
    price: float,
    dcf: float | None,
    multiples: float | None,
    graham: float | None,
    params: Parameters,
) -> bool:
    return (
        is_undervalued
        and status == "ok"
        and at_least_25_below(dcf, price, params)
        and at_least_25_below(multiples, price, params)
        and (graham is None or price < graham)
    )


def high_conviction_utility(
    is_undervalued: bool,
    status: Status,
    price: float,
    ddm: float | None,
    pe: float | None,
    params: Parameters,
) -> bool:
    return (
        is_undervalued
        and status == "ok"
        and at_least_25_below(ddm, price, params)
        and at_least_25_below(pe, price, params)
    )


def high_conviction_single_leg(is_undervalued: bool, status: Status) -> bool:
    """Financials and REITs: status ok, gate passed and discount >= 25% (undervalued)."""
    return is_undervalued and status == "ok"


def rank[T](rows: Sequence[tuple[T, float]]) -> list[T]:
    """Passing names by discount, largest first; `rows` are (name, discount)."""
    return [name for name, _ in sorted(rows, key=lambda r: r[1], reverse=True)]
