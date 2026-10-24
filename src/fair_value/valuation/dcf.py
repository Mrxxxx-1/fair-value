"""Three-stage FCFF model. SPEC.md, "Free cash flow to the firm", with DATA.md S1 and
the owner's clarifications C1-C5.

    NOPAT        = EBIT x (1 - tax rate)
    reinvestment = next year's revenue growth x invested capital
                   (the spec's "revenue growth x (invested capital / revenue)", in dollars)
    FCFF         = NOPAT - reinvestment

Horizon, all straight-line fades ending in year 10:
- Revenue growth: years 1-2 consensus (S1; 5-year CAGR fallback, 0%-15%), then from
  the year 2 growth to 2.5%, year 3 being the first step. Consensus growth is the
  provider's own rate (FY1 over its year-ago revenue), applied to the latest EDGAR
  fiscal-year revenue (C4).
- EBIT margin: the normalized margin in years 1-2, then fading over years 3-10 to the
  sustainable margin: the 7-year median, capped at the latest reported margin after
  S8 + 2 pp (C1, C2).
- ROIC: current ROIC (normalized NOPAT / invested capital) in years 1-2, then fading
  over years 3-10 to WACC + 1% (C1). Invested capital each year is NOPAT / ROIC, so
  from year 10 on reinvestment is NOPAT x 2.5% / mature ROIC.
- Terminal value at the end of year 10 = FCFF in year 11 / (WACC - 2.5%).

Normalized EBIT <= 0 gives an empty DCF leg, not `no fair value` (C3). Invested
capital <= 0 with positive NOPAT snaps ROIC to WACC + 1% from year 1 (C3).
Cash flows are discounted at the end of each year.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date

from fair_value.config import Parameters
from fair_value.data.yf import Consensus
from fair_value.valuation.bridge import BridgeInputs, EquityBridge, equity_bridge
from fair_value.valuation.common import NoFairValue, last_n

# ---- inputs ----


@dataclass(frozen=True)
class Growth:
    year1: float
    year2: float
    source: str  # "consensus" or "5-year revenue CAGR"
    cagr: float | None = None  # unclamped CAGR, when the fallback ran
    substitutions: tuple[str, ...] = ("S1",)


def consensus_growth(
    consensus: Consensus | None, revenue: Mapping[date, float], params: Parameters
) -> Growth:
    """S1: FY1 and FY2 consensus growth; when either is missing, the 5-year historical
    revenue CAGR (EDGAR fiscal years), floored at 0% and capped at 15%, for both.

    Consensus rates come from the provider's own baseline (`Consensus.fy1_growth` is
    FY1 / yearAgoRevenue); a consensus dollar figure is never divided by an EDGAR
    figure (C4)."""
    if consensus is not None:
        return Growth(consensus.fy1_growth, consensus.fy2_growth, "consensus")
    years = last_n(revenue, params.revenue_cagr_years + 1, "revenue CAGR")
    first, last = years[0][1], years[-1][1]
    if first <= 0 or last <= 0:
        raise NoFairValue("revenue CAGR: revenue not positive")
    cagr = (last / first) ** (1 / params.revenue_cagr_years) - 1
    bounded = min(max(cagr, params.revenue_cagr_floor), params.revenue_cagr_cap)
    return Growth(bounded, bounded, "5-year revenue CAGR", cagr)


@dataclass(frozen=True)
class SustainableMargin:
    median: float
    current: float  # latest reported margin after S8 (C2)
    value: float
    note: str | None = None  # set when C8 floors it at 0


def sustainable_margin(
    median_margin: float, current_margin: float, params: Parameters
) -> SustainableMargin:
    """SPEC.md: the 7-year median margin, capped at the current margin plus 2 pp.
    The current margin is `NormalizedMargin.latest_margin` (C2). When the median isn't
    positive the sustainable margin is 0, so the margin fades to 0 over years 3-10 and
    the terminal value is 0 (C8)."""
    if median_margin <= 0:
        note = f"C8: 7-year median {median_margin:.4f} not positive; sustainable margin 0"
        return SustainableMargin(median_margin, current_margin, 0.0, note)
    cap = current_margin + params.sustainable_margin_cap_spread
    return SustainableMargin(median_margin, current_margin, min(median_margin, cap))


@dataclass(frozen=True)
class DcfInputs:
    base_revenue: float  # latest EDGAR fiscal-year revenue (C4)
    growth: Growth
    starting_margin: float  # normalized EBIT margin
    sustainable_margin: float  # SustainableMargin.value
    tax_rate: float
    wacc: float  # the floored WACC
    invested_capital: float  # at the latest fiscal-year end
    sustainable_note: str | None = None  # SustainableMargin.note, carried to the result


# ---- projection ----


@dataclass(frozen=True)
class Year:
    year: int
    growth: float
    revenue: float
    margin: float
    ebit: float
    nopat: float
    roic: float
    invested_capital: float  # NOPAT / ROIC
    reinvestment: float
    fcff: float
    discount_factor: float  # 1 / (1 + WACC)^year; 0 for year 11, which isn't discounted


@dataclass(frozen=True)
class Projection:
    wacc: float
    terminal_growth: float
    starting_roic: float | None  # None when invested capital <= 0 (ROIC snapped, C3)
    mature_roic: float
    years: tuple[Year, ...]  # years 1-10
    year11: Year
    pv_explicit: float
    terminal_value: float  # at the end of year 10
    pv_terminal: float
    enterprise_value: float

    @property
    def terminal_share(self) -> float | None:
        """PV of terminal value / EV, for the quality gate (under 75%); None when EV
        isn't positive, where the share has no meaning (the gate then fails)."""
        if self.enterprise_value <= 0:
            return None
        return self.pv_terminal / self.enterprise_value


