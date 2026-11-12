# Data sources

Maps every input in [SPEC.md](SPEC.md) to where it comes from. All sources are free.

| Source | Used for | Access |
|---|---|---|
| **SEC EDGAR company facts** | Annual history: 7-year medians, 10-year EPS, 5-year tax and capital structure | `https://data.sec.gov/api/xbrl/companyfacts/CIK##########.json`, one JSON per company |
| **yfinance** (via OpenBB `provider="yfinance"`, or yfinance directly) | Prices, beta inputs, trailing quarters, analyst estimates, dividends, Treasury yield | No key |
| **Wikipedia** "List of S&P 500 companies" | Constituents, GICS sector and sub-industry, CIK | No key |

Status key:

- **verified**: confirmed by the data spike of 2026-10-22 (11 tickers, see [tests/fixtures/README.md](../tests/fixtures/README.md)).
- **verified, with rule**: available, but only with a handling rule or a substitution (S1–S12) below.
- **partial**: available for some companies, with no rule yet for the rest.

## Input map

| Spec input | Used by | Source | Status |
|---|---|---|---|
| S&P 500 constituents, GICS sector / sub-industry, CIK | Universe, routing, peer sets | Wikipedia table: 503 rows, 11 sectors, 126 sub-industries, `CIK` column present | verified, with rule (CIK overrides) |
| GICS industry (middle level, for peer widening) | Peer sets | Not in the Wikipedia table. A static map checked in from the published MSCI/S&P GICS structure (`data/gics.py`) | verified, with rule (GICS map) |
| Latest close, share class | Price | yfinance daily history: the close of the last session **before the run date**. A session on the run date is skipped, because during market hours yfinance reports the live price there. Wikipedia symbols use `.` (`BRK.B`, `BF.B`); yfinance and SEC's ticker map use `-` | verified, with rule |
| 5-year monthly beta vs S&P 500 | Cost of equity | Compute from 60 monthly returns of ticker and `^GSPC` (yfinance gives 72 months for 6 years) | verified |
| 10-year Treasury yield | Cost of equity | yfinance `^TNX`, quoted in percent, so divide by 100; the last close before the run date (C25). Fail the run if the result is outside 0.5%–10% | verified |
| A-rated corporate bond yield | Cost of debt floor | `^TNX` yield + 1.00% fixed spread, or the `--a-rated-yield` override (S2) | verified |
| Annual revenue (10+ years) | 7-year medians, growth | EDGAR, 7 tags in priority order; 17–19 years for every mature sample company | verified, with rule (tag fallbacks) |
| Annual EBIT | Normalization, coverage | EDGAR `OperatingIncomeLoss`. **XOM never tags it; JNJ stopped after 2014** | verified, with S5 |
| Annual net income, pretax income, income tax | ROE, tax rate | EDGAR; 16–19 years | verified |
| Annual interest expense | Cost of debt, coverage gate | EDGAR. **AAPL stops after FY2023; CAT has none** (custom tag). yfinance has CAT for 4 years, AAPL only through FY2023 | verified, with S6 |
| Annual D&A | EBITDA | EDGAR. MSFT tags only `Depreciation` + `AmortizationOfIntangibleAssets` | verified, with rule (D&A from parts) |
| Annual book equity, debt, cash, goodwill, intangibles | ROE, invested capital, capital structure, Graham | EDGAR; 18–23 years of equity. JNJ and CAT tag equity only including NCI. Debt and cash: several overlapping tags, with a yfinance fallback | verified, with rule (equity incl. NCI), S10, S11 |
| Market equity history (for 5-year average capital structure) | WACC weights | yfinance year-end price × EDGAR shares | verified |
| 10 years of reported diluted EPS | Graham eligibility | EDGAR `EarningsPerShareDiluted`: 17–19 years for every mature sample company | verified |
| 7-year dividend per share history | Utility DDM growth | EDGAR `CommonStockDividendsPerShareDeclared` / `...CashPaid` (16–20 years); yfinance dividend history goes back to the 1960s for old payers | verified |
| Trailing four quarters | Latest revenue, TTM figures | yfinance quarterly income statement: 5–6 quarters. The latest four must be consecutive (first to last quarter end spans 250–300 days); otherwise there's no TTM figure and the latest fiscal year is used, as SPEC.md allows | verified |
| Non-recurring gains and charges | Normalized EBIT | yfinance `Special Income Charges` / `Total Unusual Items`. **Missing for AAPL and XOM** | verified, with S8 |
| Diluted shares, 3-year share growth | Per-share, quality gate | EDGAR `WeightedAverageNumberOfDilutedSharesOutstanding`. **XOM tags only basic shares after 2013** | verified, with S7 |
| Minority interests | EV → equity bridge | EDGAR `MinorityInterest`. Not tagged by companies that have none (AAPL, MSFT, NVDA, JPM) | verified, with S9 |
| Free cash flow | Quality gate (share dilution exception) | yfinance cash-flow statement `Free Cash Flow`, about 4 years | verified, with C17 |
| Interest income | Normalized EPS (net interest) | EDGAR interest-income tags, else yfinance `Interest Income` | verified, with S12 |
| Lease liabilities | EV → equity bridge | EDGAR `OperatingLeaseLiability`, 5–11 years (ASC 842 started in 2019); 0 when missing (S4) | verified |
| Unfunded pensions | EV → equity bridge | EDGAR net pension liability tags (see rules). Tagged by XOM, JNJ, DUK, JPM, CAT, KVUE; **not by KO**, which has plans; 0 when missing (S4) | verified, with S4 |
| Consensus revenue growth, years 1–2 | DCF horizon | yfinance `revenue_estimate` rows `0y` and `+1y`, present for all 11 tickers; 5-year CAGR fallback (S1) | verified |
| Next year's dividend per share | Utility DDM | yfinance `info["dividendRate"]`, present for all 11 tickers | verified |
| FFO per share, latest + 5-year average | REIT model | Synthetic FFO from EDGAR (S3). PLD tags gains on property sales only through 2018, so recent years use the `net income + D&A` form | verified, with S3 |

