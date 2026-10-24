"""Combining the operating-company legs. SPEC.md, "Combining the legs".

    gap = max(DCF, multiples) / min(DCF, multiples) - 1

| Condition                                              | Fair value                    |
| Both legs positive, gap <= 25%, Graham eligible        | 0.60 DCF + 0.25 mult + 0.15 G |
| Both legs positive, gap <= 25%, Graham not eligible    | 0.60 DCF + 0.40 mult          |
| Gap > 25%, or either leg not positive                  | lower positive leg, disputed  |

An empty leg (None) counts as not positive: the DCF with normalized EBIT <= 0
(C3), or a multiples leg with no usable peer multiple or an empty EV/Sales band
(C10). With no positive leg there is no fair value. Graham never enters the
blend when the legs disagree.
"""

from dataclasses import dataclass, field
from typing import Literal

from fair_value.config import Parameters
from fair_value.valuation.common import at_most

Status = Literal["ok", "disputed", "no fair value"]


@dataclass(frozen=True)
class Combined:
    status: Status
    value: float | None
    gap: float | None  # only when both legs are positive
    weights: dict[str, float] = field(default_factory=dict)  # leg → weight in the blend
    reason: str | None = None


def combine_operating(
    dcf: float | None, multiples: float | None, graham: float | None, params: Parameters
) -> Combined:
    """`graham` is the Graham number when eligible, else None."""
    legs = {"DCF": dcf, "multiples": multiples}
    positive = {k: v for k, v in legs.items() if v is not None and v > 0}
    if len(positive) < len(legs):
        if not positive:
            return Combined("no fair value", None, None, reason="no positive leg")
        leg, value = min(positive.items(), key=lambda kv: kv[1])
        missing = next(k for k in legs if k not in positive)
        return Combined("disputed", value, None, {leg: 1.0}, f"{missing} leg not positive")
    assert dcf is not None and multiples is not None
    gap = max(dcf, multiples) / min(dcf, multiples) - 1
    if not at_most(gap, params.agreement_limit):
        leg, value = min(positive.items(), key=lambda kv: kv[1])
        return Combined("disputed", value, gap, {leg: 1.0}, f"legs {gap:.1%} apart")
    if graham is not None and graham > 0:
        weights = {
            "DCF": params.dcf_weight,
            "multiples": params.multiples_weight - params.graham_weight,
            "Graham": params.graham_weight,
        }
        value = weights["DCF"] * dcf + weights["multiples"] * multiples + weights["Graham"] * graham
    else:
        weights = {"DCF": params.dcf_weight, "multiples": params.multiples_weight}
        value = weights["DCF"] * dcf + weights["multiples"] * multiples
    return Combined("ok", value, gap, weights)


def combine_utility(ddm: float | None, pe: float | None, params: Parameters) -> Combined:
    """SPEC.md, "Utilities": both positive and within 25% → 0.50 DDM + 0.50 P/E value;
    otherwise the lower positive value, disputed; no positive value → no fair value."""
    legs = {"DDM": ddm, "P/E": pe}
    positive = {k: v for k, v in legs.items() if v is not None and v > 0}
    if not positive:
        return Combined("no fair value", None, None, reason="no positive value")
    if len(positive) < len(legs):
        leg, value = next(iter(positive.items()))
        missing = next(k for k in legs if k not in positive)
        return Combined("disputed", value, None, {leg: 1.0}, f"{missing} value not positive")
    assert ddm is not None and pe is not None
    gap = max(ddm, pe) / min(ddm, pe) - 1
    if not at_most(gap, params.agreement_limit):
        leg, value = min(positive.items(), key=lambda kv: kv[1])
        return Combined("disputed", value, gap, {leg: 1.0}, f"values {gap:.1%} apart")
    weights = {"DDM": params.utility_ddm_weight, "P/E": params.utility_pe_weight}
    return Combined("ok", weights["DDM"] * ddm + weights["P/E"] * pe, gap, weights)
