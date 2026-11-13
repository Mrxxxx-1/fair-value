"""One company, from provider data to a screen row. Pure: parsed EDGAR facts and
yfinance frames come in, a `Row` comes out; nothing here fetches or reads the clock
(the run date is an input).

Two passes, because the multiples, sector P/E and P/FFO legs need every peer:
1. `prepare` builds the inputs every model shares (price, cost of equity, debt, cash,
   operating normalization) and the company's own peer metrics.
2. `value_*` values one company against the peer metrics of all the others.

A missing required input anywhere becomes `no fair value` with the reason recorded.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import date
from itertools import pairwise
from typing import Any

from fair_value.config import Parameters
from fair_value.data import yf
from fair_value.data.edgar import CompanyFacts, Fact
from fair_value.data.gics import SUB_INDUSTRIES
from fair_value.data.universe import Constituent
from fair_value.screen import gate as gates
from fair_value.screen import rule
from fair_value.screen.combine import Combined, Status, combine_operating, combine_utility
from fair_value.screen.ranges import PriceRanges, price_ranges
from fair_value.screen.routing import Model, route
from fair_value.valuation import market
from fair_value.valuation.bridge import (
    BridgeInputs,
    Cash,
    Debt,
    DebtParts,
    cash_balance,
    interest_bearing_debt,
    invested_capital,
)
from fair_value.valuation.common import (
    YEAR_GAP_DAYS,
    NoFairValue,
    split_adjusted,
    unit_repaired,
)
from fair_value.valuation.dcf import (
    DcfInputs,
    DcfResult,
    consensus_growth,
    dcf,
    sustainable_margin,
)
from fair_value.valuation.financials import justified_price_to_book
from fair_value.valuation.graham import Graham, graham, intangibles_at
from fair_value.valuation.multiples import Multiples, PeerMetrics, multiples, peer_metrics
from fair_value.valuation.normalize import (
    NormalizedEarnings,
    NormalizedMargin,
    complete_ebit,
    complete_interest,
    complete_interest_income,
    normalized_earnings,
    normalized_margin,
    uses_median_margin,
)
from fair_value.valuation.reits import (
    NormalizedFfo,
    ReitPeer,
    normalized_ffo_per_share,
    price_to_ffo_value,
    reit_peer,
    synthetic_ffo,
)
from fair_value.valuation.utilities import dividend_discount, sector_pe_value


def _values(series: dict[date, Fact]) -> dict[date, float]:
    return {d: f.value for d, f in series.items()}


def _at[T](series: dict[date, T], end: date, what: str) -> T:
    if end not in series:
        raise NoFairValue(f"{what}: no value for the latest fiscal year {end}")
    return series[end]


# ---- run-wide market inputs ----


@dataclass(frozen=True)
class MarketInputs:
    run_date: date
    last_month: date  # last complete month before the run date, for beta
    treasury: float
    a_yield: market.ARatedYield
    index_monthly: dict[date, float]  # ^GSPC adjusted monthly closes


def market_inputs(raw: yf.MarketRaw, run_date: date, params: Parameters) -> MarketInputs:
    first = run_date.replace(day=1)
    last_month = (
        date(first.year - 1, 12, 1) if first.month == 1 else first.replace(month=first.month - 1)
    )
    treasury = yf.tnx_yield(raw, run_date)
    index = {
        d: float(v)
        for d, v in yf.monthly_adj_close(raw.gspc_monthly).items()
        if isinstance(d, date)
    }
    return MarketInputs(
        run_date, last_month, treasury, market.a_rated_yield(treasury, params), index
    )


# ---- pass 1: shared inputs ----


@dataclass(frozen=True)
class Common:
    """What every model uses: price, fiscal years, cost of equity, balance sheet."""

    constituent: Constituent
    model: Model
    industry_code: str
    price: float
    fiscal_ends: list[date]
    latest_end: date
    revenue: dict[date, float]
    shares: dict[date, Fact]
    beta: market.Beta | None  # None when beta can't be computed (reason in beta_error)
    cost_of_equity: float | None
    debt: dict[date, Debt]
    cash: dict[date, Cash]
    book_equity: dict[date, float]
    beta_error: str | None = None
    split_notes: tuple[str, ...] = ()  # C30 and C24 adjustments to `shares`
    revenue_notes: tuple[str, ...] = ()  # C26 tag skips, recent years
    revenue_rejected: tuple[date, ...] = ()  # C26: years with no positive revenue tag

    def ke(self) -> float:
        """Cost of equity, for the models that need it (not REITs, not peer metrics)."""
        if self.cost_of_equity is None:
            raise NoFairValue(self.beta_error or "beta: not available")
        return self.cost_of_equity


@dataclass(frozen=True)
class Operating:
    """The operating-company normalization (used by operating companies and utilities,
    and for the peer metrics of every non-financial)."""

    tax: market.TaxRate
    interest: dict[date, Fact]  # S6-completed interest expense
    ebit: dict[date, Fact]  # S5-completed EBIT
    margin: NormalizedMargin
    earnings: NormalizedEarnings
    claims: BridgeInputs


@dataclass(frozen=True)
class Prepared:
    common: Common
    operating: Operating | None  # None when the normalization failed (reason below)
    operating_error: str | None
    peer: PeerMetrics | None
    ffo: NormalizedFfo | None  # REITs only
    reit_peer: ReitPeer | None
    ffo_error: str | None = None


def _common(
    c: Constituent,
    model: Model,
    f: CompanyFacts,
    raw: yf.YfRaw,
    m: MarketInputs,
    params: Parameters,
) -> Common:
    revenue_facts, revenue_rejected = f.revenue()  # C26 tag rules
    revenue = _values(revenue_facts)
    if not revenue:
        raise NoFairValue("revenue: no annual values")
    ends = sorted(revenue)
    latest_end = ends[-1]
    stock = {
        d: float(v)
        for d, v in yf.monthly_adj_close(raw.prices_monthly).items()
        if isinstance(d, date)
    }
    # Beta only feeds the cost of equity; a REIT or a peer doesn't need it.
    b: market.Beta | None = None
    beta_error: str | None = None
    try:
        b = market.beta(stock, m.index_monthly, m.last_month, params)
    except NoFairValue as missing:
        beta_error = str(missing)
    debt = interest_bearing_debt(
        DebtParts.from_facts(f), yf.total_debt(raw, ends), yf.capital_lease_obligations(raw, ends)
    )
    # C24: share counts filed before a split, scaled to match split-adjusted prices
    shares, split_notes = share_series(f, raw, m, params)  # C30, then C24
    cash = cash_balance(
        _values(f.concept("cash")),
        _values(f.concept("cash_and_short_term_investments")),
        _values(f.concept("short_term_investments")),
        yf.cash_and_short_term_investments(raw, ends),
    )
    return Common(
        constituent=c,
        model=model,
        industry_code=SUB_INDUSTRIES[c.sub_industry].industry_code,
        price=yf.last_close(raw, m.run_date),
        fiscal_ends=ends,
        latest_end=latest_end,
        revenue=revenue,
        revenue_notes=tuple(x.note for x in revenue_facts.values() if x.note),  # every skip
        revenue_rejected=tuple(revenue_rejected),
        shares=shares,
        beta=b,
        cost_of_equity=None if b is None else market.cost_of_equity(m.treasury, b.adjusted, params),
        debt=debt,
        cash=cash,
        book_equity=_values(f.book_equity()),
        beta_error=beta_error,
        split_notes=tuple(split_notes),
    )


def _operating(
    cm: Common, f: CompanyFacts, raw: yf.YfRaw, m: MarketInputs, params: Parameters
) -> Operating:
    ends, t = cm.fiscal_ends, cm.latest_end
    tax = market.tax_rate(
        _values(f.concept("pretax_income")), _values(f.concept("income_tax")), params
    )
    yf_interest = yf.interest_expense(raw, ends)
    debt_values = {d: x.value for d, x in cm.debt.items()}
    interest = complete_interest(
        f.interest_expense(yf_interest), debt_values, ends, m.a_yield.value
    )
    ebit = complete_ebit(f.ebit(yf_interest), f.concept("pretax_income"), interest)
    margin = normalized_margin(
        ebit,
        cm.revenue,
        yf.non_recurring_items(raw, True, ends),
        yf.non_recurring_items(raw, False, ends),
        uses_median_margin(cm.constituent.sector, cm.constituent.sub_industry, params),
        params,
    )
    income = complete_interest_income(f.concept("interest_income"), yf.interest_income(raw, ends))
    earnings = normalized_earnings(
        margin, cm.revenue, yf.ttm_revenue(raw), f.d_and_a(), tax.value, interest, income, cm.shares
    )
    minority = f.minority_interest().get(t) or Fact(t, 0.0, "not reported", "S9")
    claims = BridgeInputs(
        debt=_at(cm.debt, t, "interest-bearing debt"),
        cash=_at(cm.cash, t, "cash"),
        leases=_values(f.concept("operating_lease_liability")).get(t),
        pension=_values(f.pension_liability()).get(t),
        minority_interest=minority,
        diluted_shares=_at(cm.shares, t, "diluted shares").value,
    )
    return Operating(tax, interest, ebit, margin, earnings, claims)


def prepare(
    c: Constituent, f: CompanyFacts, raw: yf.YfRaw, m: MarketInputs, params: Parameters
) -> Prepared | None:
    """Pass 1 for one constituent; None when it's excluded (BRK). Raises NoFairValue
    when even the shared inputs are missing."""
    model = route(c.ticker, c.sub_industry, params)
    if model is None:
        return None
    cm = _common(c, model, f, raw, m, params)
    op: Operating | None = None
    op_error: str | None = None
    peer: PeerMetrics | None = None
    if model != "financial":
        try:
            op = _operating(cm, f, raw, m, params)
        except NoFairValue as missing:
            op_error = str(missing)
        else:
            e = op.earnings
            peer = peer_metrics(
                c.ticker,
                c.cik,
                c.sub_industry,
                cm.industry_code,
                c.sector,
                cm.price,
                e.eps,
                e.ebitda,
                e.revenue,
                e.margin,
                op.claims,
            )
    ffo: NormalizedFfo | None = None
    rpeer: ReitPeer | None = None
    ffo_error: str | None = None
    if model == "reit":
        try:
            series = synthetic_ffo(
                _values(f.concept("net_income")),
                _values(f.d_and_a()),
                _values(f.concept("gain_on_sale_real_estate")),
            )
            ffo = normalized_ffo_per_share(series, _values(cm.shares), cm.latest_end, params)
        except NoFairValue as missing:
            ffo_error = str(missing)
        else:
            rpeer = reit_peer(c.ticker, c.cik, cm.price, ffo.value)
    return Prepared(cm, op, op_error, peer, ffo, rpeer, ffo_error)


# ---- pass 2: rows ----


@dataclass
class Row:
    """One output row (SPEC.md, "Output"), plus the work behind it."""

    ticker: str
    name: str
    sector: str
    model: Model | None
    price: float | None
    dcf: float | None = None
    multiples: float | None = None
    graham: float | None = None
    fair_value: float | None = None
    discount: float | None = None
    status: Status = "no fair value"
    gate_passed: bool | None = None
    gate_failed: tuple[str, ...] = ()
    undervalued: bool = False
    high_conviction: bool = False
    ranges: PriceRanges | None = None  # buy and sell ranges; undervalued rows only
    substitutions: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    reason: str | None = None  # why there's no fair value
    flags: list[str] = field(default_factory=list)  # C28: informational, never a test
    detail: dict[str, Any] = field(default_factory=dict)  # intermediate results


def _record(row: Row, subs: Sequence[str] = (), notes: Sequence[str | None] = ()) -> None:
    for s in subs:
        for part in s.split("+"):
            if part and part not in row.substitutions:
                row.substitutions.append(part)
    for n in notes:
        if n and n not in row.notes:
            row.notes.append(n)


def _facts_subs(*series: dict[date, Fact]) -> list[str]:
    return [f.substitution for s in series for f in s.values() if f.substitution]


def no_fair_value_row(c: Constituent, model: Model | None, price: float | None, reason: str) -> Row:
    return Row(c.ticker, c.name, c.sector, model, price, reason=reason)


def share_series(
    f: CompanyFacts, raw: yf.YfRaw, m: MarketInputs, params: Parameters
) -> tuple[dict[date, Fact], list[str]]:
    """Diluted shares with C30 (wrong-unit years, on the raw counts) and then C24
    (splits after each filing date), and the notes for every adjusted year."""
    repaired, unit_notes = unit_repaired(
        f.diluted_shares(), params.share_unit_jump, params.share_unit_min_count
    )
    shares, split_notes = split_adjusted(repaired, yf.split_history(raw), m.run_date)
    return shares, unit_notes + split_notes


def failed_row(
    c: Constituent,
    model: Model,
    f: CompanyFacts,
    raw: yf.YfRaw,
    m: MarketInputs,
    reason: str,
    params: Parameters,
) -> Row:
    """A no-fair-value row for a pass-1 failure. It keeps the model and, when the daily
    closes allow, the price, plus the C26/C30/C24 notes and the C28 flags that the data
    supports (every row carries flags)."""
    try:
        price: float | None = yf.last_close(raw, m.run_date)
    except (KeyError, ValueError):
        price = None
    row = no_fair_value_row(c, model, price, reason)
    try:
        revenue_facts, rejected = f.revenue()
        shares, share_notes = share_series(f, raw, m, params)
        revenue = _values(revenue_facts)
        _record(row, notes=[x.note for x in revenue_facts.values()] + share_notes)
        row.flags = data_flags(
            sorted(revenue), revenue, rejected, f.ebit(), None, shares, None, price, params
        )
    except Exception as error:  # the data behind the flags is itself malformed
        row.notes.append(f"flags not computed: {error!r}")
    return row


def _finish(row: Row, combined: Combined, gate: gates.Gate, params: Parameters) -> None:
    row.status, row.fair_value = combined.status, combined.value
    row.gate_passed, row.gate_failed = gate.passed, gate.failed
    row.detail["combined"] = combined
    row.detail["gate"] = gate
    if combined.value is not None and combined.value > 0 and row.price is not None:
        row.discount = rule.discount(combined.value, row.price)
        row.undervalued = rule.undervalued(
            combined.status, combined.value, row.price, gate.passed, params
        )
    if combined.reason:
        _record(row, notes=[combined.reason])
    if combined.status == "no fair value":
        row.reason = combined.reason


def _ranges(
    row: Row, legs: dict[str, float | None], params: Parameters, graham: float | None = None
) -> None:
    """SPEC.md, "Price ranges": buy and sell ranges, on undervalued rows only."""
    if row.undervalued:
        row.ranges = price_ranges(row.status, row.fair_value, legs, graham, params)


def _recent(series: dict[date, Fact], ends: Sequence[date], years: int = 5) -> dict[date, Fact]:
    """The facts behind the multi-year windows (capital structure, share growth)."""
    return {d: series[d] for d in ends[-years:] if d in series}


def _debt_notes(debt: dict[date, Debt], years: Sequence[date]) -> list[str]:
    """S10 notes for the earlier years the debt weight and cost of debt used."""
    notes: list[str] = []
    for d in years:
        x = debt[d]
        if x.assumed_zero:
            notes.append(f"S10 {d}: counted as 0: {', '.join(x.assumed_zero)}")
        if x.lease_strip:
            notes.append(f"S10 {d}: removed capital lease obligations {x.lease_strip:,.0f}")
    return notes


def _share_growth(p: Prepared, raw: yf.YfRaw, params: Parameters) -> gates.ShareGrowth:
    cm = p.common
    shares = _values(cm.shares)
    fcf = gates.fcf_per_share(yf.free_cash_flow(raw, cm.fiscal_ends), shares)
    return gates.share_growth(shares, fcf, cm.latest_end, params)


def _dcf_leg(
    row: Row, p: Prepared, raw: yf.YfRaw, m: MarketInputs, params: Parameters
) -> DcfResult:
    """WACC, invested capital and the DCF for a company with positive normalized EBIT.
    A missing input is no fair value for the name (C7)."""
    cm, op = p.common, p.operating
    assert op is not None
    t, ends = cm.latest_end, cm.fiscal_ends
    debt_values = {d: x.value for d, x in cm.debt.items()}
    try:
        equity = market.market_equity(yf.monthly_close(raw.prices_monthly), _values(cm.shares))
        weight = market.debt_weight(debt_values, equity, ends, op.claims.cash.value, params)
        kd = market.cost_of_debt(op.interest[t].value, debt_values, ends, m.a_yield.value)
        w = market.wacc(cm.ke(), kd.value, op.tax.value, weight.value, params)
        book = _at(cm.book_equity, t, "book equity")
        ic = invested_capital(book, op.claims.debt, op.claims.cash, cm.revenue[t], params)
        growth = consensus_growth(yf.consensus(raw), cm.revenue, params)
        sust = sustainable_margin(op.margin.median, op.margin.latest_margin, params)
        inputs = DcfInputs(
            cm.revenue[t],
            growth,
            op.margin.value,
            sust.value,
            op.tax.value,
            w.value,
            ic.value,
            sust.note,
        )
        result = dcf(inputs, op.claims, params)
    except NoFairValue as missing:
        raise NoFairValue(f"DCF: {missing}") from missing
    row.dcf = result.per_share
    row.detail.update(wacc=w, debt_weight=weight, cost_of_debt=kd, invested_capital=ic, dcf=result)
    _record(
        row,
        list(result.substitutions) + list(ic.substitutions),
        list(result.notes)
        + list(weight.notes)
        + list(ic.notes)
        + _debt_notes(cm.debt, list(weight.ratios)),
    )
    return result


def value_operating(
    p: Prepared,
    f: CompanyFacts,
    raw: yf.YfRaw,
    m: MarketInputs,
    universe: Sequence[PeerMetrics],
    params: Parameters,
) -> Row:
    cm, op = p.common, p.operating
    c = cm.constituent
    if op is None:
        return no_fair_value_row(c, cm.model, cm.price, p.operating_error or "normalization failed")
    row = Row(c.ticker, c.name, c.sector, cm.model, cm.price)
    t, ends = cm.latest_end, cm.fiscal_ends
    e = op.earnings
    _record(row, ["S2", op.claims.debt.substitution, op.claims.cash.substitution])
    _record(
        row,
        list(e.substitutions) + _facts_subs({t: op.ebit[t]}, _recent(cm.shares, ends)),
        list(op.margin.notes) + list(e.notes),
    )

    # DCF leg. With normalized EBIT <= 0 it's empty (C3) and its inputs aren't needed,
    # so that check comes first; otherwise a missing input is no fair value (C7).
    dcf_result: DcfResult | None = None
    if op.margin.value <= 0:
        _record(row, notes=["C3: normalized EBIT not positive; DCF leg empty"])
    else:
        dcf_result = _dcf_leg(row, p, raw, m, params)

    # Multiples leg
    mult: Multiples = multiples(
        c.cik,
        c.sub_industry,
        cm.industry_code,
        c.sector,
        e.eps,
        e.ebitda,
        e.ebit,
        e.revenue,
        e.margin,
        op.claims,
        universe,
        params,
    )
    row.multiples = mult.value
    row.detail["multiples"] = mult
    _record(row, [s for b in mult.bridges.values() for s in b.substitutions], list(mult.notes))

    # Graham
    g: Graham | None = None
    try:
        intangibles = intangibles_at(
            _values(f.concept("intangibles")),
            _values(f.concept("intangibles_finite")),
            _values(f.concept("intangibles_indefinite")),
            t,
        )
        g = graham(
            e.eps,
            _at(cm.book_equity, t, "book equity"),
            e.diluted_shares,
            _values(f.concept("eps_diluted")),
            t,
            _values(f.concept("goodwill")).get(t),
            intangibles,
            params,
        )
        row.graham = g.value
        row.detail["graham"] = g
        _record(row, notes=[*g.notes, *(f"Graham not eligible: {r}" for r in g.reasons)])
    except NoFairValue as missing:
        row.detail["graham_error"] = str(missing)
        _record(row, notes=[f"Graham: {missing}"])

    combined = combine_operating(row.dcf, row.multiples, row.graham, params)
    net_debt = op.claims.debt.value - op.claims.cash.value
    terminal = dcf_result.base.terminal_share if dcf_result and dcf_result.base else None
    growth = _share_growth(p, raw, params)
    _record(row, notes=[growth.reason])
    gate = gates.operating_gate(
        e.ebit,
        e.ebitda,
        op.ebit[t].value,
        net_debt,
        op.interest[t].value,
        terminal,
        growth,
        params,
    )
    _finish(row, combined, gate, params)
    row.high_conviction = rule.high_conviction_operating(
        row.undervalued, row.status, cm.price, row.dcf, row.multiples, row.graham, params
    )
    _ranges(row, {"DCF value": row.dcf, "multiples value": row.multiples}, params, row.graham)
    return row


def value_utility(
    p: Prepared,
    f: CompanyFacts,
    raw: yf.YfRaw,
    universe: Sequence[PeerMetrics],
    params: Parameters,
) -> Row:
    cm, op = p.common, p.operating
    c = cm.constituent
    if op is None:
        return no_fair_value_row(c, cm.model, cm.price, p.operating_error or "normalization failed")
    row = Row(c.ticker, c.name, c.sector, cm.model, cm.price)
    t, e = cm.latest_end, op.earnings
    _record(row, list(e.substitutions), list(op.margin.notes) + list(e.notes))
    # gate inputs: net debt (S10, S11), fiscal EBIT (S5), gross interest (S6; implied uses S2)
    interest = op.interest[t]
    implied = interest.substitution == "S6" and interest.source.startswith("A-rated")
    _record(
        row,
        [op.claims.debt.substitution, op.claims.cash.substitution]
        + _facts_subs({t: interest}, {t: op.ebit[t]}, _recent(cm.shares, cm.fiscal_ends))
        + (["S2"] if implied else []),
    )
    ddm = dividend_discount(
        _values(f.concept("dividends_per_share")),
        t,
        yf.dividend_rate(raw),
        cm.ke(),
        params,
    )
    pe = sector_pe_value(c.cik, c.sector, e.eps, universe)
    row.dcf, row.multiples = ddm.value, pe.value  # DDM and P/E shown in the leg columns
    row.detail.update(ddm=ddm, sector_pe=pe)
    _record(row, notes=[ddm.reason, pe.reason])
    combined = combine_utility(ddm.value, pe.value, params)
    net_debt = op.claims.debt.value - op.claims.cash.value
    growth = _share_growth(p, raw, params)
    _record(row, notes=[growth.reason])
    gate = gates.operating_gate(
        e.ebit,
        e.ebitda,
        op.ebit[t].value,
        net_debt,
        op.interest[t].value,
        None,
        growth,
        params,
        utility=True,
    )
    _finish(row, combined, gate, params)
    row.high_conviction = rule.high_conviction_utility(
        row.undervalued, row.status, cm.price, ddm.value, pe.value, params
    )
    _ranges(row, {"DDM value": ddm.value, "P/E value": pe.value}, params)
    return row


def value_reit(
    p: Prepared,
    f: CompanyFacts,
    raw: yf.YfRaw,
    m: MarketInputs,
    peers: Sequence[ReitPeer],
    params: Parameters,
) -> Row:
    cm = p.common
    c = cm.constituent
    if p.ffo is None:
        return no_fair_value_row(c, cm.model, cm.price, p.ffo_error or "FFO not available")
    row = Row(c.ticker, c.name, c.sector, cm.model, cm.price)
    t = cm.latest_end
    window_shares = {d: cm.shares[d] for d in p.ffo.per_share if d in cm.shares}
    _record(row, ["S3", *_facts_subs(window_shares)], list(p.ffo.notes))
    value = price_to_ffo_value(c.cik, p.ffo.value, peers)
    row.multiples = value.value
    row.detail.update(ffo=p.ffo, p_ffo=value)
    debt, cash = _at(cm.debt, t, "interest-bearing debt"), _at(cm.cash, t, "cash")
    _record(row, [debt.substitution, cash.substitution])
    # C19: latest fiscal EBIT (S5, with S6's implied interest where needed) + D&A
    if p.operating is not None:
        ebit, interest = p.operating.ebit, p.operating.interest
    else:
        yf_interest = yf.interest_expense(raw, cm.fiscal_ends)
        debt_values = {d: x.value for d, x in cm.debt.items()}
        interest = complete_interest(
            f.interest_expense(yf_interest), debt_values, cm.fiscal_ends, m.a_yield.value
        )
        ebit = complete_ebit(f.ebit(yf_interest), f.concept("pretax_income"), interest)
    implied = t in interest and interest[t].source.startswith("A-rated")  # S6 step 3 uses S2
    _record(row, _facts_subs({t: _at(ebit, t, "EBIT")}) + (["S2"] if implied else []))
    gate = gates.reit_gate(
        p.ffo.value,
        debt.value - cash.value,
        _at(ebit, t, "EBIT").value,
        _at(f.d_and_a(), t, "D&A").value,
        params,
    )
    combined = Combined("ok", value.value, None, {"P/FFO": 1.0})
    _finish(row, combined, gate, params)
    row.high_conviction = rule.high_conviction_single_leg(row.undervalued, row.status)
    _ranges(row, {"P/FFO value": value.value}, params)
    return row


def value_financial(p: Prepared, f: CompanyFacts, params: Parameters) -> Row:
    cm = p.common
    c = cm.constituent
    row = Row(c.ticker, c.name, c.sector, cm.model, cm.price)
    t = cm.latest_end
    shares = _at(cm.shares, t, "diluted shares")
    _record(row, _facts_subs({t: shares}))
    pb = justified_price_to_book(
        _values(f.concept("net_income")),
        cm.book_equity,
        _values(f.concept("eps_diluted")),
        _values(f.concept("dividends_per_share")),
        t,
        shares.value,
        cm.ke(),
        params,
    )
    row.multiples = pb.value
    row.detail["justified_pb"] = pb
    _record(row, notes=list(pb.notes))
    gate = gates.financial_gate(pb.normalized_roe, cm.book_equity[t], pb.book_value_per_share)
    _finish(row, Combined("ok", pb.value, None, {"justified P/B": 1.0}), gate, params)
    row.high_conviction = rule.high_conviction_single_leg(row.undervalued, row.status)
    _ranges(row, {"justified P/B value": pb.value}, params)
    return row


def guarded(
    c: Constituent, fn: Callable[[], Row], model: Model | None = None, price: float | None = None
) -> Row:
    """Run a valuation step; a NoFairValue anywhere becomes a no-fair-value row."""
    try:
        return fn()
    except NoFairValue as missing:
        return no_fair_value_row(c, model, price, str(missing))


def value(
    p: Prepared,
    f: CompanyFacts,
    raw: yf.YfRaw,
    m: MarketInputs,
    peers: Sequence[PeerMetrics],
    reit_peers: Sequence[ReitPeer],
    params: Parameters,
) -> Row:
    """Pass 2 for one prepared company: its model's valuation, gate and screen rule."""
    cm = p.common
    c, model = cm.constituent, cm.model

    def run() -> Row:
        if model == "operating":
            return value_operating(p, f, raw, m, peers, params)
        if model == "utility":
            return value_utility(p, f, raw, peers, params)
        if model == "reit":
            return value_reit(p, f, raw, m, reit_peers, params)
        return value_financial(p, f, params)

    row = guarded(c, run, model, cm.price)
    _record(row, notes=list(cm.split_notes) + list(cm.revenue_notes))
    row.flags = _flags(row, p, params)
    return row