## EDGAR handling rules

- **User-Agent is required.** SEC rejects requests without a descriptive User-Agent that includes contact details. It comes from the `SEC_USER_AGENT` env var (e.g. `fair-value your@email`) and is never hard-coded.
- **Rate limit:** at most 10 requests per second. One company-facts file per company per run date, about 500 requests a run, all cached.
- **Ticker → CIK:** from the Wikipedia table, cross-checked with `https://www.sec.gov/files/company_tickers.json`, then a hand-kept **CIK override** table. Both sources can point at a new holding company whose filings have no history. Found so far: XOM → 2115436 (ExxonMobil Holdings Corp, 94 tags, no 10-K) while the history is under 34088 (Exxon Mobil Corp, still filing). Any company whose mapped CIK yields fewer than 3 annual years is flagged for review.
- **Annual values only** for history: facts from 10-K / 10-K/A / 10-KT filings. Duration items must span 350–380 days, which keeps 52/53-week years and drops quarterly comparatives. Instant items (balance sheet) are keyed by date.
- **Units:** pick `USD`, then `USD/shares`, then `shares`. Some tags carry more than one unit, and the first one listed isn't always the right one.
- **Restatements:** when several filings report the same fiscal year end, take the value from the most recent filing.
- **Tag fallbacks:** companies use different tags for the same concept, and change tags over time (KO: `SalesRevenueGoodsNet` until 2017, then `Revenues`). Each concept has an ordered tag list, and the first tag with a value for a given year wins. The lists live in `data/edgar_tags.py`, starting from `CONCEPTS` in `scripts/data_spike.py`, and the tag used is recorded per value.
- **D&A from parts:** when no combined D&A tag exists, D&A = `Depreciation` + `AmortizationOfIntangibleAssets` (MSFT).
- **Equity including NCI:** when only `StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest` is tagged (JNJ, CAT), book equity = that − `MinorityInterest`.
- **Pension liability:** `PensionAndOtherPostretirementDefinedBenefitPlansLiabilitiesNoncurrent`, then `DefinedBenefitPensionPlanLiabilitiesNoncurrent`, then `DefinedBenefitPlanFundedStatusOfPlan`. The funded status is negated and floored at 0: a negative funded status is an unfunded liability, and an overfunded plan (JPM: +$8.9B) counts as 0, because SPEC.md's bridge deducts *unfunded* pensions only. Most funded-status data is only in dimensional facts, which company facts leave out.
- **CIK review flags:** a company is flagged, not dropped, when SEC's ticker map is missing it, when the map and Wikipedia disagree on its CIK, or when its mapped CIK has fewer than 3 annual years of history.
- **Interest-bearing debt:** `LongTermDebt` already includes the current portion, and `DebtCurrent` includes current maturities and short-term borrowings, so the tags are combined by formula, never by adding everything that's tagged. See S10.
- **GICS map:** `data/gics.py` maps each sub-industry name, keyed exactly as Wikipedia writes it, to its 8-digit code, its 6-digit industry code and its sector. It comes from the GICS structure effective at the close of March 17, 2023 (MSCI workbook, retrieved 2026-10-23): 163 sub-industries in 74 industries, with discontinued rows and change markers removed. All 126 sub-industry strings in the 2026-10-22 constituents table match. A run calls `check_constituents` before anything else. If a constituent's sub-industry string is missing from the map, or the map's sector disagrees with Wikipedia's, the run stops and lists every offending string. Update the map from the current published structure, then rerun.
- **Fiscal years** are aligned by fiscal year end date, not calendar year (AAPL ends in September, MSFT in June, NVDA in late January).
- **History length:** XBRL data starts in 2007–2009 for the sample, which leaves 17–19 fiscal years. A recent IPO or spin-off with fewer years than a rule needs gets `no fair value` for that rule, with the reason recorded. KVUE has 4–5 years, which is enough for 3-year share growth and not for 7-year medians.
- **yfinance noise:** yfinance 1.7.0 emits pandas deprecation warnings on every call. They're harmless; silence them in the data module rather than letting them flood logs.
- **yfinance fiscal years:** yfinance labels annual columns by month end (JNJ `2025-12-31`), while EDGAR uses the actual period end (`2025-12-28`). Every yfinance annual value used with EDGAR data (S6 interest, S8 one-offs) is re-keyed to the EDGAR fiscal-year end within 14 days. A value with no matching year is dropped. Without this, S8 would silently miss JNJ's $5.9B 2025 gain.

