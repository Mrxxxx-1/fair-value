"""Shared pieces of the valuation layer: the missing-input error and series helpers."""

from collections.abc import Mapping
from datetime import date
from itertools import pairwise
from math import isclose
from statistics import median

# Consecutive fiscal-year ends are 52/53 weeks apart (DATA.md, "Annual values only").
YEAR_GAP_DAYS = (350, 380)


class NoFairValue(ValueError):
    """A required input is missing or unusable. The message is the recorded reason
    (CLAUDE.md, "Missing data is explicit")."""


def last_n(
    series: Mapping[date, float], n: int, what: str, ending: date | None = None
) -> list[tuple[date, float]]:
    """The latest `n` fiscal-year values, oldest first; NoFairValue when fewer exist.

    With `ending`, the window must end on that date: a series that stops early is
    missing its latest year, not a reason to fall back to an older window. The years
    must be consecutive: a gap would stretch an n-year window over more years.
    """
    items = sorted(series.items())[-n:]
    if len(items) < n:
        raise NoFairValue(f"{what}: {n} fiscal years needed, {len(items)} available")
    if ending is not None and items[-1][0] != ending:
        raise NoFairValue(f"{what}: no value for the latest fiscal year {ending}")
    for (a, _), (b, _) in pairwise(items):
        if not YEAR_GAP_DAYS[0] <= (b - a).days <= YEAR_GAP_DAYS[1]:
            raise NoFairValue(f"{what}: fiscal years {a} and {b} are not consecutive")
    return items


def at_most(value: float, limit: float) -> bool:
    """`value <= limit`, treating float rounding at the boundary as equal: 0.6125 / 0.49
    - 1 is 0.25 in decimal but 0.2500000000000002 in binary."""
    return value <= limit or isclose(value, limit, rel_tol=1e-9, abs_tol=1e-12)


def below(value: float, limit: float) -> bool:
    """Strictly `value < limit`, with float rounding at the boundary counted as equal
    (so not below): 0.35 / 0.1 is 3.4999999999999996 in binary."""
    return value < limit and not isclose(value, limit, rel_tol=1e-9, abs_tol=1e-12)


def latest(series: Mapping[date, float], what: str) -> tuple[date, float]:
    if not series:
        raise NoFairValue(f"{what}: no value")
    return max(series.items())


def median_of(values: list[float]) -> float:
    return float(median(values))
