# Test fixtures

Real provider data captured on **2026-10-22** by `scripts/data_spike.py`. Tests read these files and never call the network. The EDGAR files were re-captured with `--edgar-only` on 2026-10-22 (debt, cash and interest-income tags) and 2026-10-23 (intangible-asset tags); the yfinance and Wikipedia files are from 2026-10-22, except `splits.csv` (stock split history, C24), captured on 2026-10-24.

| Path | Source | Contents |
|---|---|---|
| `edgar/<TICKER>.json` | SEC company facts | The `companyfacts` JSON trimmed to the tags in the spike's `CONCEPTS` list and to 10-K records only. Same shape as the API response. |
| `yfinance/<TICKER>/*.csv`, `info.json` | yfinance 1.7.0 | Annual and quarterly income statement, annual balance sheet and cash flow, monthly prices (6 years), daily closes (2026-10-09 to 10-22), revenue estimates, dividends, and `info` fields (`dividendRate`, `sharesOutstanding`, `currency`) |
| `yfinance/_market/` | yfinance | `^GSPC` monthly (6 years), `^TNX` daily (last 5 days) |
| `universe/sp500_wikipedia.csv` | Wikipedia | The S&P 500 constituents table: 503 rows, GICS sector and sub-industry, CIK |

The tickers and why each is in the sample:

| Ticker | Covers |
|---|---|
| AAPL, MSFT, NVDA | Non-December fiscal years. MSFT tags D&A only as two parts. AAPL stops reporting interest expense after FY2023. NVDA is a semiconductor (median-margin rule). |
| XOM | Energy (median-margin rule). The SEC ticker map points to a new holding company; history is under CIK 34088. No `OperatingIncomeLoss`. Basic shares only after 2013. |
| JNJ | No `OperatingIncomeLoss` after 2014. Equity tagged including NCI. Pension liability tagged. |
| KO | Graham candidate. Revenue tag changes in 2017 (`SalesRevenueGoodsNet` → `Revenues`). |
| CAT | No interest expense in EDGAR (it's in a custom tag), net income as `NetIncomeLossAvailableToCommonStockholdersBasic`. |
| JPM | Financial (justified P/B). |
| DUK | Utility (DDM). Revenue under `RegulatedAndUnregulatedOperatingRevenue`. |
| PLD | REIT (synthetic FFO). Gains on property sales tagged only through 2018. |
| KVUE | 2023 IPO: about 4–5 years of history. Exercises the short-history paths. |

To refresh, run the command below. It overwrites these files, so expected values in tests may change.

```bash
SEC_USER_AGENT="fair-value you@example.com" uv run python scripts/data_spike.py
```