## Data substitutions

Decided by the project owner. **Where a substitution conflicts with SPEC.md, the substitution wins.** Everything else in SPEC.md still applies. Every substitution used on a company is recorded in that company's output row by its ID (S1–S12).

Long history (7-year medians, 10-year EPS, 5-year averages) comes from EDGAR company facts, so the spec's history requirements stand as written.

### S1. Consensus horizon: two years, fade from year 3

yfinance gives consensus revenue for FY1 and FY2 only.

- Years 1–2: consensus revenue growth.
- Years 3–10: growth fades in a straight line from the year 2 growth to 2.5%, ending at 2.5% in year 10. Year 3 is the first fade step. This replaces the spec's "Years 1–3 consensus, fade over 4–10".
- **Fallback** when FY1 or FY2 consensus is missing: years 1–2 use the 5-year historical revenue CAGR (from EDGAR), floored at 0% and capped at 15%. Fading from year 3 is unchanged. This replaces `no fair value` for missing consensus.
- The EBIT margin and ROIC fades keep the spec's schedule.

### S2. A-rated bond yield = 10-year Treasury + 1.00%

- `A_yield = ^TNX / 100 + 0.01`. No FRED key.
- Optional override: `--a-rated-yield` on the CLI (or the same field in config) replaces the computed value for the whole run.
- The run records the `^TNX` quote, the spread, the A yield used, and whether it was overridden. With the override, results are reproducible only if the same value is passed again.

### S3. Synthetic NAREIT FFO

```
FFO           = GAAP net income + depreciation & amortization − gains on sale of real estate
FFO per share = FFO / diluted shares
```

- Computed per fiscal year from EDGAR, so the latest value and the 5-year average use the same formula.
- When gains on property sales aren't broken out, `FFO = net income + D&A`, and the row records that the gains adjustment was skipped.
- The spec's normalization (latest within 20% of the 5-year average, else the average) and the P/FFO peer multiple use this synthetic FFO for every REIT, including the peers, so the multiple and the target are measured the same way.

### S4. Missing pensions and leases = 0

- An unreported unfunded pension or lease liability counts as 0 in the EV → equity bridge.
- This never drops a company or produces `no fair value`.
- It also applies to companies that have pension plans but tag no consolidated liability (KO). The row records that S4 was applied. yfinance's "current" pension rows aren't used as a fallback: MSFT shows $14.9B there, which looks like accrued compensation, not a pension.

S5–S9 below were decided after the data spike of 2026-10-22 (proposals D1–D6). S10–S12 and the clarifications C1–C6 were decided on 2026-10-22, after the valuation layer was built; C7, C8 and the S10 lease strip on 2026-10-23, C9–C16 later that day, C17–C22 on 2026-10-24, C23 later that day, C24–C25 on 2026-10-24, and C26–C30 after the first live run.

