"""Shared helpers for the project's Claude Code hooks. Standard library only."""

import os
import shutil
import subprocess
from pathlib import Path

PROJECT_DIR = Path(os.environ.get("CLAUDE_PROJECT_DIR") or Path(__file__).resolve().parents[2])


def uv() -> str:
    """Locate uv even when it isn't on PATH (the default Windows install isn't, until restart)."""
    found = shutil.which("uv")
    if found:
        return found
    for candidate in (
        Path.home() / ".local" / "bin" / "uv.exe",
        Path.home() / ".local" / "bin" / "uv",
    ):
        if candidate.exists():
            return str(candidate)
    raise FileNotFoundError("uv not found on PATH or in ~/.local/bin")


def run(*args: str) -> subprocess.CompletedProcess[str]:
    """Run `uv run <args>` in the project dir, capturing output."""
    return subprocess.run(
        [uv(), "run", "--quiet", *args],
        cwd=PROJECT_DIR,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def tail(text: str, lines: int = 60) -> str:
    return "\n".join(text.strip().splitlines()[-lines:])
