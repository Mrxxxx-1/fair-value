"""Normalized earnings: EBIT margin, EBIT, EBITDA, EPS.

SPEC.md, "Normalized earnings", with DATA.md S5 (EBIT = pretax + interest), S6
(implied interest), S7 (basic shares) and S8 (which one-offs to remove depends on
the EBIT base). Pure: EDGAR series come in as {date: Fact} so substitutions made in
the data layer stay visible here.
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date

from fair_value.config import Parameters
from fair_value.data.edgar import MAX_ANNUAL_DAYS, MIN_ANNUAL_DAYS, Fact
from fair_value.valuation.common import NoFairValue, last_n, latest, median_of

# ---- S6 implied interest and S5 EBIT for the years the data layer couldn't fill ----


def complete_interest(
    interest: Mapping[date, Fact],
    debt: Mapping[date, float],
    fiscal_ends: Iterable[date],
    a_yield: float,
) -> dict[date, Fact]:
    """S6 step 3: for fiscal years with no reported interest, implied interest =
    A-rated yield x average interest-bearing debt (opening and closing balance).

    `interest` already holds S6 steps 1-2 (EDGAR, then yfinance). A year whose
    closing debt, or opening debt at the prior fiscal-year end, is missing stays
    missing. Not for financials (S6).
    """
    out = dict(interest)
    debt_ends = sorted(debt)
    for end in fiscal_ends:
        if end in out or end not in debt:
            continue
        earlier = [d for d in debt_ends if d < end]
        if not earlier or not MIN_ANNUAL_DAYS <= (end - earlier[-1]).days <= MAX_ANNUAL_DAYS:
            continue  # no balance at the prior fiscal-year end
        opening = debt[earlier[-1]]
        value = a_yield * (opening + debt[end]) / 2
        out[end] = Fact(end, value, "A-rated yield x average interest-bearing debt", "S6")
    return dict(sorted(out.items()))


def complete_ebit(
    ebit: Mapping[date, Fact], pretax_income: Mapping[date, Fact], interest: Mapping[date, Fact]
) -> dict[date, Fact]:
    """S5 for the years the data layer left out: pretax income + interest, where the
    interest is S6's implied value (recorded as S5+S6)."""
    out = dict(ebit)
    for end in pretax_income.keys() - out.keys():
        if end in interest:
            value = pretax_income[end].value + interest[end].value
            subs = "S5" if interest[end].substitution is None else "S5+S6"
            out[end] = Fact(end, value, "pretax_income + interest_expense", subs)
    return dict(sorted(out.items()))


# ---- normalized margin ----


def uses_median_margin(sector: str, sub_industry: str, params: Parameters) -> bool:
    """SPEC.md: energy, materials, semiconductors and automobiles use the 7-year median."""
    return (
        sector in params.median_margin_sectors
        or sub_industry in params.median_margin_sub_industries
    )


def _subs(fact: Fact) -> list[str]:
    return fact.substitution.split("+") if fact.substitution else []


@dataclass(frozen=True)
class NormalizedMargin:
    rule: str  # "7-year median (sector rule)", "latest fiscal", "7-year median (guard)",
    # or "latest fiscal (guard skipped)" when the median isn't positive (C8)
    margins: dict[date, float]  # the 7 fiscal-year EBIT margins behind the median
    median: float
    latest_end: date
    latest_ebit: float  # as reported (or S5)
    one_off: float | None  # S8 amount removed (gain positive); None when not reported
    one_off_row: str  # yfinance row S8 picked for this EBIT base
    latest_margin: float  # latest fiscal margin after S8: the DCF's "current margin" (C2)
    value: float
    substitutions: tuple[str, ...]
    notes: tuple[str, ...]


def normalized_margin(
    ebit: Mapping[date, Fact],
    revenue: Mapping[date, float],
    special_income_charges: Mapping[date, float],
    total_unusual_items: Mapping[date, float],
    median_rule: bool,
    params: Parameters,
) -> NormalizedMargin:
    """SPEC.md normalized EBIT margin.

    The one-off rows are yfinance values re-keyed to EDGAR fiscal-year ends
    (`yf.statement_row` + `yf.align_to_fiscal_ends`); positive is a gain. S8 picks
    the row by the latest year's EBIT base: reported operating income → `Special
    Income Charges`; pretax + interest (S5) → `Total Unusual Items`; a missing row
    → nothing removed. The 0.5x-1.5x median guard runs after the removal.
    """
    latest_rev_end, _ = latest(revenue, "revenue")
    # A year without positive revenue has no margin: it counts as a missing year, so
    # inside the 7-year window it's no fair value via the window check (ETN, VRT).
    margins_all = {
        d: ebit[d].value / revenue[d] for d in ebit.keys() & revenue.keys() if revenue[d] > 0
    }
    window = last_n(margins_all, params.median_margin_years, "EBIT margin")
    if window[-1][0] != latest_rev_end:
        raise NoFairValue(f"EBIT: no value for the latest fiscal year {latest_rev_end}")
    margins = dict(window)
    mid = median_of(list(margins.values()))
    end = latest_rev_end
    fact = ebit[end]
    subs: list[str] = []
    for d in margins:
        subs += [s for s in _subs(ebit[d]) if s not in subs]

    # The latest margin after S8 is computed for every company: it's the "current
    # margin" that caps the DCF's sustainable margin (DATA.md C2), even where the
    # sector rule sets the normalized margin to the median.
    on_operating_income = fact.substitution is None
    row = "Special Income Charges" if on_operating_income else "Total Unusual Items"
    item = (special_income_charges if on_operating_income else total_unusual_items).get(end)
    notes = [
        f"S8: removed {row} {item:,.0f} from EBIT"
        if item is not None
        else f"S8: no {row} reported for {end}; nothing removed"
    ]
    if "S8" not in subs:
        subs.append("S8")
    adjusted = (fact.value - (item or 0.0)) / revenue[end]

    if median_rule:
        return NormalizedMargin(
            "7-year median (sector rule)",
            margins,
            mid,
            end,
            fact.value,
            item,
            row,
            adjusted,
            mid,
            tuple(subs),
            tuple(notes),
        )

    if mid <= 0:
        # C8: the multiplicative guard has no meaning around a non-positive median.
        notes.append(f"C8: 7-year median {mid:.4f} not positive; 0.5x-1.5x guard skipped")
        guarded, rule = False, "latest fiscal (guard skipped)"
    else:
        high, low = params.margin_guard_high * mid, params.margin_guard_low * mid
        guarded = adjusted > high or adjusted < low
        rule = "7-year median (guard)" if guarded else "latest fiscal"
    if guarded:
        notes.append(f"latest margin {adjusted:.4f} outside 0.5x-1.5x of median {mid:.4f}")
    return NormalizedMargin(
        rule,
        margins,
        mid,
        end,
        fact.value,
        item,
        row,
        adjusted,
        mid if guarded else adjusted,
        tuple(subs),
        tuple(notes),
    )