### S5. EBIT when operating income isn't tagged

- When `OperatingIncomeLoss` has no value for a year, `EBIT = pretax income + interest expense` for that year, from EDGAR. XOM uses it for every year, JNJ from 2015 on.
- Where both exist, this proxy runs about 3–8% above reported operating income, because it includes non-operating items (KO: 28%, from bottler equity income). S8 removes the one-offs, and the 0.5×–1.5× median guard limits the rest.
- If interest expense is also missing, S6's implied interest is used, and the row records both substitutions.

### S6. Interest expense not reported

Order of sources:

1. EDGAR interest expense tags.
2. yfinance `Interest Expense` (covers CAT, whose interest is in a custom XBRL tag; 4 years).
3. **Implied interest** = A-rated yield (S2) × average interest-bearing debt (AAPL after FY2023).

Implied interest is used for both cost of debt (which then equals the A-yield floor) and the interest-coverage gate. It can overstate coverage for a junk-rated borrower that doesn't report interest; such companies almost always report it.

S6 is not used for financials. For a bank, yfinance's `Interest Expense` is deposit interest (JPM: $97.9B), and the financials model doesn't use interest anyway.

### S7. Diluted shares not tagged

- When `WeightedAverageNumberOfDilutedSharesOutstanding` has no value for a year, use `WeightedAverageNumberOfSharesOutstandingBasic`, recorded on the row. XOM tags only basic shares after 2013. Its basic count matches net income ÷ diluted EPS to within 0.05%.
- This undercounts by the dilution, about 1% at worst in the sample (NVDA). Backing out net income ÷ diluted EPS was rejected: EPS is rounded to the cent, so it missed by 2.5% for NVDA in 2023.

### S8. Removing non-recurring items depends on the EBIT base

yfinance's `Total Unusual Items` = `Special Income Charges` (restructuring, impairments, write-offs: inside operating income) + `Gain On Sale Of Security` (below operating income).

| EBIT base | Remove |
|---|---|
| Reported `OperatingIncomeLoss` | `Special Income Charges` only |
| Pretax + interest (S5) | `Total Unusual Items` |
| Rows missing from yfinance (AAPL; XOM) | Nothing |

- Example: removing `Total Unusual Items` from MSFT's operating income would cut it 3.7% for a $5.9B securities gain that was never in it.
- The amount removed is recorded. The spec's 0.5×–1.5× median guard still runs after this step.
- Energy, materials, semiconductors and automobiles use the 7-year median margin and never reach this step (XOM).

### S9. Minority interest not tagged

Order of sources:

1. EDGAR `MinorityInterest`.
2. `StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest − StockholdersEquity`, when both are tagged. This matched the tag exactly for XOM, KO, DUK and PLD.
3. 0 (an extension of S4). This is correct for AAPL, MSFT, NVDA, JPM and KVUE, which have none.

The source used is recorded on the row. JNJ tags equity only including NCI and has no `MinorityInterest` value, so it gets 0, and its small NCI stays in book equity.

### S10. Interest-bearing debt

The spike missed tag changes. XOM moved to `LongTermDebtAndCapitalLeaseObligations` after 2017, KO to the `...AndCapitalLeaseObligations` pair after 2023, and KVUE reports only `DebtLongtermAndShorttermCombinedAmount`. CAT tags no current maturities in us-gaap. For each balance-sheet date, in order:

1. The first complete EDGAR formula:
   - a total-debt tag (`DebtLongtermAndShorttermCombinedAmount`, `DebtAndCapitalLeaseObligations`);
   - long-term noncurrent + `DebtCurrent`;
   - `LongTermDebt` + short-term borrowings;
   - long-term noncurrent + current maturities + short-term borrowings.

   Short-term borrowings are `ShortTermBorrowings`, or else the sum of whichever of `CommercialPaper` and `OtherShortTermBorrowings` / `ShortTermBankLoansAndNotesPayable` are tagged.
2. A residual only where an aggregate tag is a documented superset of the known part and the residual is ≥ 0: `LongTermDebt + (DebtCurrent − current maturities)`.
3. Otherwise yfinance balance-sheet `Total Debt` (re-keyed to the EDGAR fiscal-year end), minus a positive `Capital Lease Obligations` row, replaces the **whole** balance. It is never added to a partial EDGAR sum. The amount removed is recorded on the row. yfinance's lease row holds finance leases, and for some companies (NVDA, AAPL before FY2024) operating leases too. Stripping it means the bridge deducts `OperatingLeaseLiability` only once. If `Capital Lease Obligations` exceeds `Total Debt`, that year has no yfinance value and falls through to step 4.
4. Otherwise, only when `LongTermDebt` itself is tagged, a missing short-term piece counts as 0, and the piece is named on the row. A noncurrent-only balance is not zero-filled. With no value from steps 1–4 there is no debt for that year. C7 decides whether the year can be dropped from the capital-structure window; missing debt at the latest or the prior year is `no fair value`.

