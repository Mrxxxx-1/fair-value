# S&P 500 Fair Value Screen

A deterministic screen that assigns every eligible S&P 500 company a fair value per share, then lists the names trading at least 25% below that value.

The screen produces a fair value, a pass/fail flag and, for each passing name, a buy range and a sell range. It does not size positions or place trades.

## Undervalued

```
discount = (fair value − price) / fair value
```

A stock is undervalued when `discount ≥ 25%`: the latest close is at most 75% of fair value.

The 25% threshold is applied after fair value is computed. It is not a second haircut inside the model. Conservatism sits in the assumptions: normalized earnings, an ROIC fade, and a 2.5% terminal growth cap.

Price is the latest regular-session close of the S&P 500 share class. Per-share figures use diluted shares.

## Universe

Include current S&P 500 constituents. Drop a name from the ranked list, and report it as `no fair value`, when any required input is missing.

Exclude Berkshire Hathaway (`BRK.A`, `BRK.B`). Its value is a portfolio of businesses and securities, and the operating-company model does not describe it.

Route each remaining company by GICS:

| Group | GICS | Fair-value model |
|---|---|---|
| Operating company | All sectors except those below | DCF + sector multiples, Graham when eligible |
| Financials | 40 | Justified price to book |
| Utilities | 55 | Dividend discount, cross-checked with sector P/E |
| REITs | 60 | Sector price to FFO |

## Operating companies

### Free cash flow to the firm

Fair value from this leg is the equity value per share of a base-case three-stage FCFF model, discounted at WACC.

```
NOPAT        = EBIT × (1 − tax rate)
reinvestment = revenue growth × (invested capital / revenue)
FCFF         = NOPAT − reinvestment
```

Invested capital is book equity plus interest-bearing debt minus excess cash. Excess cash is cash above 2% of revenue. Revenue growth in the reinvestment line is next year's growth.

**Horizon**

- Years 1–3: consensus revenue growth.
- Years 4–10: growth fades in a straight line to 2.5%.
- Starting EBIT margin is the normalized margin below. It fades in a straight line to a sustainable margin equal to the 7-year median margin, capped at the current margin plus 2 percentage points.
- ROIC fades in a straight line to `WACC + 1%`.
- From year 10 on, reinvestment equals `2.5% / mature ROIC`.
- Terminal value at the end of year 10 equals `FCFF in year 11 / (WACC − 2.5%)`.

**Discount rate**

```
cost of equity = 10-year Treasury yield + adjusted beta × 5%
WACC           = cost of equity × E/V + after-tax cost of debt × D/V
```

- Adjusted beta is `0.67 × raw beta + 0.33`. Raw beta is five-year monthly beta versus the S&P 500.
- Capital structure is the five-year average of book debt over (book debt + market equity). A net-cash company gets a debt weight of zero.
- Cost of debt is interest expense divided by average interest-bearing debt, and at least the current yield on A-rated corporate bonds.
- Tax rate in WACC and in NOPAT is the five-year median effective tax rate, floored at 15% and capped at 28%.

WACC used in the model is at least `terminal growth + 4%`. With terminal growth fixed at 2.5%, the floor is 6.5%.

Equity value is enterprise value minus net debt, leases, unfunded pensions, and minority interests. Divide by diluted shares.

Only this base case enters fair value. A sensitivity grid (WACC one point higher and lower, terminal growth at 2% and 3%) is stored beside the result and does not change the screen.

### Sector multiples

Build a peer set of other S&P 500 names in the same GICS sub-industry, excluding the company itself. If the set has fewer than five names, widen to the industry, then to the sector.

On each peer, compute trailing P/E and trailing EV/EBITDA from normalized earnings. The peer statistic is the median. Apply those medians to the company's own normalized diluted EPS and normalized EBITDA.

EV/Sales is used only when normalized EBIT is zero or negative. In that case it replaces EV/EBITDA, peers are restricted to companies with EBIT margins within 5 percentage points of the target, and the multiples leg is the EV/Sales result alone.

Convert enterprise value to equity value with the same bridge as the DCF. The multiples value is the median of the applicable per-share results.

### Normalized earnings

Normalized EBIT margin depends on the business:

- Energy, materials, semiconductors, and automobiles: 7-year median annual EBIT margin.
- Every other operating company: latest fiscal EBIT margin after removing non-recurring gains and charges. If that margin is above 1.5× or below 0.5× the 7-year median, use the 7-year median instead.

```
normalized EBIT   = normalized EBIT margin × latest revenue
normalized EBITDA = normalized EBIT + latest depreciation and amortization
normalized EPS    = (normalized EBIT × (1 − tax rate) − after-tax net interest) / diluted shares
```

Latest revenue is trailing four quarters when reported, otherwise the latest fiscal year.

### Graham number

```
Graham number = square root(22.5 × normalized EPS × book value per share)
```

Graham is eligible only when all of the following hold:

- Normalized EPS is positive.
- Book value per share is positive.
- Reported EPS was positive in at least 8 of the last 10 fiscal years.
- Goodwill and acquired intangibles are under half of book equity.

### Combining the legs

Let `gap = max(DCF, multiples) / min(DCF, multiples) − 1`.

| Condition | Fair value |
|---|---|
| Both legs positive and gap ≤ 25%, Graham eligible | `0.60 × DCF + 0.25 × multiples + 0.15 × Graham` |
| Both legs positive and gap ≤ 25%, Graham not eligible | `0.60 × DCF + 0.40 × multiples` |
| Gap > 25%, or either leg is not positive | The lower positive leg, status `disputed` |

A disputed fair value is still a fair value. Graham stays in its own column and stays out of the blend whenever the two primary legs disagree.

## Financials

```
justified P/B = (normalized ROE − g) / (cost of equity − g)
fair value    = justified P/B × book value per share
```

