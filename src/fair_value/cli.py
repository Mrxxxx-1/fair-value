import typer

app = typer.Typer(no_args_is_help=True)


@app.command()
def run() -> None:
    """Run the full screen and write reports/<date>/index.html."""
    raise NotImplementedError("screen not built yet; see docs/SPEC.md")


@app.command()
def version() -> None:
    """Print the package version."""
    from importlib.metadata import version as pkg_version

    typer.echo(pkg_version("fair-value"))
