"""Graham number and its eligibility tests. SPEC.md, "Graham number".

    Graham number = sqrt(22.5 x normalized EPS x book value per share)

Eligible only when all hold: normalized EPS positive; book value per share positive;
reported diluted EPS positive in at least 8 of the last 10 fiscal years; goodwill
and acquired intangibles under half of book equity. A test that can't be evaluated
from the data (short history, untagged goodwill or intangibles) makes the company
ineligible, with the reason recorded; the Graham column is then blank. Untagged
indefinite-lived intangibles count as 0 when finite-lived ones are tagged (C9).
"""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from math import sqrt

from fair_value.config import Parameters
from fair_value.valuation.common import NoFairValue, last_n


@dataclass(frozen=True)
class Intangibles:
    value: float
    formula: str
    note: str | None = None  # set when C9 counts untagged indefinite-lived as 0


def intangibles_at(
    total: Mapping[date, float],
    finite: Mapping[date, float],
    indefinite: Mapping[date, float],
    end: date,
) -> Intangibles | None:
    """Intangible assets excluding goodwill at `end`: the total tag, else finite-lived +
    indefinite-lived. C9: when finite-lived is tagged and indefinite-lived isn't, the
    indefinite-lived part counts as 0, noted (MSFT). Indefinite-lived alone (KO) or
    nothing tagged (AAPL, XOM) gives None: the test can't be evaluated."""
    if end in total:
        return Intangibles(total[end], "IntangibleAssetsNetExcludingGoodwill")
    if end in finite and end in indefinite:
        return Intangibles(finite[end] + indefinite[end], "finite-lived + indefinite-lived")
    if end in finite:
        note = "C9: indefinite-lived intangibles not tagged; counted as 0"
        return Intangibles(finite[end], "finite-lived", note)
    return None


@dataclass(frozen=True)
class Graham:
    eligible: bool
    value: float | None  # None when not eligible (blank column)
    normalized_eps: float
    book_value_per_share: float
    positive_eps_years: int | None  # of the last 10; None when 10 years aren't available
    intangibles_share: float | None  # (goodwill + intangibles) / book equity
    reasons: tuple[str, ...]  # why it's not eligible
    notes: tuple[str, ...] = ()


def graham(
    normalized_eps: float,
    book_equity: float,
    diluted_shares: float,
    eps_history: Mapping[date, float],
    latest_end: date,
    goodwill: float | None,
    intangibles: Intangibles | None,
    params: Parameters,
) -> Graham:
    """Graham number when eligible. `eps_history` is reported diluted EPS by fiscal-year
    end; the window is the 10 consecutive fiscal years ending at `latest_end`. Book
    equity excludes minority interests; per-share uses diluted shares."""
    if diluted_shares <= 0:
        raise NoFairValue("diluted shares: not positive")
    bvps = book_equity / diluted_shares
    reasons: list[str] = []
    if normalized_eps <= 0:
        reasons.append("normalized EPS not positive")
    if bvps <= 0:
        reasons.append("book value per share not positive")

    positive: int | None = None
    try:
        window = last_n(eps_history, params.graham_eps_years, "reported EPS", latest_end)
    except NoFairValue as missing:
        reasons.append(str(missing))
    else:
        positive = sum(1 for _, eps in window if eps > 0)
        if positive < params.graham_eps_positive_min:
            reasons.append(
                f"reported EPS positive in {positive} of the last {params.graham_eps_years} years"
            )

    share: float | None = None
    if goodwill is None or intangibles is None:
        missing_parts = [
            name for name, v in (("goodwill", goodwill), ("intangibles", intangibles)) if v is None
        ]
        reasons.append(f"{' and '.join(missing_parts)} not reported at {latest_end}")
    elif book_equity > 0:
        share = (goodwill + intangibles.value) / book_equity
        if share >= params.graham_intangibles_max_share:
            reasons.append(f"goodwill and intangibles are {share:.1%} of book equity")

    eligible = not reasons
    value = sqrt(params.graham_multiplier * normalized_eps * bvps) if eligible else None
    notes = (intangibles.note,) if intangibles is not None and intangibles.note else ()
    return Graham(eligible, value, normalized_eps, bvps, positive, share, tuple(reasons), notes)
