"""Static HTML report: reports/<run date>/index.html. SPEC.md, "Output".

One row per constituent with the spec's columns, undervalued names first by
discount, and a details block per company that shows the work behind the number
(CLAUDE.md, "Every number traces back"). The footer says it isn't investment advice.
"""

from dataclasses import asdict, is_dataclass
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, select_autoescape

from fair_value.pipeline.company import Row
from fair_value.pipeline.run import RunResult

TEMPLATES = Path(__file__).parent / "templates"


def _money(value: float | None) -> str:
    return "" if value is None else f"{value:,.2f}"


def _pct(value: float | None, digits: int = 1) -> str:
    return "" if value is None else f"{value:.{digits}%}"


def _plain(value: Any) -> Any:
    """Dataclasses (results) to plain dicts for the template."""
    return asdict(value) if is_dataclass(value) and not isinstance(value, type) else value


def _environment() -> Environment:
    env = Environment(
        loader=FileSystemLoader(TEMPLATES),
        autoescape=select_autoescape(["html", "j2"]),
        trim_blocks=True,
        lstrip_blocks=True,
    )
    env.filters.update(money=_money, pct=_pct, plain=_plain)
    return env


def model_label(row: Row) -> str:
    return {
        "operating": "Operating",
        "financial": "Financial",
        "utility": "Utility",
        "reit": "REIT",
        None: "",
    }[row.model]


def render(result: RunResult) -> str:
    rows = result.rows
    undervalued = [r for r in rows if r.undervalued]
    counts = {
        "constituents": len(rows),
        "valued": sum(r.fair_value is not None for r in rows),
        "no_fair_value": sum(r.status == "no fair value" for r in rows),
        "undervalued": len(undervalued),
        "high_conviction": sum(r.high_conviction for r in rows),
        "flagged": sum(bool(r.flags) for r in rows),
    }
    return (
        _environment()
        .get_template("index.html.j2")
        .render(
            result=result,
            market=result.market,
            params=result.params,
            rows=rows,
            undervalued=undervalued,
            counts=counts,
            model_label=model_label,
        )
    )


def write(result: RunResult, out_root: Path = Path("reports")) -> Path:
    path = out_root / result.run_date.isoformat() / "index.html"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render(result), encoding="utf-8")
    return path
