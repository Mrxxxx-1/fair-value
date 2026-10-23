"""Stop hook: Claude can't finish while the checks fail.

Runs scripts/check.py (format check, lint, pyright, pytest) when Python
code or project config has uncommitted changes. On failure it blocks the
stop and hands Claude the failing output. After MAX_BLOCKS blocks in a row
in one session it lets Claude stop and warns the user instead, so a check
Claude can't fix never traps the session in a loop.
"""

import json
import subprocess
import sys
import tempfile
from pathlib import Path

from _common import PROJECT_DIR, run, tail

MAX_BLOCKS = 3
WATCHED_SUFFIXES = (".py", "pyproject.toml", "uv.lock")


def has_code_changes() -> bool:
    status = subprocess.run(
        ["git", "status", "--porcelain"],
        cwd=PROJECT_DIR,
        capture_output=True,
        text=True,
    ).stdout
    return any(
        line[3:].strip().strip('"').endswith(WATCHED_SUFFIXES) for line in status.splitlines()
    )


def counter_file(session_id: str) -> Path:
    return Path(tempfile.gettempdir()) / f"fair-value-stop-{session_id or 'unknown'}.count"


def main() -> int:
    payload = json.load(sys.stdin)
    counter = counter_file(payload.get("session_id", ""))

    if not has_code_changes():
        counter.unlink(missing_ok=True)
        return 0

    check = run("python", "scripts/check.py")
    if check.returncode == 0:
        counter.unlink(missing_ok=True)
        return 0

    blocks = int(counter.read_text()) if counter.exists() else 0
    output = tail(check.stdout + check.stderr)
    if blocks >= MAX_BLOCKS:
        counter.unlink(missing_ok=True)
        print(
            json.dumps(
                {"systemMessage": f"Checks still failing after {MAX_BLOCKS} attempts:\n{output}"}
            )
        )
        return 0

    counter.write_text(str(blocks + 1))
    print(
        json.dumps(
            {
                "decision": "block",
                "reason": (
                    "scripts/check.py failed. Fix the failures below, then finish. "
                    "Don't weaken or skip tests to make them pass.\n\n" + output
                ),
            }
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