Never compute `missing part = total − known part` from overlapping tags: finance leases would be counted twice. The formula used is recorded on each value.

### S11. Cash includes short-term investments

"Cash" in net debt, excess cash and the net-cash test means cash, cash equivalents and short-term marketable securities. In order:

1. EDGAR `CashCashEquivalentsAndShortTermInvestments`.
2. EDGAR cash and equivalents + `ShortTermInvestments` / `MarketableSecuritiesCurrent` / `AvailableForSaleSecuritiesDebtSecuritiesCurrent`.
3. yfinance `Cash Cash Equivalents And Short Term Investments`. NVDA FY2026 tags no current securities.
4. Cash and equivalents alone, with a note on the row.

### S12. Net interest in normalized EPS

- `net interest = interest expense − interest income`, signed. `after-tax net interest = net interest × (1 − tax rate)`, not floored at zero.
- Interest expense is the S6 series. Cost of debt and interest coverage stay on **gross** interest expense.
- Interest income comes from EDGAR (`InvestmentIncomeInterest`, `InterestIncomeOther`, `InvestmentIncomeInterestAndDividend`), or else yfinance `Interest Income`. If both are missing, it counts as 0 and the row says so. Not for financials.

## Clarifications of SPEC.md

Owner rulings where SPEC.md is ambiguous. Code cites them by ID.

- **C1. Margin and ROIC fade schedule.** The normalized EBIT margin and the starting ROIC are held flat in years 1–2. Both fade in a straight line over years 3–10, reaching the sustainable margin and `WACC + 1%` in year 10.
- **C2. "Current margin"** in the sustainable-margin cap is the latest reported fiscal EBIT margin after S8's one-off removal, on the same period basis as normalized EBIT. `sustainable margin = min(7-year median, current margin + 2 pp)`. It is computed for sector-rule companies too.
- **C3. Non-positive DCF.**
  - With normalized EBIT ≤ 0, the DCF leg is empty, not `no fair value`. When combining, a positive other leg becomes the fair value with status `disputed`.
  - With invested capital ≤ 0 and positive NOPAT, ROIC is `WACC + 1%` from year 1, so the reinvestment rate is growth / (WACC + 1%). Historical `(CapEx − D&A) / NOPAT` is not used.
- **C4. Consensus base.** Growth rates come from the consensus provider's own baseline (FY1 over its year-ago revenue). They are applied to the latest EDGAR fiscal-year revenue. A consensus dollar figure is never divided by an EDGAR figure.
- **C5. Sensitivity grid.** Cells are not clamped at the base-case WACC floor, so a company at the 6.5% floor still shows a distinct −1 pt column. A cell needs `WACC > terminal growth + 0.5%`; otherwise it is blank.
- **C6. Semiconductors** for the median-margin rule means GICS industry 453010: both Semiconductor Materials & Equipment and Semiconductors.
- **C7. Capital structure, 4 of 5.**
  - The debt-weight window is the five fiscal years ending on the latest fiscal year. It never reaches to a sixth year.
  - A year counts only when it has both book debt and market equity. The years that count are averaged, equal-weighted. Four or five is a result; three or fewer is `no fair value`. At most one year is dropped, and it is named on the row.
  - The latest year needs both: its book debt is what the bridge uses, and its market equity is what the debt weight uses.
  - Cost of debt needs debt at the latest year (t) and the prior year (t−1), but not market equity at t−1. If t−1 has debt but no market equity, cost of debt still runs and t−1 is only dropped from the average. Missing debt at t or t−1 is `no fair value`.
  - The five-year tax-rate median, the seven-year margin median and the ten-year EPS test stay as written, with no dropped years.
- **C8. Non-positive median margin.**
  - When the seven-year median EBIT margin is not positive, the 0.5×–1.5× guard is skipped. The latest fiscal margin after S8 is kept, and the skip is recorded.
  - Everywhere else, `sustainable margin = min(7-year median, current margin + 2 pp)`. When the normalized margin is positive and the median is not, the sustainable margin is 0. Years 1–2 hold the current margin, and the fade to 0 runs over years 3–10, so the terminal value is 0. The floor is recorded on the row.
