"""Discount rate: beta, cost of equity, A-rated yield (S2), cost of debt, tax rate, WACC.

SPEC.md, "Operating companies" → "Discount rate". Pure: series come in as
{date: value}; monthly closes are keyed by the month's first day.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from itertools import pairwise

from fair_value.config import Parameters
from fair_value.valuation.common import NoFairValue, last_n, latest, median_of

# ---- beta ----


def _month_back(month: date, n: int) -> date:
    index = month.year * 12 + month.month - 1 - n
    return date(index // 12, index % 12 + 1, 1)


def _returns(closes: list[float]) -> list[float]:
    return [b / a - 1 for a, b in pairwise(closes)]


@dataclass(frozen=True)
class Beta:
    first_month: date  # first close used; returns start the month after
    last_month: date
    raw: float
    adjusted: float  # 0.67 x raw + 0.33


def beta(
    stock: Mapping[date, float],
    index: Mapping[date, float],
    last_month: date,
    params: Parameters,
) -> Beta:
    """Raw beta from `beta_months` monthly returns ending at `last_month`, and adjusted beta.

    `stock` and `index` are adjusted monthly closes (S&P 500 = ^GSPC), keyed by the
    month's first day. Every month from `last_month - beta_months` to `last_month`
    must be present in both, so a short listing history gives NoFairValue.
    """
    months = [_month_back(last_month, n) for n in range(params.beta_months, -1, -1)]
    missing = [m for m in months if m not in stock or m not in index]
    if missing:
        raise NoFairValue(
            f"beta: {params.beta_months} monthly returns needed; "
            f"{len(missing)} of {len(months)} month-end closes missing"
        )
    s = _returns([stock[m] for m in months])
    x = _returns([index[m] for m in months])
    mean_s, mean_x = sum(s) / len(s), sum(x) / len(x)
    cov = sum((a - mean_s) * (b - mean_x) for a, b in zip(s, x, strict=True))
    var = sum((b - mean_x) ** 2 for b in x)
    raw = cov / var
    adjusted = params.beta_raw_weight * raw + (1 - params.beta_raw_weight) * params.beta_prior
    return Beta(months[0], months[-1], raw, adjusted)


def cost_of_equity(risk_free: float, adjusted_beta: float, params: Parameters) -> float:
    """SPEC.md: 10-year Treasury yield + adjusted beta x 5%."""
    return risk_free + adjusted_beta * params.equity_risk_premium


# ---- A-rated yield (S2) ----


@dataclass(frozen=True)
class ARatedYield:
    treasury: float  # ^TNX / 100
    spread: float
    value: float
    overridden: bool
    substitution: str = "S2"


def a_rated_yield(treasury: float, params: Parameters) -> ARatedYield:
    """S2: A yield = 10-year Treasury + 1.00%, unless `params.a_rated_yield` overrides it."""
    if params.a_rated_yield is not None:
        return ARatedYield(treasury, params.a_rated_spread, params.a_rated_yield, True)
    return ARatedYield(treasury, params.a_rated_spread, treasury + params.a_rated_spread, False)


# ---- tax rate ----


@dataclass(frozen=True)
class TaxRate:
    rates: dict[date, float]  # effective rate per fiscal year: income tax / pretax income
    median: float
    value: float  # median clamped to [floor, cap]


def tax_rate(
    pretax_income: Mapping[date, float], income_tax: Mapping[date, float], params: Parameters
) -> TaxRate:
    """SPEC.md: five-year median effective tax rate, floored at 15% and capped at 28%.
    The window ends at the latest year either series reports."""
    common = pretax_income.keys() & income_tax.keys()
    if any(pretax_income[d] == 0 for d in common):
        raise NoFairValue("effective tax rate: pretax income is 0 in a fiscal year")
    both = {d: income_tax[d] / pretax_income[d] for d in common}
    newest = max(pretax_income.keys() | income_tax.keys(), default=None)
    years = last_n(both, params.tax_rate_years, "effective tax rate", newest)
    rates = dict(years)
    mid = median_of(list(rates.values()))
    return TaxRate(rates, mid, min(max(mid, params.tax_rate_floor), params.tax_rate_cap))


# ---- capital structure ----


def market_equity(
    monthly_close: Mapping[date, float], shares: Mapping[date, float]
) -> dict[date, float]:
    """Market equity at each fiscal-year end: the close of the month that contains the
    year end x that year's diluted shares (DATA.md: yfinance year-end price x EDGAR
    shares). Closes must be split-adjusted only (yfinance `Close`, not `Adj Close`),
    which matches EDGAR share counts restated for later splits. Years with no close
    are left out."""
    out: dict[date, float] = {}
    for end, count in shares.items():
        month = end.replace(day=1)
        if month in monthly_close:
            out[end] = monthly_close[month] * count
    return out


@dataclass(frozen=True)
class DebtWeight:
    ratios: dict[date, float]  # book debt / (book debt + market equity), per fiscal year
    average: float
    net_cash: bool  # latest cash above latest interest-bearing debt
    value: float  # 0 when net cash, else the average


def debt_weight(
    debt: Mapping[date, float],
    equity: Mapping[date, float],
    latest_cash: float,
    params: Parameters,
) -> DebtWeight:
    """SPEC.md: five-year average of book debt / (book debt + market equity); a net-cash
    company gets a debt weight of zero. Net cash is judged on the latest balance sheet.
    The window ends at the latest year either series reports, so debt that stops
    early (an untracked tag change) is missing, not stale."""
    both = {d: debt[d] / (debt[d] + equity[d]) for d in debt.keys() & equity.keys()}
    newest = max(debt.keys() | equity.keys(), default=None)
    ratios = dict(last_n(both, params.capital_structure_years, "capital structure", newest))
    average = sum(ratios.values()) / len(ratios)
    _, latest_debt = latest(debt, "interest-bearing debt")
    net_cash = latest_cash > latest_debt
    return DebtWeight(ratios, average, net_cash, 0.0 if net_cash else average)


# ---- cost of debt and WACC ----


@dataclass(frozen=True)
class CostOfDebt:
    interest: float
    average_debt: float  # mean of opening and closing interest-bearing debt
    implied: float | None  # interest / average debt; None when average debt is 0
    a_rated_yield: float
    value: float  # at least the A-rated yield


def cost_of_debt(
    interest: float, opening_debt: float, closing_debt: float, a_yield: float
) -> CostOfDebt:
    """SPEC.md: interest expense / average interest-bearing debt, at least the A yield."""
    average = (opening_debt + closing_debt) / 2
    implied = interest / average if average > 0 else None
    value = a_yield if implied is None else max(implied, a_yield)
    return CostOfDebt(interest, average, implied, a_yield, value)


@dataclass(frozen=True)
class Wacc:
    cost_of_equity: float
    cost_of_debt: float  # pre-tax
    tax_rate: float
    debt_weight: float  # D/V; E/V = 1 - D/V
    computed: float  # before the floor
    floor: float
    value: float

    @property
    def floored(self) -> bool:
        return self.value > self.computed


def wacc(
    cost_of_equity: float,
    cost_of_debt: float,
    tax_rate: float,
    debt_weight: float,
    params: Parameters,
) -> Wacc:
    """SPEC.md: Ke x E/V + Kd x (1 - t) x D/V, at least terminal growth + 4%."""
    computed = cost_of_equity * (1 - debt_weight) + cost_of_debt * (1 - tax_rate) * debt_weight
    floor = params.wacc_floor
    return Wacc(
        cost_of_equity,
        cost_of_debt,
        tax_rate,
        debt_weight,
        computed,
        floor,
        max(computed, floor),
    )