def _flags(row: Row, p: Prepared, params: Parameters) -> list[str]:
    """C28 flags for a prepared company (see `data_flags`)."""
    cm, op = p.common, p.operating
    return data_flags(
        cm.fiscal_ends,
        cm.revenue,
        cm.revenue_rejected,
        None if op is None else op.ebit,
        None if op is None else (op.margin.latest_end, op.margin.latest_margin),
        cm.shares,
        row.fair_value,
        row.price,
        params,
    )


def data_flags(
    fiscal_ends: Sequence[date],
    revenue: dict[date, float],
    revenue_rejected: Sequence[date],
    ebit: dict[date, Fact] | None,
    adjusted_margin: tuple[date, float] | None,
    shares: dict[date, Fact],
    fair_value: float | None,
    price: float | None,
    params: Parameters,
) -> list[str]:
    """C28 flags: a data check on every row, over the last 10 fiscal years. They change
    neither the fair value nor the gate; they point at values to look at."""
    ends = list(fiscal_ends[-params.flag_share_years :])
    flags: list[str] = []
    for d in ends:
        if ebit is not None and d in ebit and revenue.get(d, 0) > 0:
            margin = ebit[d].value / revenue[d]
            if margin > 1:
                flags.append(f"EBIT above revenue in {d} (margin {margin:.0%})")
    if adjusted_margin is not None and adjusted_margin[1] > 1:
        d, margin = adjusted_margin
        flags.append(f"EBIT after one-offs above revenue in {d} (margin {margin:.0%})")
    flags += [
        f"revenue zero or negative in every tag for {d}"
        for d in revenue_rejected
        if not ends or d >= ends[0]
    ]
    limit = params.flag_share_change
    for a, b in pairwise(ends):  # one fiscal year apart, both with a count
        one_year = YEAR_GAP_DAYS[0] <= (b - a).days <= YEAR_GAP_DAYS[1]
        if one_year and a in shares and b in shares and shares[a].value > 0:
            change = shares[b].value / shares[a].value - 1
            if abs(change) > limit:
                flags.append(f"diluted shares {change:+.0%} from {a} to {b}")
    if fair_value is not None and price:
        ratio = fair_value / price
        if ratio > params.flag_fv_high or ratio < params.flag_fv_low:
            flags.append(f"fair value {ratio:.2f}x the price")
    return flags


__all__ = [
    "MarketInputs",
    "Prepared",
    "Row",
    "guarded",
    "market_inputs",
    "prepare",
    "value",
    "value_financial",
    "value_operating",
    "value_reit",
    "value_utility",
]