- **C9. Graham with untagged intangibles.**
  - A Graham test that can't be evaluated from the data makes the company Graham-ineligible, with the reason recorded. This covers fewer than 10 consecutive years of reported EPS, untagged goodwill, and intangibles that can't be built. It is never `no fair value`.
  - Intangibles excluding goodwill come from `IntangibleAssetsNetExcludingGoodwill`, else finite-lived + indefinite-lived.
  - When finite-lived intangibles are tagged and indefinite-lived ones are not, the indefinite-lived part counts as 0, with a note (MSFT).
  - With neither goodwill nor intangibles tagged (AAPL, XOM), or only indefinite-lived trademarks (KO), the company is ineligible. Trademarks alone are only part of indefinite-lived intangibles.
- **C10. Multiples leg with no value.** When no peer has a usable multiple, or the EV/Sales margin band is empty, the multiples leg has no value and combines as not positive. With a positive DCF, the fair value is the DCF alone, status `disputed`. With no positive leg, the result is `no fair value`.
- **C11. EV/Sales peers.** The 5 pp EBIT-margin band is applied after the peer set is widened (sub-industry → industry → sector on the 5-name count). Widening doesn't run again when the band leaves fewer than 5 peers.
- **C12. Financials with no dividend tag.** When a financial has no dividend per share tagged for the latest fiscal year, that year's dividend counts as 0, and the zero is recorded on the row. Retention is then 100%, and g is the lesser of 2.5% and normalized ROE. This applies only to the financials payout. A utility with no dividend still has no dividend-discount value.
- **C13. Financials with non-positive EPS.** A financial whose latest diluted EPS is zero or below is `no fair value`. Retention depends on dividends ÷ EPS, which doesn't exist when EPS isn't positive, and this model has no second leg.
- **C14. Utilities without seven dividend-growth rates.** A utility whose history can't produce seven annual dividend-growth rates has an empty dividend leg, not `no fair value`. This covers a short history, a gap, and a zero year such as PG&E's suspension. The window is not shortened, and growth is not computed across a zero. A positive sector P/E value is then the fair value, status `disputed`, the same way a utility with no dividend is handled. If the P/E value is also missing, the name is `no fair value`.
- **C15. Real Estate routing.**
  - The REIT model covers equity REITs only: GICS industry group 6010.
  - Real Estate Management & Development (industry group 6020; CBRE, CoStar) uses the operating model, and these companies are not REIT peers. With only two such names, their operating peer sets widen to the Real Estate sector under the ordinary peer rule.
  - Mortgage REITs (40204010) stay in Financials.
- **C16. REIT peer multiple.** A peer's trailing P/FFO is its current price divided by its synthetic normalized FFO per share, the same measure the target's value is applied to. A peer whose normalized FFO isn't positive stays out of the median.
- **C17. Free cash flow per share** (quality gate, share dilution) is yfinance `Free Cash Flow` (re-keyed to the EDGAR fiscal-year end) divided by diluted shares. If either endpoint of the three-year window is missing or not positive, dilution above 3% a year fails the check.
- **C18. Interest coverage** uses the latest fiscal year's EBIT (S5 where needed), not normalized EBIT. Interest expense is gross (S6, S12).
- **C19. REIT leverage EBITDA** is the latest fiscal year's EBIT plus depreciation and amortization.
- **C20. Financial normalized earnings** (quality gate) are normalized return on equity times the latest book equity.
- **C21. Gate readings.**
  - Leverage fails when EBITDA is not positive and there is net debt; a net-cash company passes.
  - Coverage passes when there is no interest expense.
  - In the share test, "that fast" means 3% a year.
  - The terminal-value check does not apply to utilities. An operating company without a terminal-value share (no DCF, or EV not positive) fails it.
- **C22. Single-leg edges.**
  - A justified price to book that is not positive is `no fair value`.
  - A utility whose dividend growth is not 3 points below its cost of equity gets an empty dividend leg; growth isn't lowered to fit.
  - Financial return on equity uses year-end book equity.
