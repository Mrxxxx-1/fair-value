"""Backtest report: reports/backtest/<data date>/index.html plus CSVs.

- dates.csv: one row per as-of date (members, coverage, picks, returns).
- picks.csv: one row per undervalued name per date, with its forward return.
- gaps.csv: every member that was not covered, with the reason (B7).
"""

import csv
from pathlib import Path

from fair_value.pipeline.backtest import BacktestResult, DateResult
from fair_value.report.render import _environment, model_label


def _excess(a: float | None, b: float | None) -> float | None:
    return None if a is None or b is None else a - b


def date_row(r: DateResult) -> dict[str, object]:
    picks, universe = r.pick_return(), r.universe_return()
    return {
        "as_of": r.as_of.isoformat(),
        "window_end": r.end.isoformat(),
        "complete": r.complete,
        "members": len(r.members),
        "covered": len(r.covered),
        "gaps": len(r.gaps),
        "gap_share": len(r.gaps) / len(r.members) if r.members else None,
        "treasury": r.treasury,
        "valued": sum(x.fair_value is not None for x in r.rows),
        "picks": len(r.picks),
        "picks_without_return": sum(r.returns.get(p.ticker) is None for p in r.picks),
        "pick_return": picks,
        "sp500tr_return": r.benchmark,
        "gspc_return": r.price_index,
        "universe_return": universe,
        "excess_vs_sp500tr": _excess(picks, r.benchmark),
        "excess_vs_universe": _excess(picks, universe),
        "error": r.error or "",
    }


def _fmt(value: object) -> object:
    return f"{value:.6f}" if isinstance(value, float) else value


def write_csvs(result: BacktestResult, directory: Path) -> None:
    rows = [date_row(r) for r in result.dates]
    with (directory / "dates.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]) if rows else ["as_of"])
        w.writeheader()
        w.writerows({k: _fmt(v) for k, v in row.items()} for row in rows)
    with (directory / "picks.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(
            [
                "as_of",
                "ticker",
                "name",
                "model",
                "price",
                "fair_value",
                "discount",
                "high_conviction",
                "forward_return",
                "complete",
                "substitutions",
            ]
        )
        for r in result.dates:
            for p in r.picks:
                w.writerow(
                    [
                        r.as_of.isoformat(),
                        p.ticker,
                        p.name,
                        p.model,
                        _fmt(p.price),
                        _fmt(p.fair_value),
                        _fmt(p.discount),
                        p.high_conviction,
                        _fmt(r.returns.get(p.ticker)),
                        r.complete,
                        " ".join(p.substitutions),
                    ]
                )
    with (directory / "gaps.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["as_of", "ticker", "name", "source", "reason"])
        for r in result.dates:
            for m in r.gaps:
                w.writerow([r.as_of.isoformat(), m.ticker, m.name, m.source, m.reason])


def render(result: BacktestResult) -> str:
    gap_reasons: dict[str, int] = {}
    for r in result.dates:
        for m in r.gaps:
            key = (m.reason or "").split(" (")[0]
            if key.startswith("GICS sub-industry"):
                key = "GICS sub-industry not in the 2023 map"
            if key.startswith("no yfinance close before"):
                key = "no yfinance close before the date"
            gap_reasons[key] = gap_reasons.get(key, 0) + 1
    return (
        _environment()
        .get_template("backtest.html.j2")
        .render(
            result=result,
            params=result.params,
            dates=result.dates,
            rows=[date_row(r) for r in result.dates],
            summaries=result.summaries,
            gap_reasons=sorted(gap_reasons.items(), key=lambda x: -x[1]),
            model_label=model_label,
        )
    )


def write(result: BacktestResult, out_root: Path = Path("reports")) -> Path:
    directory = out_root / "backtest" / result.data_date.isoformat()
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "index.html"
    path.write_text(render(result), encoding="utf-8")
    write_csvs(result, directory)
    return path
