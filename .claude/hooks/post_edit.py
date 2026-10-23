"""PostToolUse hook for Write|Edit: format and lint the edited Python file.

Fixable issues are fixed in place. Anything left is sent back to Claude
(exit 2 + stderr) so it fixes the file before moving on.
"""

import json
import sys
from pathlib import Path

from _common import PROJECT_DIR, run, tail


def main() -> int:
    payload = json.load(sys.stdin)
    raw = (payload.get("tool_input") or {}).get("file_path") or (
        payload.get("tool_response") or {}
    ).get("filePath")
    if not raw:
        return 0
    path = Path(raw).resolve()
    if path.suffix != ".py" or not path.is_relative_to(PROJECT_DIR) or not path.exists():
        return 0

    rel = str(path.relative_to(PROJECT_DIR))
    run("ruff", "format", rel)
    lint = run("ruff", "check", "--fix", rel)
    if lint.returncode != 0:
        print(f"ruff found issues it could not fix in {rel}:\n{tail(lint.stdout)}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