def _fade(start: float, end: float, t: int, hold: int, n: int) -> float:
    """`start` through year `hold`, then a straight line reaching `end` in year `n`."""
    if t <= hold:
        return start
    return start + (end - start) * (t - hold) / (n - hold)


def project(
    inputs: DcfInputs, wacc: float, terminal_growth: float, params: Parameters
) -> Projection:
    """Enterprise value for one (WACC, terminal growth) pair. Needs positive normalized
    NOPAT; `dcf` turns a non-positive one into an empty leg."""
    if wacc <= terminal_growth:
        raise NoFairValue(f"DCF: WACC {wacc:.4f} not above terminal growth {terminal_growth:.4f}")
    n, cy, hold = params.fade_complete_year, params.consensus_years, params.fade_hold_years
    nopat0 = inputs.starting_margin * inputs.base_revenue * (1 - inputs.tax_rate)
    if nopat0 <= 0:
        raise NoFairValue("DCF: normalized EBIT not positive")
    mature = wacc + params.mature_roic_spread
    # C3: with invested capital <= 0, ROIC is the mature rate from year 1, so the
    # reinvestment rate is growth / (WACC + 1%).
    roic0 = nopat0 / inputs.invested_capital if inputs.invested_capital > 0 else None

    growth = [inputs.growth.year1, inputs.growth.year2]
    growth += [_fade(growth[-1], terminal_growth, t, cy, n) for t in range(cy + 1, n + 1)]
    growth.append(terminal_growth)  # year 11, and next year's growth for year 10

    rows: list[Year] = []
    revenue = inputs.base_revenue
    for t in range(1, n + 2):
        revenue *= 1 + growth[t - 1]
        if t <= n:
            margin = _fade(inputs.starting_margin, inputs.sustainable_margin, t, hold, n)
            roic = mature if roic0 is None else _fade(roic0, mature, t, hold, n)
            factor = (1 + wacc) ** -t
            next_growth = growth[t]
        else:
            margin, roic, factor, next_growth = (
                inputs.sustainable_margin,
                mature,
                0.0,
                terminal_growth,
            )
        ebit = margin * revenue
        nopat = ebit * (1 - inputs.tax_rate)
        capital = nopat / roic
        reinvestment = next_growth * capital
        rows.append(
            Year(
                t,
                growth[t - 1],
                revenue,
                margin,
                ebit,
                nopat,
                roic,
                capital,
                reinvestment,
                nopat - reinvestment,
                factor,
            )
        )

    explicit, year11 = rows[:n], rows[n]
    pv_explicit = sum(r.fcff * r.discount_factor for r in explicit)
    terminal = year11.fcff / (wacc - terminal_growth)
    pv_terminal = terminal * explicit[-1].discount_factor
    return Projection(
        wacc,
        terminal_growth,
        roic0,
        mature,
        tuple(explicit),
        year11,
        pv_explicit,
        terminal,
        pv_terminal,
        pv_explicit + pv_terminal,
    )


# ---- result ----


@dataclass(frozen=True)
class DcfResult:
    inputs: DcfInputs
    base: Projection | None  # None when the leg is empty
    bridge: EquityBridge | None
    # (WACC, terminal growth) → value per share; None where the cell is undefined.
    # Stored beside the result; never enters fair value.
    sensitivity: dict[tuple[float, float], float | None]
    substitutions: tuple[str, ...]
    notes: tuple[str, ...]

    @property
    def per_share(self) -> float | None:
        """Value per share; None for an empty leg, which combining treats as not
        positive (the other leg, status `disputed`; C3)."""
        return None if self.bridge is None else self.bridge.per_share


def dcf(inputs: DcfInputs, claims: BridgeInputs, params: Parameters) -> DcfResult:
    """Base-case DCF value per share, plus the sensitivity grid: WACC one point lower
    and higher, terminal growth at 2% and 3% (SPEC.md).

    Grid cells re-run the whole model with that WACC (mature ROIC moves with it) and
    that terminal growth (growth fade target, terminal reinvestment and terminal value
    move with it). Cells aren't floored at the base-case WACC floor; a cell needs
    WACC > terminal growth + 0.5%, else it's None (C5).
    """
    if inputs.wacc < params.wacc_floor:
        raise ValueError(
            f"DcfInputs.wacc {inputs.wacc:.4f} is below the WACC floor; pass Wacc.value"
        )
    subs = list(inputs.growth.substitutions)
    if inputs.starting_margin <= 0:
        note = "C3: normalized EBIT not positive; DCF leg empty"
        return DcfResult(inputs, None, None, {}, tuple(subs), (note,))
    notes: list[str] = [inputs.sustainable_note] if inputs.sustainable_note else []
    if inputs.invested_capital <= 0:
        notes.append("C3: invested capital not positive; ROIC set to WACC + 1% from year 1")
    base = project(inputs, inputs.wacc, params.terminal_growth, params)
    bridge = equity_bridge(base.enterprise_value, claims)
    step = params.sensitivity_wacc_step
    grid: dict[tuple[float, float], float | None] = {}
    for w in (inputs.wacc - step, inputs.wacc, inputs.wacc + step):
        for g in sorted({params.terminal_growth, *params.sensitivity_terminal_growths}):
            if w <= g + params.sensitivity_min_spread:
                grid[(w, g)] = None
                continue
            ev = project(inputs, w, g, params).enterprise_value
            grid[(w, g)] = equity_bridge(ev, claims).per_share
    subs += [s for s in bridge.substitutions if s not in subs]
    return DcfResult(inputs, base, bridge, grid, tuple(subs), tuple(notes))
