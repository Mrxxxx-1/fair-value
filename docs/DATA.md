# Data sources

Maps every input in [SPEC.md](SPEC.md) to where it comes from. All sources are free.

| Source | Used for | Access |
|---|---|---|
| **SEC EDGAR company facts** | Annual history: 7-year medians, 10-year EPS, 5-year tax and capital structure | `https://data.sec.gov/api/xbrl/companyfacts/CIK##########.json`, one JSON per company |
| **yfinance** (via OpenBB `provider="yfinance"`, or yfinance directly) | Prices, beta inputs, trailing quarters, analyst estimates, dividends, Treasury yield | No key |
| **Wikipedia** "List of S&P 500 companies" | Constituents, GICS sector and sub-industry, CIK | No key |

Status key:

- **ok**: expected to be available.
- **partial**: available, with less detail than the spec asks for.
- **gap**: not available from these sources. Needs a decision (see Open decisions).

"Expected" means it hasn't been verified yet. The first build step is a data spike over ~10 tickers (including one financial, one utility and one REIT) that confirms each row and updates this table.

## Input map

| Spec input | Used by | Source | Status |
|---|---|---|---|
| S&P 500 constituents, GICS sector / sub-industry, CIK | Universe, routing, peer sets | Wikipedia table, cached per run | ok |
| GICS industry (middle level, for peer widening) | Peer sets | Not in the Wikipedia table; derive from a GICS sub-industry → industry map | partial |
| Latest close, share class | Price | yfinance price history | ok |
| 5-year monthly beta vs S&P 500 | Cost of equity | Compute from 60 monthly returns of ticker and `^GSPC` (yfinance) | ok |
| 10-year Treasury yield | Cost of equity | yfinance `^TNX`, quoted in percent (4.25 = 4.25%), so divide by 100. Fail the run if the result is outside 0.5%–10%, which catches a change in quote scale | ok |
| A-rated corporate bond yield | Cost of debt floor | `^TNX` yield + 1.00% fixed spread, or the `--a-rated-yield` override (S2) | ok |
| Annual revenue, EBIT, net income, tax, interest, D&A (10+ years) | 7-year medians, 5-year tax rate | EDGAR company facts | ok |
| Annual book equity, debt, cash, goodwill, intangibles | ROE, invested capital, capital structure, Graham | EDGAR company facts | ok |
| Market equity history (for 5-year average capital structure) | WACC weights | yfinance year-end price × EDGAR shares outstanding | ok |
| 10 years of reported diluted EPS | Graham eligibility | EDGAR `EarningsPerShareDiluted` | ok |
| 7-year dividend per share history | Utility DDM growth | EDGAR `CommonStockDividendsPerShareDeclared`, falling back to yfinance dividend history | ok |
| Trailing four quarters | Latest revenue, TTM figures | yfinance quarterly financials (EDGAR quarterly facts as a cross-check) | ok |
| Non-recurring gains and charges | Normalized EBIT | yfinance `Total Unusual Items` / `Special Income Charges`. Not consistently tagged in XBRL | partial |
| Diluted shares, 3-year share growth | Per-share, quality gate | EDGAR `WeightedAverageNumberOfDilutedSharesOutstanding` | ok |
| Minority interests | EV → equity bridge | EDGAR `MinorityInterest` | ok |
| Lease liabilities | EV → equity bridge | EDGAR `OperatingLeaseLiability`; 0 when missing (S4) | ok |
| Unfunded pensions | EV → equity bridge | EDGAR `DefinedBenefitPlanFundedStatusOfPlan` (negative = unfunded); 0 when missing (S4) | ok |
| Consensus revenue growth, years 1–2 | DCF horizon | yfinance analyst revenue estimates (current and next fiscal year); 5-year CAGR fallback (S1) | ok |
| Next year's dividend per share | Utility DDM | yfinance forward dividend | ok |
| FFO per share, latest + 5-year average | REIT model | Synthetic FFO from EDGAR line items (S3) | ok |

## EDGAR handling rules

- **User-Agent is required.** SEC rejects requests without a descriptive User-Agent that includes contact details. It comes from the `SEC_USER_AGENT` env var (e.g. `fair-value your@email`) and is never hard-coded.
- **Rate limit:** at most 10 requests per second. One company-facts file per company per run date, about 500 requests a run, all cached.
- **Ticker → CIK:** from the Wikipedia table, cross-checked with `https://www.sec.gov/files/company_tickers.json`.
- **Annual values only** for history: facts with `form` 10-K (or 10-K/A) and `fp` = `FY`, with a duration of about one year.
- **Restatements:** when several filings report the same fiscal year, take the value from the most recent filing.
- **Tag fallbacks:** companies use different tags for the same concept. Each concept has an ordered list of tags, and the first tag present for a given year wins. For example, revenue is `Revenues`, then `RevenueFromContractWithCustomerExcludingAssessedTax`, then `SalesRevenueNet`. The lists live in one module (`data/edgar_tags.py`), and the tag used is recorded per value.
- **Fiscal years** are aligned by fiscal year end date, not calendar year.
- **History length:** XBRL data starts around 2009–2011, which leaves 10+ fiscal years for every name that has filed since then. A recent IPO or spin-off with fewer years than a rule needs gets `no fair value` for that rule, with the reason recorded.

## Data substitutions

Decided by the project owner. **Where a substitution conflicts with SPEC.md, the substitution wins.** Everything else in SPEC.md still applies. Every substitution used on a company is recorded in that company's output row by its ID (S1–S4).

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

## Caching and keys

- Raw provider responses go to `data/raw/<source>/<run date>/` (EDGAR as the original JSON, yfinance as Parquet). `data/` is gitignored.
- A run date fixes the snapshot, so a re-run on the same date never refetches.
- Keys and contact details (`SEC_USER_AGENT`, later FMP) live in environment variables or `~/.openbb_platform/user_settings.json`. Never in the repo.
