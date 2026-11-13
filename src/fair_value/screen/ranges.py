"""Buy and sell ranges for an undervalued name. SPEC.md, "Price ranges".

    buy range:  upper end = 75% x fair value (the screen threshold)
                lower end = the highest price that passes every high-conviction
                            price test
    sell range: lower end = fair value
                upper end = the higher leg

The legs are the two primary values (DCF and multiples; DDM and P/E value); a
financial or a REIT has one, its fair value. An empty or non-positive leg is left out.

Buy, lower end: with status `ok`, the lowest of the upper end, 75% of each leg, and
the Graham number where one exists (high conviction needs the price below the
Graham number, so at a Graham lower end, or a tie with one, the name is not yet
high conviction). A disputed name can't be high conviction, so its lower end is its
upper end.

Sell, upper end: the higher leg, for a disputed name too. The Graham number is not
a leg here, and the upper end is never below the fair value.

Each end records what set it, so the report can show the work. The caller gives
ranges only to undervalued rows.
"""

from collections.abc import Mapping
from dataclasses import dataclass

from fair_value.config import Parameters
from fair_value.screen.combine import Status
from fair_value.valuation.common import at_most


@dataclass(frozen=True)
class PriceRange:
    low: float
    high: float
    low_basis: str  # what set each end, e.g. "75% of the multiples value"
    high_basis: str

    @property
    def single(self) -> bool:
        """Both ends equal: shown as one price."""
        return at_most(self.high, self.low)  # low <= high always


@dataclass(frozen=True)
class PriceRanges:
    buy: PriceRange
    sell: PriceRange
    # The Graham number sets the lower buy end: high conviction below it, not at it
    buy_low_is_graham: bool = False


def price_ranges(
    status: Status,
    fair_value: float | None,
    legs: Mapping[str, float | None],
    graham: float | None,
    params: Parameters,
) -> PriceRanges | None:
    """`legs` maps each primary leg's name to its value; `graham` is the Graham number
    when eligible, else None. No fair value, no ranges."""
    if status == "no fair value" or fair_value is None or fair_value <= 0:
        return None
    positive = {name: v for name, v in legs.items() if v is not None and v > 0}
    share = 1 - params.screen_discount  # price at most 75% of a value

    threshold = f"{share:.0%} of fair value"
    buy_ends = {threshold: share * fair_value}  # first, so it names a tie
    if status == "ok":
        buy_ends |= {f"{share:.0%} of the {name}": share * v for name, v in positive.items()}
    low_basis, low = min(buy_ends.items(), key=lambda kv: kv[1])
    # The Graham test is strict (price below the number), so the Graham number names
    # the lower end on a tie too: the name is high conviction only under that price.
    below_graham = False
    if status == "ok" and graham is not None and at_most(graham, low):
        low_basis, low, below_graham = "the Graham number", min(low, graham), True
    buy = PriceRange(low, buy_ends[threshold], low_basis, threshold)

    sell_ends = {"fair value": fair_value} | {f"the {name}": v for name, v in positive.items()}
    high_basis, high = max(sell_ends.items(), key=lambda kv: kv[1])
    sell = PriceRange(fair_value, high, "fair value", high_basis)
    return PriceRanges(buy, sell, below_graham)