# ---- normalized EBIT, EBITDA, EPS ----


@dataclass(frozen=True)
class NormalizedEarnings:
    revenue: float
    revenue_source: str  # "trailing four quarters" or "fiscal year <end>"
    margin: float
    ebit: float
    d_and_a: float
    ebitda: float
    tax_rate: float
    interest_expense: float  # gross, as used for cost of debt and coverage
    interest_income: float
    net_interest: float  # expense - income, signed
    after_tax_net_interest: float  # net interest x (1 - t), not floored
    diluted_shares: float
    eps: float
    substitutions: tuple[str, ...]
    notes: tuple[str, ...]


def complete_interest_income(
    edgar: Mapping[date, Fact], yf_interest_income: Mapping[date, float]
) -> dict[date, Fact]:
    """S12: EDGAR interest income tags, else yfinance `Interest Income` (keyed by EDGAR
    fiscal-year end). Not for financials."""
    out = dict(edgar)
    for end, value in yf_interest_income.items():
        if end not in out:
            out[end] = Fact(end, value, "yfinance Interest Income", "S12")
    return dict(sorted(out.items()))


def normalized_earnings(
    margin: NormalizedMargin,
    revenue: Mapping[date, float],
    ttm_revenue: float | None,
    d_and_a: Mapping[date, Fact],
    tax_rate: float,
    interest_expense: Mapping[date, Fact],
    interest_income: Mapping[date, Fact],
    diluted_shares: Mapping[date, Fact],
) -> NormalizedEarnings:
    """SPEC.md:
    normalized EBIT   = normalized margin x latest revenue (TTM when reported, else FY)
    normalized EBITDA = normalized EBIT + latest D&A
    normalized EPS    = (EBIT x (1 - t) - after-tax net interest) / diluted shares

    Net interest = interest expense - interest income, signed, and taxed at t without
    a floor (DATA.md S12): a net-cash company's net interest income raises EPS.
    Interest expense is the S6-completed series; cost of debt and the coverage gate
    use it gross. Interest income missing from both sources counts as 0 (S12, noted).
    D&A, interest and diluted shares are the latest fiscal year's (`margin.latest_end`).
    """
    end = margin.latest_end
    if ttm_revenue is not None:
        rev, source = ttm_revenue, "trailing four quarters"
    else:
        rev, source = revenue[end], f"fiscal year {end}"
    required = (
        ("D&A", d_and_a),
        ("interest expense", interest_expense),
        ("shares", diluted_shares),
    )
    for name, series in required:
        if end not in series:
            raise NoFairValue(f"{name}: no value for the latest fiscal year {end}")
    da, expense, shares = d_and_a[end], interest_expense[end], diluted_shares[end]
    if shares.value <= 0:
        raise NoFairValue("diluted shares: not positive")
    subs = list(margin.substitutions)
    notes: list[str] = []
    if "S12" not in subs:
        subs.append("S12")  # signed net interest applies to every operating company
    income = interest_income.get(end)
    if income is None:
        income = Fact(end, 0.0, "not reported", "S12")
        notes.append(f"S12: no interest income reported for {end}; counted as 0 (provisional)")
    for f in (expense, income, shares):
        subs += [s for s in _subs(f) if s not in subs]
    ebit = margin.value * rev
    net = expense.value - income.value
    after_tax_net = net * (1 - tax_rate)
    return NormalizedEarnings(
        revenue=rev,
        revenue_source=source,
        margin=margin.value,
        ebit=ebit,
        d_and_a=da.value,
        ebitda=ebit + da.value,
        tax_rate=tax_rate,
        interest_expense=expense.value,
        interest_income=income.value,
        net_interest=net,
        after_tax_net_interest=after_tax_net,
        diluted_shares=shares.value,
        eps=(ebit * (1 - tax_rate) - after_tax_net) / shares.value,
        substitutions=tuple(subs),
        notes=tuple(notes),
    )
