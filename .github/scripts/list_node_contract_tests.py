"""Print test files whose Node.js skip must run on the contract job."""

from __future__ import annotations

from pathlib import Path
import sys


NEEDLES = ("Node.js is needed", "node required")
ROOT = Path(__file__).resolve().parents[2]


def main() -> None:
    found: list[Path] = []
    for path in sorted((ROOT / "tests").rglob("test_*.py")):
        text = path.read_text(encoding="utf-8", errors="replace")
        if any(needle in text for needle in NEEDLES):
            found.append(path.relative_to(ROOT))
    if not found:
        raise SystemExit("no Node.js contract tests found")
    sys.stdout.write("\n".join(str(path) for path in found) + "\n")


if __name__ == "__main__":
    main()