Normalized ROE is the 7-year median return on equity. Growth `g` is the lesser of 2.5% and the product of the retention ratio and normalized ROE. Cost of equity uses the same formula as operating companies.

This leg requires cost of equity greater than `g`, normalized ROE positive, and book value per share positive. Otherwise the name is `no fair value`.

## Utilities

Dividend-discount value:

```
g        = minimum(7-year median dividend growth, 2.5%)
DDM      = next year's dividend per share / (cost of equity − g)
```

`g` must sit at least 3 percentage points below the cost of equity. A utility with no dividend has no DDM value.

Multiples value is the sector-median trailing P/E on the utility's normalized EPS, using the operating-company normalization rule.

| Condition | Fair value |
|---|---|
| Both values positive and within 25% | `0.50 × DDM + 0.50 × P/E value` |
| Otherwise | The lower positive value, status `disputed` |

## REITs

```
fair value = sector median trailing P/FFO × normalized FFO per share
```

Normalized FFO per share is the latest reported FFO per share when it sits within 20% of the 5-year average. Otherwise it is the 5-year average. The peer set is other S&P 500 REITs.

## Quality gate

A name can be tagged undervalued only when every applicable row passes.

| Group | Requirements |
|---|---|
| Operating company | Normalized EBIT positive. Net debt / normalized EBITDA under 3.5×. Interest coverage above 3×. Terminal value under 75% of enterprise value. Diluted share count grew no faster than 3% a year over three years, unless free cash flow per share grew at least that fast. |
| Utility | Same as operating, except net debt / normalized EBITDA under 4.5× and interest coverage above 2.5×. |
| REIT | Normalized FFO positive. Net debt / EBITDA under 6.5×. |
| Financial | Normalized earnings positive. Book value per share positive. |

Net debt is interest-bearing debt minus cash. Interest coverage is EBIT divided by interest expense.

## Screen rule

Tag the company undervalued when all three are true:

1. Fair value is defined.
2. Discount is at least 25%.
3. The quality gate passes.

Sort passing names by discount, largest first.

## Output

One row per constituent:

| Column | Meaning |
|---|---|
| Ticker | S&P 500 share class |
| Sector | GICS sector |
| Model | Operating, financial, utility, or REIT |
| Price | Latest close |
| DCF value | Base-case fair value per share, when the model uses one |
| Multiples value | Peer-median value per share, when the model uses one |
| Graham number | Blank when not eligible |
| Fair value | Combined value per share |
| Discount | `(fair value − price) / fair value` |
| Status | `ok`, `disputed`, or `no fair value` |
| Quality gate | Pass or fail, with the failed test named |
| Undervalued | Yes when the screen rule passes |
| Buy range | Price range per share; blank unless undervalued |
| Sell range | Price range per share; blank unless undervalued |

## High conviction

Mark a passing operating company high conviction when all of the following hold:

- Status is `ok`.
- Price is at least 25% below the DCF value.
- Price is at least 25% below the multiples value.
- Where a Graham number exists, price is also below that number.

The same idea applies to utilities: 25% below the DDM value and 25% below the P/E value, status `ok`. Financials and REITs have one leg, so high conviction means status `ok`, the quality gate passes, and the discount is at least 25%.

## Price ranges

Every undervalued name gets a buy range and a sell range, in price per share. Both are read off the fair value and the legs behind it; they add no new parameter. Every other row leaves them blank.

The legs here are the two primary values: DCF and multiples for an operating company, DDM and P/E value for a utility. A financial or a REIT has one leg, which is its fair value. A leg that is empty or not positive is left out.

**Buy range**

```
upper end = 75% × fair value
lower end = the highest price that passes every high-conviction price test
```

- The upper end is the screen threshold: at or below it, the discount is at least 25%.
- With status `ok`, the lower end is the lowest of the upper end, 75% of each leg, and the Graham number where one exists. High conviction needs the price below the Graham number, so when the Graham number sets the lower end (or ties with what does), the name is high conviction only under it, not at it.
- A disputed name can't be high conviction, so its lower end equals its upper end.

**Sell range**

```
lower end = fair value
upper end = the higher leg
```

- The lower end is where the discount reaches zero.
- The upper end is the higher leg, for a disputed name too, whose fair value is the lower leg.
- The Graham number is not a leg of the sell range. The upper end is never below the fair value: when the Graham number lifts the blend above both legs, or only one leg is positive, the sell range is the fair value alone.

Buy-range prices are printed rounded down to the cent, so a printed price never sits above the threshold it stands for. Sell-range prices print to the nearest cent, like every other price. The rounding is for display only; the stored ends are not rounded.

A range whose two ends print the same is shown as one price. Financials and REITs always have one buy price and one sell price.

The ranges belong to the run date. Fair value moves with prices, rates and filings, so a later run gives different ranges.

## Parameters

Fixed for every run so the list is reproducible.

| Parameter | Value |
|---|---|
| Equity risk premium | 5% |
| Explicit consensus window | Years 1–3 |
| Fade complete | Year 10 |
| Terminal growth | 2.5% |
| Mature ROIC | WACC + 1% |
| WACC floor | Terminal growth + 4% |
| Blend when legs agree | 60% DCF / 40% multiples |
| Graham weight when eligible | 15%, taken from the multiples weight |
| Agreement limit | Higher leg at most 25% above the lower leg |
| Screen threshold | Price at most 75% of fair value || Peer-set minimum | 5 names |
| Beta | 5-year monthly, shrunk one-third toward 1 |
| Tax rate bounds | 15% to 28% |
| Terminal-value gate | Under 75% of enterprise value |
| Leverage gate | 3.5× net debt / EBITDA (4.5× utilities, 6.5× REITs) |
