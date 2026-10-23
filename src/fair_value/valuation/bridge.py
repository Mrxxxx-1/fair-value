"""Interest-bearing debt, excess cash, invested capital, and the EV → equity bridge.

SPEC.md: "Invested capital is book equity plus interest-bearing debt minus excess
cash. Excess cash is cash above 2% of revenue." "Equity value is enterprise value
minus net debt, leases, unfunded pensions, and minority interests." "Net debt is
interest-bearing debt minus cash." Debt follows S10 and cash S11. S4 (missing
pensions and leases = 0) and S9 (minority interest source) are recorded on the result.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date

from fair_value.config import Parameters
from fair_value.data.edgar import CompanyFacts, Fact
from fair_value.valuation.common import NoFairValue

# ---- interest-bearing debt (S10) ----


DEBT_CONCEPTS = (
    "debt_total",
    "long_term_debt",
    "long_term_debt_noncurrent",
    "long_term_debt_current",
    "debt_current",
    "short_term_borrowings",
    "commercial_paper",
    "other_short_term_borrowings",
)


@dataclass(frozen=True)
class DebtParts:
    """EDGAR debt series by concept (`DEBT_CONCEPTS`; tags in data/edgar_tags.py)."""

    series: dict[str, dict[date, float]]

    @classmethod
    def from_facts(cls, facts: CompanyFacts) -> "DebtParts":
        return cls({c: {d: f.value for d, f in facts.concept(c).items()} for c in DEBT_CONCEPTS})

    def at(self, concept: str, end: date) -> float | None:
        return self.series.get(concept, {}).get(end)


@dataclass(frozen=True)
class Debt:
    end: date
    value: float
    formula: str  # the formula or source used
    substitution: str = "S10"
    assumed_zero: tuple[str, ...] = ()  # short-term parts counted as 0 (S10 step 4)
    lease_strip: float | None = None  # capital leases removed from yfinance Total Debt


def _short_term(parts: DebtParts, end: date) -> tuple[float | None, str]:
    """Short-term borrowings: the ShortTermBorrowings tag, else the sum of its tagged
    parts (commercial paper, other short-term borrowings). None when nothing is tagged."""
    stb = parts.at("short_term_borrowings", end)
    if stb is not None:
        return stb, "ShortTermBorrowings"
    pieces = {
        "CommercialPaper": parts.at("commercial_paper", end),
        "OtherShortTermBorrowings": parts.at("other_short_term_borrowings", end),
    }
    tagged = {k: v for k, v in pieces.items() if v is not None}
    if not tagged:
        return None, "ShortTermBorrowings"
    return sum(tagged.values()), " + ".join(tagged)


def _edgar_complete(parts: DebtParts, end: date) -> tuple[float, str] | None:
    """S10 steps 1-2: the first complete EDGAR formula, then the residual plug."""
    total = parts.at("debt_total", end)
    lt_total = parts.at("long_term_debt", end)  # includes current maturities
    noncurrent = parts.at("long_term_debt_noncurrent", end)
    maturities = parts.at("long_term_debt_current", end)
    debt_current = parts.at("debt_current", end)  # current maturities + short-term
    short, short_formula = _short_term(parts, end)
    if total is not None:
        return total, "total debt tag"
    if noncurrent is not None and debt_current is not None:
        return noncurrent + debt_current, "long-term noncurrent + DebtCurrent"
    if lt_total is not None and short is not None:
        return lt_total + short, f"LongTermDebt + {short_formula}"
    if noncurrent is not None and maturities is not None and short is not None:
        return (
            noncurrent + maturities + short,
            f"long-term noncurrent + current maturities + {short_formula}",
        )
    # Residual: DebtCurrent is a documented superset of current maturities, so the
    # difference is the short-term borrowings, when it isn't negative.
    if lt_total is not None and debt_current is not None and maturities is not None:
        residual = debt_current - maturities
        if residual >= 0:
            return lt_total + residual, "LongTermDebt + (DebtCurrent - current maturities)"
    return None


def interest_bearing_debt(
    parts: DebtParts,
    yf_total_debt: Mapping[date, float],
    yf_capital_leases: Mapping[date, float],
) -> dict[date, Debt]:
    """Interest-bearing debt per balance-sheet date (DATA.md S10).

    1. The first complete EDGAR formula: a total-debt tag; long-term noncurrent +
       DebtCurrent; LongTermDebt (which includes current maturities) + short-term
       borrowings; long-term noncurrent + current maturities + short-term borrowings.
    2. LongTermDebt + (DebtCurrent - current maturities), when that residual is >= 0.
    3. Else yfinance `Total Debt` minus a positive `Capital Lease Obligations` replaces
       the whole balance (the bridge deducts operating leases once, separately). It's
       never added to a partial EDGAR sum. Leases above Total Debt leave no yfinance
       value for that year.
    4. Else, only when `LongTermDebt` itself is tagged, the missing short-term parts
       count as 0 and are named in `assumed_zero`. Otherwise there's no value.

    The yfinance rows are keyed by EDGAR fiscal-year end (`yf.total_debt`,
    `yf.capital_lease_obligations`).
    """
    dates = set(yf_total_debt)
    for series in parts.series.values():
        dates |= series.keys()
    out: dict[date, Debt] = {}
    for end in sorted(dates):
        complete = _edgar_complete(parts, end)
        if complete is not None:
            out[end] = Debt(end, complete[0], complete[1])
            continue
        if end in yf_total_debt:
            leases = yf_capital_leases.get(end)
            strip = leases if leases is not None and leases > 0 else None
            if strip is None or strip <= yf_total_debt[end]:
                value = yf_total_debt[end] - (strip or 0.0)
                formula = "yfinance Total Debt" + (" - Capital Lease Obligations" if strip else "")
                out[end] = Debt(end, value, formula, lease_strip=strip)
                continue
        lt_total = parts.at("long_term_debt", end)
        if lt_total is not None:
            _, short_formula = _short_term(parts, end)
            formula = f"LongTermDebt + {short_formula}"
            out[end] = Debt(end, lt_total, formula, assumed_zero=(short_formula,))
    return out


# ---- cash (S11) ----


@dataclass(frozen=True)
class Cash:
    end: date
    value: float
    formula: str
    substitution: str = "S11"
    note: str | None = None


def cash_balance(
    cash: Mapping[date, float],
    combined: Mapping[date, float],
    short_term_investments: Mapping[date, float],
    yf_combined: Mapping[date, float],
) -> dict[date, Cash]:
    """Cash, cash equivalents and short-term marketable securities (DATA.md S11).

    1. EDGAR `CashCashEquivalentsAndShortTermInvestments` (`combined`).
    2. EDGAR cash and equivalents + short-term investments, when both are tagged.
    3. yfinance `Cash Cash Equivalents And Short Term Investments`, keyed by EDGAR
       fiscal-year end.
    4. EDGAR cash and equivalents alone, with a note that no short-term investments
       were found.
    """
    out: dict[date, Cash] = {}
    for end in sorted(cash.keys() | combined.keys() | yf_combined.keys()):
        if end in combined:
            out[end] = Cash(end, combined[end], "cash, equivalents and short-term investments")
        elif end in cash and end in short_term_investments:
            value = cash[end] + short_term_investments[end]
            out[end] = Cash(end, value, "cash and equivalents + short-term investments")
        elif end in yf_combined:
            out[end] = Cash(end, yf_combined[end], "yfinance cash and short-term investments")
        else:
            note = "no short-term investments reported; counted as 0"
            out[end] = Cash(end, cash[end], "cash and equivalents", note=note)
    return out


# ---- excess cash and invested capital ----


def excess_cash(cash: float, revenue: float, params: Parameters) -> float:
    """SPEC.md: cash above 2% of revenue; never negative."""
    return max(0.0, cash - params.excess_cash_revenue_share * revenue)


def _record(debt: Debt, cash: Cash) -> tuple[list[str], list[str]]:
    """S10 and S11 IDs and notes for a result that used this debt and cash."""
    subs = [debt.substitution, cash.substitution]
    notes = [f"S10: debt from {debt.formula}", f"S11: cash from {cash.formula}"]
    if debt.lease_strip:
        notes.append(f"S10: removed capital lease obligations {debt.lease_strip:,.0f}")
    if debt.assumed_zero:
        notes.append(f"S10: counted as 0: {', '.join(debt.assumed_zero)}")
    if cash.note:
        notes.append(f"S11: {cash.note}")
    return subs, notes


@dataclass(frozen=True)
class InvestedCapital:
    book_equity: float
    debt: float
    cash: float
    revenue: float  # the fiscal year's revenue, for the 2% operating-cash allowance
    excess_cash: float
    value: float
    substitutions: tuple[str, ...]
    notes: tuple[str, ...]


def invested_capital(
    book_equity: float, debt: Debt, cash: Cash, revenue: float, params: Parameters
) -> InvestedCapital:
    """SPEC.md: book equity + interest-bearing debt - excess cash."""
    extra = excess_cash(cash.value, revenue, params)
    subs, notes = _record(debt, cash)
    return InvestedCapital(
        book_equity,
        debt.value,
        cash.value,
        revenue,
        extra,
        book_equity + debt.value - extra,
        tuple(subs),
        tuple(notes),
    )


# ---- EV → equity ----


@dataclass(frozen=True)
class BridgeInputs:
    """Latest balance-sheet claims on the enterprise. None = not reported."""

    debt: Debt
    cash: Cash
    leases: float | None  # operating lease liability; None → 0 (S4)
    pension: float | None  # unfunded pension liability; None → 0 (S4)
    minority_interest: Fact  # from CompanyFacts.minority_interest (S9 recorded on the Fact)
    diluted_shares: float


@dataclass(frozen=True)
class EquityBridge:
    enterprise_value: float
    net_debt: float
    leases: float
    pension: float
    minority_interest: float
    minority_source: str
    equity_value: float
    diluted_shares: float
    per_share: float
    substitutions: tuple[str, ...] = field(default=())
    notes: tuple[str, ...] = field(default=())


def equity_bridge(enterprise_value: float, inputs: BridgeInputs) -> EquityBridge:
    """SPEC.md: EV - net debt - leases - unfunded pensions - minority interests, / diluted
    shares. Net debt = interest-bearing debt - cash."""
    if inputs.diluted_shares <= 0:
        raise NoFairValue("diluted shares: not positive")
    subs, notes = _record(inputs.debt, inputs.cash)
    leases, pension = inputs.leases, inputs.pension
    if leases is None:
        leases = 0.0
        subs.append("S4")
        notes.append("S4: lease liability not reported, counted as 0")
    if pension is None:
        pension = 0.0
        if "S4" not in subs:
            subs.append("S4")
        notes.append("S4: unfunded pension not reported, counted as 0")
    mi = inputs.minority_interest
    if mi.substitution is not None:
        subs.append(mi.substitution)
        notes.append(f"{mi.substitution}: minority interest from {mi.source}")
    net_debt = inputs.debt.value - inputs.cash.value
    equity = enterprise_value - net_debt - leases - pension - mi.value
    return EquityBridge(
        enterprise_value=enterprise_value,
        net_debt=net_debt,
        leases=leases,
        pension=pension,
        minority_interest=mi.value,
        minority_source=mi.source,
        equity_value=equity,
        diluted_shares=inputs.diluted_shares,
        per_share=equity / inputs.diluted_shares,
        substitutions=tuple(subs),
        notes=tuple(notes),
    )
