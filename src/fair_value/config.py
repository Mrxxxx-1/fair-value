"""Run parameters: SPEC.md's Parameters table plus the DATA.md substitution constants.

One frozen model, so a run is reproducible from its `Parameters`. Every field cites
the SPEC.md row (or section) or the substitution ID it comes from. Rates are decimals.
"""

from pydantic import BaseModel, ConfigDict, Field


class Parameters(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    # ---- SPEC.md, Parameters table ----
    equity_risk_premium: float = 0.05  # "Equity risk premium: 5%"
    # "Explicit consensus window: Years 1-3", replaced by two years (S1)
    consensus_years: int = 2
    fade_complete_year: int = 10  # "Fade complete: Year 10"
    terminal_growth: float = 0.025  # "Terminal growth: 2.5%"
    mature_roic_spread: float = 0.01  # "Mature ROIC: WACC + 1%"
    wacc_floor_spread: float = 0.04  # "WACC floor: Terminal growth + 4%"
    dcf_weight: float = 0.60  # "Blend when legs agree: 60% DCF / 40% multiples"
    multiples_weight: float = 0.40  # same row
    graham_weight: float = 0.15  # "Graham weight when eligible: 15%, taken from multiples"
    agreement_limit: float = 0.25  # "Agreement limit: higher leg at most 25% above the lower"
    screen_discount: float = 0.25  # "Screen threshold: price at most 75% of fair value"
    peer_set_min: int = 5  # "Peer-set minimum: 5 names"
    ev_sales_margin_band: float = 0.05  # "EBIT margins within 5 percentage points"
    ev_sales_min_peers: int = 2  # C27: the EV/Sales leg needs two peers inside the band
    beta_months: int = 60  # "Beta: 5-year monthly"
    beta_raw_weight: float = 0.67  # "shrunk one-third toward 1": 0.67 x raw + 0.33
    beta_prior: float = 1.0  # the "1" that beta is shrunk toward
    tax_rate_floor: float = 0.15  # "Tax rate bounds: 15% to 28%"
    tax_rate_cap: float = 0.28  # same row
    terminal_value_max_share: float = 0.75  # "Terminal-value gate: under 75% of EV"
    leverage_max_operating: float = 3.5  # "Leverage gate: 3.5x net debt / EBITDA"
    leverage_max_utility: float = 4.5  # same row, utilities
    leverage_max_reit: float = 6.5  # same row, REITs

    # ---- SPEC.md, Quality gate (rules stated in the table, not the Parameters) ----
    coverage_min_operating: float = 3.0  # "Interest coverage above 3x"
    coverage_min_utility: float = 2.5  # utilities: "interest coverage above 2.5x"
    share_growth_max: float = 0.03  # "grew no faster than 3% a year over three years"
    share_growth_years: int = 3  # same row

    # ---- SPEC.md, Operating companies (rules stated in the text, not the table) ----
    tax_rate_years: int = 5  # "five-year median effective tax rate"
    capital_structure_years: int = 5  # "five-year average of book debt over ..."
    # C7: four of the five years must have book debt and market equity
    capital_structure_min_years: int = 4
    excess_cash_revenue_share: float = 0.02  # "Excess cash is cash above 2% of revenue"
    median_margin_years: int = 7  # "7-year median annual EBIT margin"
    margin_guard_low: float = 0.5  # "below 0.5x the 7-year median"
    margin_guard_high: float = 1.5  # "above 1.5x ... the 7-year median"
    sustainable_margin_cap_spread: float = 0.02  # "capped at the current margin plus 2 pp"
    sensitivity_wacc_step: float = 0.01  # "WACC one point higher and lower"
    sensitivity_terminal_growths: tuple[float, ...] = (0.02, 0.03)  # "at 2% and 3%"
    # Grid cells are not floored; each needs WACC > terminal growth + 0.5% (C5)
    sensitivity_min_spread: float = 0.005
    # Margin and ROIC stay at their starting values in years 1-2, then fade over 3-10 (C1)
    fade_hold_years: int = 2
    # "Energy, materials, semiconductors, and automobiles: 7-year median margin".
    # GICS names as in the Wikipedia constituents table.
    median_margin_sectors: frozenset[str] = frozenset({"Energy", "Materials"})
    # Semiconductors = GICS industry 453010 (both sub-industries, DATA.md C6);
    # automobiles = GICS industry 251020.
    median_margin_sub_industries: frozenset[str] = frozenset(
        {
            "Semiconductors",
            "Semiconductor Materials & Equipment",
            "Automobile Manufacturers",
            "Motorcycle Manufacturers",
        }
    )

    # SPEC.md, "Graham number"
    graham_multiplier: float = 22.5  # "square root(22.5 x normalized EPS x BVPS)"
    graham_eps_years: int = 10  # "in at least 8 of the last 10 fiscal years"
    graham_eps_positive_min: int = 8  # same line
    graham_intangibles_max_share: float = 0.5  # "under half of book equity"

    # SPEC.md, "Universe": routing by GICS code (screen/routing.py)
    excluded_tickers: frozenset[str] = frozenset({"BRK.A", "BRK.B"})  # "Exclude Berkshire"
    financials_sector_code: str = "40"  # "Financials | 40 | Justified price to book"
    utilities_sector_code: str = "55"  # "Utilities | 55 | Dividend discount ..."
    reit_industry_group_code: str = "6010"  # "REITs | 60": equity REITs only (C15)

    # SPEC.md, "Financials"
    financial_roe_years: int = 7  # "Normalized ROE is the 7-year median return on equity"
    financial_growth_cap: float = 0.025  # "g is the lesser of 2.5% and retention x ROE"

    # SPEC.md, "Utilities"
    utility_dividend_growth_years: int = 7  # "7-year median dividend growth"
    utility_growth_cap: float = 0.025  # "minimum(7-year median dividend growth, 2.5%)"
    utility_min_spread: float = 0.03  # "g ... at least 3 percentage points below Ke"
    utility_ddm_weight: float = 0.50  # "0.50 x DDM + 0.50 x P/E value"
    utility_pe_weight: float = 0.50  # same row

    # SPEC.md, "REITs"
    reit_ffo_years: int = 5  # "the 5-year average"
    reit_ffo_band: float = 0.20  # "latest ... within 20% of the 5-year average"

    # C30: a year-to-year share-count ratio beyond 10^2.5 (~316x) is a unit break
    share_unit_jump: float = 10**2.5
    share_unit_min_count: float = 1e6  # C30: a latest count under 1,000,000 doesn't set the scale

    # C28: row flags (informational; they change neither fair value nor gate)
    flag_share_change: float = 0.5  # diluted shares up or down more than 50% in one year
    flag_share_years: int = 10  # years checked: the longest window a rule uses (Graham)
    flag_fv_high: float = 3.0  # fair value above 3x the price
    flag_fv_low: float = 1 / 3  # fair value below one-third of the price

    # ---- DATA.md, "Backtest substitutions" (fv backtest only) ----
    backtest_forward_months: int = 12  # returns run 12 months from each as-of date
    backtest_dividend_months: int = 12  # B4: trailing dividends over the 12 months before
    # B7 / returns: a close older than this doesn't count; also the daily price and ^TNX
    # window handed to the pipeline (the live fetch's 14 days), so a covered name has a close
    backtest_stale_days: int = 14

    # ---- DATA.md substitutions ----
    revenue_cagr_years: int = 5  # S1: 5-year historical revenue CAGR fallback
    revenue_cagr_floor: float = 0.0  # S1: floored at 0%
    revenue_cagr_cap: float = 0.15  # S1: capped at 15%
    a_rated_spread: float = 0.01  # S2: A yield = ^TNX + 1.00%
    a_rated_yield: float | None = Field(default=None, gt=0)  # S2: --a-rated-yield override

    @property
    def wacc_floor(self) -> float:
        """SPEC.md: WACC is at least terminal growth + 4% (6.5%)."""
        return self.terminal_growth + self.wacc_floor_spread
