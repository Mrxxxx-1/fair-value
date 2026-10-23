# Data sources

Maps every input in [SPEC.md](SPEC.md) to where it comes from. All sources are free.

| Source | Used for | Access |
|---|---|---|
| **SEC EDGAR company facts** | Annual history: 7-year medians, 10-year EPS, 5-year tax and capital structure | `https://data.sec.gov/api/xbrl/companyfacts/CIK##########.json`, one JSON per company |
| **yfinance** (via OpenBB `provider="yfinance"`, or yfinance directly) | Prices, beta inputs, trailing quarters, analyst estimates, dividends, Treasury yield | No key |
| **Wikipedia** "List of S&P 500 companies" | Constituents, GICS sector and sub-industry, CIK | No key |

Status key:

- **verified**: confirmed by the data spike of 2026-10-22 (11 tickers, see [tests/fixtures/README.md](../tests/fixtures/README.md)).
- **verified, with rule**: available, but only with a handling rule or a substitution (S1–S9) below.
- **partial**: available for some companies, with no rule yet for the rest.

## Input map

| Spec input | Used by | Source | Status |
|---|---|---|---|
| S&P 500 constituents, GICS sector / sub-industry, CIK | Universe, routing, peer sets | Wikipedia table: 503 rows, 11 sectors, 126 sub-industries, `CIK` column present | verified, with rule (CIK overrides) |
| GICS industry (middle level, for peer widening) | Peer sets | Not in the Wikipedia table; derive from a GICS sub-industry → industry map | partial |
| Latest close, share class | Price | yfinance daily history: the close of the last session **before the run date**. A session on the run date is skipped, because during market hours yfinance reports the live price there. Wikipedia symbols use `.` (`BRK.B`, `BF.B`); yfinance and SEC's ticker map use `-` | verified, with rule |
| 5-year monthly beta vs S&P 500 | Cost of equity | Compute from 60 monthly returns of ticker and `^GSPC` (yfinance gives 72 months for 6 years) | verified |
| 10-year Treasury yield | Cost of equity | yfinance `^TNX`, quoted in percent (4.953 on 2026-10-22 = 4.953%), so divide by 100. Fail the run if the result is outside 0.5%–10% | verified |
| A-rated corporate bond yield | Cost of debt floor | `^TNX` yield + 1.00% fixed spread, or the `--a-rated-yield` override (S2) | verified |
| Annual revenue (10+ years) | 7-year medians, growth | EDGAR, 7 tags in priority order; 17–19 years for every mature sample company | verified, with rule (tag fallbacks) |
| Annual EBIT | Normalization, coverage | EDGAR `OperatingIncomeLoss`. **XOM never tags it; JNJ stopped after 2014** | verified, with S5 |
| Annual net income, pretax income, income tax | ROE, tax rate | EDGAR; 16–19 years | verified |
| Annual interest expense | Cost of debt, coverage gate | EDGAR. **AAPL stops after FY2023; CAT has none** (custom tag). yfinance has CAT for 4 years, AAPL only through FY2023 | verified, with S6 |
| Annual D&A | EBITDA | EDGAR. MSFT tags only `Depreciation` + `AmortizationOfIntangibleAssets` | verified, with rule (D&A from parts) |
| Annual book equity, debt, cash, goodwill, intangibles | ROE, invested capital, capital structure, Graham | EDGAR; 18–23 years of equity. JNJ and CAT tag equity only including NCI | verified, with rule (equity incl. NCI) |
| Market equity history (for 5-year average capital structure) | WACC weights | yfinance year-end price × EDGAR shares | verified |
| 10 years of reported diluted EPS | Graham eligibility | EDGAR `EarningsPerShareDiluted`: 17–19 years for every mature sample company | verified |
| 7-year dividend per share history | Utility DDM growth | EDGAR `CommonStockDividendsPerShareDeclared` / `...CashPaid` (16–20 years); yfinance dividend history goes back to the 1960s for old payers | verified |
| Trailing four quarters | Latest revenue, TTM figures | yfinance quarterly income statement: 5–6 quarters. The latest four must be consecutive (first to last quarter end spans 250–300 days); otherwise there's no TTM figure and the latest fiscal year is used, as SPEC.md allows | verified |
| Non-recurring gains and charges | Normalized EBIT | yfinance `Special Income Charges` / `Total Unusual Items`. **Missing for AAPL and XOM** | verified, with S8 |
| Diluted shares, 3-year share growth | Per-share, quality gate | EDGAR `WeightedAverageNumberOfDilutedSharesOutstanding`. **XOM tags only basic shares after 2013** | verified, with S7 |
| Minority interests | EV → equity bridge | EDGAR `MinorityInterest`. Not tagged by companies that have none (AAPL, MSFT, NVDA, JPM) | verified, with S9 |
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
- **Interest-bearing debt (for the valuation layer):** `LongTermDebt` often already includes the current portion, so don't add `LongTermDebtCurrent` on top of it. Settle the debt formula, and test it on the fixtures, when the bridge is built.
- **Fiscal years** are aligned by fiscal year end date, not calendar year (AAPL ends in September, MSFT in June, NVDA in late January).
- **History length:** XBRL data starts in 2007–2009 for the sample, which leaves 17–19 fiscal years. A recent IPO or spin-off with fewer years than a rule needs gets `no fair value` for that rule, with the reason recorded. KVUE has 4–5 years, which is enough for 3-year share growth and not for 7-year medians.
- **yfinance noise:** yfinance 1.7.0 emits pandas deprecation warnings on every call. They're harmless; silence them in the data module rather than letting them flood logs.
- **yfinance fiscal years:** yfinance labels annual columns by month end (JNJ `2025-12-31`), while EDGAR uses the actual period end (`2025-12-28`). Every yfinance annual value used with EDGAR data (S6 interest, S8 one-offs) is re-keyed to the EDGAR fiscal-year end within 14 days. A value with no matching year is dropped. Without this, S8 would silently miss JNJ's $5.9B 2025 gain.

## Data substitutions

Decided by the project owner. **Where a substitution conflicts with SPEC.md, the substitution wins.** Everything else in SPEC.md still applies. Every substitution used on a company is recorded in that company's output row by its ID (S1–S9).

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

S5–S9 below were decided after the data spike of 2026-10-22 (proposals D1–D6).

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

## Caching and keys

- Raw provider responses go to `data/raw/<source>/<run date>/`. `data/` is gitignored. EDGAR is cached as the original JSON. yfinance is cached as CSV plus `info.json`, in the same layout as `tests/fixtures/yfinance`, so the run cache and the tests share one loader.
- A run date fixes the snapshot, so a re-run on the same date never refetches.
- Keys and contact details (`SEC_USER_AGENT`, later FMP) live in environment variables or `~/.openbb_platform/user_settings.json`. Never in the repo.
