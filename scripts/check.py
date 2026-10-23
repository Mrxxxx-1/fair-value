"""Run every deterministic check. Exit 0 only when all pass.

Usage: uv run python scripts/check.py [--fix]

--fix formats and applies safe lint fixes first. Without it, formatting is
only checked, so the script never changes files.
"""

import subprocess
import sys

FIX = "--fix" in sys.argv

STEPS: list[tuple[str, list[str]]] = [
    ("format", ["ruff", "format", "."] if FIX else ["ruff", "format", "--check", "."]),
    ("lint", ["ruff", "check", "--fix", "."] if FIX else ["ruff", "check", "."]),
    ("types", ["pyright"]),
    ("tests", ["pytest", "-q"]),
]

# pytest exits 5 when it collects no tests; an empty suite is not a failure.
OK_CODES = {"tests": {0, 5}}


def main() -> int:
    failed: list[str] = []
    for name, cmd in STEPS:
        print(f"== {name}: {' '.join(cmd)}", flush=True)
        code = subprocess.run(cmd).returncode
        if code not in OK_CODES.get(name, {0}):
            failed.append(name)
    if failed:
        print(f"FAILED: {', '.join(failed)}")
        return 1
    print("ALL CHECKS PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