- **C23. Short share history.** When the diluted share history can't give the three-year growth rate (fewer than 4 consecutive fiscal years, no latest year, or a non-positive starting count), the dilution check fails, with the reason on the row. The fair value stands; the name just can't pass the quality gate.
- **C24. Share splits.** Every EDGAR value records the filing date of the 10-K it came from. yfinance prices are split-adjusted, but a share count last filed before a split is not, so each diluted share count is multiplied by the split ratios (yfinance split history) dated after its filing date and up to the run date. A reverse split divides. The adjusted counts feed everything that uses shares: market equity, per-share values, share growth, FFO and FCF per share. Each adjusted year is noted on the row. Per-share EDGAR series (EPS, dividends per share) are not rescaled.
- **C25. ^TNX date.** The 10-year Treasury yield is the last ^TNX close before the run date, the same rule as stock prices. A row on the run date can be a live intraday quote.
- **C26. Revenue tags.** The tag order stays. In one year, a revenue value of zero or less doesn't count, and the next tag fills that year (ETN, VRT). A positive value below that year's operating income loses to a later, larger tag (GIS tagged a ~$2B partial `Revenues` beside ~$19B total). Each skip is recorded on the row. If every tag is non-positive, the year stays missing.
- **C27. EV/Sales peers.** The margin band still doesn't widen again (C11), and the EV/Sales leg needs two peers inside it. With one peer the leg has no value, so a company with normalized EBIT ≤ 0 and an empty DCF leg (C3) has no fair value (Boeing, whose band held only Axon). The detail names the peers that entered the median.
- **C28. Data flags.** Every row carries flags, which change neither the fair value nor the gate:
  - EBIT above the revenue it is divided by;
  - a revenue year still zero or negative after C26;
  - diluted shares up or down more than 50% in one year, after the split adjustment (C24), over the last 10 fiscal years;
  - fair value above 3× the price, or below one-third of it.
- **C29. Run of 2026-10-24.** The owner checked the thirteen undervalued names against their 10-K inputs, and they stand. Weyerhaeuser's $40.15 uses the five-year FFO average, because its latest FFO per share ($1.15) is outside the 20% band.
- **C30. Share counts in the wrong unit.** Some 10-Ks tag diluted shares in thousands or millions, or 1,000× too large (EG, BRO, COP, DLR, GRMN, HST, PCAR, WRB, MCD, SHW, NTRS). On the raw EDGAR counts, before C24, the series breaks wherever one year differs from the year before by more than 10^2.5 (about 316×); each break is rounded to the nearest power of 1,000. The scale is the latest year's, unless the latest count is under 1,000,000 shares: then the latest year at or above it sets the scale (McDonald's 716 is multiplied by 1,000,000 onto the 2020 count of 750.1 million). Every run on the other side of a break is multiplied when it is small and divided when it is large (Sherwin-Williams 2007 ÷ 1,000, Northern Trust 2008 ÷ 1,000,000); the year is kept, with a note per year. Real corporate events (IPOs, mergers) stay well below the break. If no year reaches 1,000,000 shares, the counts stay as reported: a too-small count can't be told from a too-big one, and the C28 share flag still shows the jump.

## Backtest substitutions

These apply only to `fv backtest`, never to the live `fv run`. They were chosen on 2026-11-09, and the owner made them final for the v1 baseline on 2026-11-11 (the 39-date run of data snapshot 2026-11-09). The backtest runs the live screen (same SPEC.md rules, S1–S12, C1–C30) as of each quarter-end from 2016-03-31 to 2025-12-31. Each as-of date D sees only:

- EDGAR 10-K facts filed on or before D (latest filing wins among those);
- prices, ^TNX and ^GSPC closes before D;
- the 60 months of beta returns before D's month.

Each code below is recorded on the rows it touches.

- **B1. No consensus.** yfinance keeps only today's analyst estimates, so S1's fallback applies at every date: the 5-year historical revenue CAGR, floored at 0% and capped at 15%, for both forecast years. *(Operating rows.)*
- **B2. No trailing quarters.** yfinance keeps only the last few quarters, so the normalized-EPS revenue is the latest fiscal year filed before D, not the trailing four quarters. *(Operating rows, and utility rows, whose P/E leg uses the same normalized EPS.)*
- **B3. No yfinance statement fallbacks.** yfinance statements cover about four current years and carry no filing date, so they are left out at every date (owner ruling for v1: every date relies on point-in-time EDGAR data only, with no 2021–2025 recency bias). The affected steps:
  - S6's second source of interest expense (S6's implied interest still applies);
  - S8's one-off items (nothing is removed);
  - S10's yfinance `Total Debt` step (an incomplete EDGAR debt balance gives no fair value);
  - S11's yfinance cash;
  - S12's yfinance interest income (S12's zero applies);
  - C17's free cash flow (a name diluting more than 3% a year fails the dilution check).
  
  *(Operating, REIT and utility rows.)*
