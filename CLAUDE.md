# fair-value

Screens the S&P 500 for stocks trading at least 25% below a computed fair value, then renders an HTML report.

- **The spec is the source of truth:** [docs/SPEC.md](docs/SPEC.md). Every formula, threshold and parameter comes from it. Don't invent or "improve" a rule. If the spec is ambiguous or a rule can't be met with the data, stop and ask.
- **Data sources and known gaps:** [docs/DATA.md](docs/DATA.md). Check it before fetching anything. Annual history comes from SEC EDGAR company facts. Prices, trailing quarters and estimates come from yfinance.
- **Data substitutions S1–S12** in DATA.md override SPEC.md where they conflict:
  - S1: 2-year consensus, with the fade starting in year 3
  - S2: A yield = ^TNX + 1%
  - S3: synthetic FFO
  - S4: missing pensions and leases = 0
  - S5: EBIT = pretax + interest when operating income isn't tagged
  - S6: interest from yfinance, else implied
  - S7: basic shares when diluted isn't tagged
  - S8: which one-offs to remove depends on the EBIT base
  - S9: minority interest from the tag, else derived, else 0
  - S10: debt from the first complete EDGAR formula, else yfinance total debt as a whole
  - S11: cash includes short-term investments
  - S12: signed net interest in normalized EPS

  DATA.md's clarifications C1–C30 settle ambiguous SPEC.md rules: fade schedule, current margin, non-positive DCF, consensus base, sensitivity grid, semiconductors, capital structure 4 of 5, non-positive median margin, Graham with untagged intangibles, empty multiples leg, EV/Sales peers, financials payout and EPS, utilities' dividend leg, Real Estate routing, REIT peer multiple, and the quality-gate inputs C17–C23 (FCF per share, coverage EBIT, REIT EBITDA, financial earnings, gate readings, single-leg edges, short share history), share splits (C24), the ^TNX date (C25), revenue tags (C26), two EV/Sales peers (C27), data flags (C28) and share counts in the wrong unit (C30).

  Backtest substitutions B1–B7 in DATA.md apply only to `fv backtest` (point-in-time data, coverage, returns), never to the live run.

  Cite the ID in code and on output rows. The EDGAR handling rules in DATA.md (CIK overrides, unit preference, tag fallbacks) are mandatory too.

## Commands

```bash
uv sync                              # install
uv run python scripts/check.py       # all checks: format, lint, pyright, pytest
uv run python scripts/check.py --fix # same, after formatting and safe lint fixes
uv run pytest -m live                # network tests only (real providers)
uv run fv run                        # full screen → reports/<date>/index.html
uv run fv backtest                   # quarter-ends 2016–2025 → reports/backtest/<data date>/
```

"Done" means `scripts/check.py` passes.

## Feedback loop

These run automatically from `.claude/settings.json`. Don't bypass them.

- **After every Write/Edit of a `.py` file**, ruff formats it and applies safe lint fixes. Anything left comes back to you as an error. Fix it before moving on.
- **When you try to finish**, if any `.py`, `pyproject.toml` or `uv.lock` has uncommitted changes, `scripts/check.py` runs. A failure blocks the stop and hands you the output. Fix the code, not the test. After 3 blocks in a row you're allowed to stop, and the user sees the failure.
- **After changing a formula, threshold, routing rule, quality gate or data substitution**, run the `spec-reviewer` subagent and address its findings before calling the work done. Lint and tests can't tell whether the code matches the spec; the reviewer checks that.

## Layout

```
src/fair_value/
  config.py      # Parameters table from SPEC.md, as one frozen pydantic model
  data/          # the ONLY package that touches the network; fetch + cache
    edgar.py       # SEC company facts → annual series (10-K, latest filing wins)
    edgar_tags.py  # ordered XBRL tag fallbacks per concept
    yf.py          # prices, quarterlies, estimates, dividends, ^TNX
    universe.py    # S&P 500 constituents + GICS + CIK
    gics.py        # static GICS sub-industry → industry map; run stops on unknown strings
  valuation/     # pure functions: dcf, multiples, graham, financials, utilities, reits
  screen/        # routing, leg combination, quality gate, screen rule, high conviction, price ranges
  pipeline/      # company.py: pure per-company assembly (two passes); run.py: fetch + cache + rank
  report/        # Jinja2 templates → static HTML
  cli.py         # typer entry point `fv`
tests/
  fixtures/      # saved provider data for a handful of tickers
```

## Rules

- **Pure valuation code.** `valuation/` and `screen/` take typed inputs and return typed results. No I/O, no clock, no network. This is what makes them testable.
- **No live API in tests.** Tests use `tests/fixtures/`. Network tests are marked `@pytest.mark.live` and skipped by default.
- **Parameters live only in `config.py`.** No magic numbers in the model code. Each field cites its SPEC.md row or substitution ID (e.g. A-rated spread 1.00% → S2, CAGR fallback bounds 0%–15% → S1).
- **Missing data is explicit.** A missing required input makes the result `no fair value` with the reason recorded. Never fill it with zero or a guess. Any substitution allowed by DATA.md is recorded on the output row.
- **Every number traces back.** Each company result keeps its intermediate values (WACC, FCFF by year, peer set, normalized margin, which legs blended) so the report can show the work.
- **Money and rates** are floats in decimal form (0.025, not 2.5). Per-share values use diluted shares.
- **Tests per spec section.** Each formula in SPEC.md gets a hand-computed unit test, including the edge rows (gap > 25%, negative EBIT → EV/Sales, Graham ineligible, WACC floor, net-cash debt weight).
- **Secrets** come from env vars or the OpenBB user settings file. Never commit keys. `data/` and `reports/` are gitignored.
- **EDGAR etiquette.** Every SEC request sends the `SEC_USER_AGENT` env var as User-Agent, and stays under 10 requests per second. If the env var is unset, fail with a clear message; never hard-code a contact address.
- **Not investment advice.** The report says so in its footer.

## Stack

Python 3.12, uv, SEC EDGAR company facts (httpx), OpenBB Platform (yfinance provider), pandas, pydantic, DuckDB/Parquet cache, Jinja2, typer, ruff, pyright, pytest.
