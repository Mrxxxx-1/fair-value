"""Quality gate. SPEC.md, "Quality gate".

| Group     | Requirements                                                            |
| Operating | normalized EBIT > 0; net debt / normalized EBITDA < 3.5x; interest      |
|           | coverage > 3x; terminal value < 75% of EV; diluted shares grew no       |
|           | faster than 3% a year over three years, unless FCF per share grew at    |
|           | least that fast                                                         |
| Utility   | same, with net debt / normalized EBITDA < 4.5x and coverage > 2.5x      |
| REIT      | normalized FFO > 0; net debt / EBITDA < 6.5x                            |
| Financial | normalized earnings > 0; book value per share > 0                       |

Net debt is interest-bearing debt minus cash; interest coverage is EBIT / interest
expense (gross, S12). A name passes when every applicable check passes; a failed
check is named.

Owner rulings (DATA.md):
- C17: FCF per share is yfinance Free Cash Flow / diluted shares. With either
  endpoint missing or not positive, dilution above 3% a year fails.
- C18: interest coverage uses the latest fiscal year's EBIT, not normalized EBIT.
- C19: REIT leverage EBITDA is the latest fiscal year's EBIT + D&A.
- C20: financial normalized earnings = normalized ROE x latest book equity.
- C21: leverage fails when EBITDA isn't positive and there is net debt; coverage
  passes with no interest expense; "that fast" means 3% a year; the terminal-value
  test doesn't apply to utilities. An operating company without a terminal-value
  share fails it.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date

from fair_value.config import Parameters
from fair_value.valuation.common import NoFairValue, at_most, below, last_n


@dataclass(frozen=True)
class Check:
    name: str
    passed: bool | None  # None: not applicable to this company
    detail: str


@dataclass(frozen=True)
class Gate:
    checks: tuple[Check, ...]

    @property
    def passed(self) -> bool:
        return all(c.passed is not False for c in self.checks)

    @property
    def failed(self) -> tuple[str, ...]:
        return tuple(c.name for c in self.checks if c.passed is False)


def _leverage(net_debt: float, ebitda: float, limit: float) -> Check:
    name = f"net debt / EBITDA < {limit}x"
    if net_debt <= 0:
        return Check(name, True, f"net cash {net_debt:,.0f}")
    if ebitda <= 0:
        return Check(name, False, f"EBITDA {ebitda:,.0f} not positive with net debt")
    ratio = net_debt / ebitda
    return Check(name, below(ratio, limit), f"{ratio:.2f}x")


def _coverage(ebit: float, interest: float, minimum: float) -> Check:
    name = f"interest coverage > {minimum}x"
    if interest <= 0:
        return Check(name, True, "no interest expense")
    ratio = ebit / interest
    return Check(name, below(minimum, ratio), f"{ratio:.2f}x")


@dataclass(frozen=True)
class ShareGrowth:
    share_cagr: float | None  # None when the share history can't give 3 years (C23)
    fcf_per_share_cagr: float | None
    reason: str | None = None


def share_growth(
    diluted_shares: Mapping[date, float],
    fcf_per_share: Mapping[date, float] | None,
    latest_end: date,
    params: Parameters,
) -> ShareGrowth:
    """Annual growth of diluted shares over the three years to the latest fiscal year,
    and of free cash flow per share when it can be computed (both endpoints positive).
    C23: a share history that can't give the 3 years (short, a gap, no latest year, a
    non-positive start) leaves no growth rate; the dilution check then fails and the
    fair value stands."""
    n = params.share_growth_years
    try:
        years = last_n(diluted_shares, n + 1, "diluted shares", latest_end)
    except NoFairValue as missing:
        return ShareGrowth(None, None, f"C23: {missing}")
    first, last = years[0][1], years[-1][1]
    if first <= 0:
        return ShareGrowth(None, None, "C23: diluted shares not positive at the start")
    share_cagr = (last / first) ** (1 / n) - 1
    fcf_cagr: float | None = None
    if fcf_per_share is not None:
        start, end = fcf_per_share.get(years[0][0]), fcf_per_share.get(latest_end)
        if start is not None and end is not None and start > 0 and end > 0:
            fcf_cagr = (end / start) ** (1 / n) - 1
    return ShareGrowth(share_cagr, fcf_cagr)


def fcf_per_share(
    free_cash_flow: Mapping[date, float], diluted_shares: Mapping[date, float]
) -> dict[date, float]:
    """C17: yfinance Free Cash Flow (by EDGAR fiscal-year end) / diluted shares."""
    return {
        d: free_cash_flow[d] / diluted_shares[d]
        for d in free_cash_flow.keys() & diluted_shares.keys()
        if diluted_shares[d] > 0
    }


def _dilution(growth: ShareGrowth, params: Parameters) -> Check:
    limit = params.share_growth_max
    name = f"diluted shares grew <= {limit:.0%} a year over {params.share_growth_years} years"
    if growth.share_cagr is None:
        return Check(name, False, growth.reason or "no share growth rate")
    if at_most(growth.share_cagr, limit):
        return Check(name, True, f"{growth.share_cagr:.2%} a year")
    fcf = growth.fcf_per_share_cagr
    if fcf is not None and at_most(limit, fcf):  # FCF per share grew at least 3% a year
        return Check(name, True, f"{growth.share_cagr:.2%}, but FCF per share {fcf:.2%}")
    detail = f"{growth.share_cagr:.2%} a year" + (
        f"; FCF per share {fcf:.2%}" if fcf is not None else "; FCF per share not available"
    )
    return Check(name, False, detail)


def operating_gate(
    normalized_ebit: float,
    normalized_ebitda: float,
    fiscal_ebit: float,
    net_debt: float,
    interest_expense: float,
    terminal_share: float | None,
    growth: ShareGrowth,
    params: Parameters,
    utility: bool = False,
) -> Gate:
    """Operating companies; `utility=True` uses the utility leverage and coverage limits.
    `fiscal_ebit` is the latest fiscal year's EBIT (S5 where needed), for coverage (C18)."""
    leverage = params.leverage_max_utility if utility else params.leverage_max_operating
    coverage = params.coverage_min_utility if utility else params.coverage_min_operating
    tv_name = f"terminal value < {params.terminal_value_max_share:.0%} of EV"
    if utility:  # a DDM has no explicit years: the check doesn't apply
        tv = Check(tv_name, None, "utility: no DCF")
    elif terminal_share is None:  # empty DCF, or EV not positive
        tv = Check(tv_name, False, "no terminal-value share")
    else:
        passed = below(terminal_share, params.terminal_value_max_share)
        tv = Check(tv_name, passed, f"{terminal_share:.1%}")
    return Gate(
        (
            Check("normalized EBIT positive", normalized_ebit > 0, f"{normalized_ebit:,.0f}"),
            _leverage(net_debt, normalized_ebitda, leverage),
            _coverage(fiscal_ebit, interest_expense, coverage),
            tv,
            _dilution(growth, params),
        )
    )


def reit_gate(
    normalized_ffo: float, net_debt: float, fiscal_ebit: float, d_and_a: float, params: Parameters
) -> Gate:
    """EBITDA is the latest fiscal year's EBIT + D&A (C19)."""
    return Gate(
        (
            Check("normalized FFO positive", normalized_ffo > 0, f"{normalized_ffo:,.2f}"),
            _leverage(net_debt, fiscal_ebit + d_and_a, params.leverage_max_reit),
        )
    )


def financial_gate(normalized_roe: float, book_equity: float, book_value_per_share: float) -> Gate:
    """Normalized earnings = normalized ROE x latest book equity (C20)."""
    earnings = normalized_roe * book_equity
    return Gate(
        (
            Check("normalized earnings positive", earnings > 0, f"{earnings:,.0f}"),
            Check(
                "book value per share positive",
                book_value_per_share > 0,
                f"{book_value_per_share:,.2f}",
            ),
        )
    )
