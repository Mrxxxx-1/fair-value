from datetime import date
from pathlib import Path
from typing import Annotated

import typer

app = typer.Typer(no_args_is_help=True)


@app.command()
def run(
    run_date: Annotated[
        str | None,
        typer.Option("--date", help="Run date YYYY-MM-DD; prices are the last close before it."),
    ] = None,
    a_rated_yield: Annotated[
        float | None,
        typer.Option(help="Override the A-rated yield (decimal, 0.055 = 5.5%), S2."),
    ] = None,
    cache: Annotated[Path, typer.Option(help="Raw provider cache root.")] = Path("data/raw"),
    out: Annotated[Path, typer.Option(help="Report root.")] = Path("reports"),
) -> None:
    """Run the full screen and write reports/<date>/index.html."""
    from fair_value.config import Parameters
    from fair_value.data.gics import GicsMapError
    from fair_value.pipeline.run import run as run_screen
    from fair_value.report.render import write

    day = date.fromisoformat(run_date) if run_date else date.today()
    params = Parameters(a_rated_yield=a_rated_yield)
    try:
        result = run_screen(day, params, cache, progress=lambda line: typer.echo(line, err=True))
    # unknown GICS strings, missing SEC_USER_AGENT, no ^TNX close before the run date
    except (GicsMapError, RuntimeError, ValueError) as stop:
        typer.echo(f"Run stopped: {stop}", err=True)
        raise typer.Exit(1) from stop
    path = write(result, out)
    undervalued = sum(r.undervalued for r in result.rows)
    # ASCII only: a Windows console in cp1252 can't print "→"
    typer.echo(f"{len(result.rows)} constituents, {undervalued} undervalued -> {path}")


@app.command()
def version() -> None:
    """Print the package version."""
    from importlib.metadata import version as pkg_version

    typer.echo(pkg_version("fair-value"))