- **B4. Trailing dividends.** The utility DDM's next-year dividend is the sum of yfinance dividends (by ex-date) in the 12 calendar months before D, in place of yfinance's current indicated `dividendRate`. *(Utility rows.)*
- **B5. GICS.** A continuing member uses today's GICS classification at every date, since no point-in-time GICS source exists. The owner kept this for v1. Known effect: names that GICS reclassified in 2023 are routed by today's sector at earlier dates (Fiserv and other payment processors, IT before 2023, are valued as financials). A removed member uses the GICS strings and CIK in the latest quarter-end Wikipedia revision of the constituents list taken while it was still a member. *(Every row; the source is noted.)*
- **B6. Split basis.** yfinance prices and dividends are split-adjusted to today, while C24 scales share counts only for splits up to D. So prices and dividends before D are multiplied by the split ratios after D, which puts them on D's share basis. Total returns use adjusted-close ratios, which this doesn't change. *(Rows with a split after D.)*
- **B7. Membership and coverage.** Members at D are today's S&P 500 list with every change in Wikipedia's "Historical components of the S&P 500" changes table dated after D undone. A change dated D already applies. A ticker that leaves the index after D is a removed member at D even when today's list holds it again, since today's holder may be a different company under a recycled ticker (DD was E.I. du Pont, CIK 30554, until 2017; DOW was Dow Chemical until 2019). A member is covered when:
  - yfinance has a close in the 14 days before D;
  - for a removed member, also: a CIK in the B5 revision, that same CIK on the ticker in SEC's current ticker map (so the ticker's price history is the same company's, not a later holder of a recycled ticker), and GICS strings in the 2023 map with a matching sector.

  The CIK overrides and the CIK review flags of "Ticker -> CIK" apply as in the live run, against the facts filed by D. Every other member is a coverage gap, counted and listed per date with the reason (the report, `gaps.csv`). Gaps are not screened. Companies that were acquired or delisted have no yfinance prices, so the covered universe is survivorship-biased. The owner chose this ("Survivors only, report gap") and kept the CIK and 2023 GICS map conditions for v1. Known v1 limitation: a removed member whose ticker was later renamed is a gap even when SEC maps the new ticker to the same CIK (LB, now BBWI; also "not in any revision while a member" for renames the revisions don't show).

Returns: each covered name's total return (yfinance adjusted close) runs from the last close before D to the last close before D + 12 months. If either close is more than 14 days before its date, the name has no return; the report counts picks without one. The picks are D's undervalued rows, equal-weighted. They are compared with (owner ruling for v1: ^SP500TR is the primary benchmark, ^GSPC is shown for reference):

- ^SP500TR (total return, the benchmark);
- ^GSPC (price only, shown);
- the equal-weighted covered universe at D (all covered members, including those with no fair value and BRK.B; for a model, those routed to it). The owner kept this definition for v1.

A date whose 12-month window hasn't ended is shown as partial, to the last price date before the data date, and left out of the averages. Wikipedia revisions are fetched for every quarter-end up to the data date, so a date's coverage doesn't depend on the run's `--start` and `--end`.

## Caching and keys

- Raw provider responses go to `data/raw/<source>/<run date>/`. `data/` is gitignored. EDGAR is cached as the original JSON. yfinance is cached as CSV plus `info.json`, in the same layout as `tests/fixtures/yfinance`, so the run cache and the tests share one loader.
- A run date fixes the snapshot, so a re-run on the same date never refetches.
- Price windows are anchored to the run date (6 years of monthly closes, 14 days of daily closes up to the run date), so a past `--date` still finds the closes before it (C25). Statements, estimates and `info` are always the current ones, so a past run date is not a full point-in-time replay.
- The backtest caches under `data/raw/backtest/<data date>/`: Wikipedia tables and revisions, full daily price histories, and EDGAR company facts slimmed to the tags in `edgar_tags.CONCEPTS` (10-K records only). Wikipedia gets a generic User-Agent with no contact address.
- A cached ticker without `splits.csv` (cached before C24) gets its split history fetched once; the rest of the cache isn't refetched.
- Keys and contact details (`SEC_USER_AGENT`, later FMP) live in environment variables or `~/.openbb_platform/user_settings.json`. Never in the repo.
