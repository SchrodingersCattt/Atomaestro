"""Fail when a required test file was skipped or never collected.

Optional-extra jobs and the Windows smoke use this so a green badge
cannot come from skipping the tests the job exists to run.
"""

from __future__ import annotations

import argparse
import sys
import xml.etree.ElementTree as ET
from pathlib import Path


def _cases(paths: list[Path]):
    for path in paths:
        root = ET.parse(path).getroot()
        yield from root.iter("testcase")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("junit", nargs="+", type=Path)
    parser.add_argument("--require-file", action="append", default=[])
    parser.add_argument("--forbid-skip-substring", action="append", default=[])
    parser.add_argument("--min-executed", type=int, default=0)
    args = parser.parse_args()
    cases = list(_cases(args.junit))
    problems: list[str] = []
    executed = 0
    for case in cases:
        skipped = case.find("skipped")
        failed = case.find("failure") is not None or case.find("error") is not None
        if skipped is None and not failed:
            executed += 1
        message = " ".join(
            part
            for part in (skipped.get("message") if skipped is not None else None, skipped.text if skipped is not None else None)
            if part
        )
        for needle in args.forbid_skip_substring:
            if skipped is not None and needle.lower() in message.lower():
                problems.append(f"{case.get('classname')}::{case.get('name')} skipped: {message}")
    for filename in args.require_file:
        stem = Path(filename).stem
        matched = [
            case
            for case in cases
            if stem in (case.get("classname") or "") or stem in (case.get("file") or "")
        ]
        if not matched:
            problems.append(f"{filename} was not collected")
            continue
        ran = [
            case
            for case in matched
            if case.find("skipped") is None
            and case.find("failure") is None
            and case.find("error") is None
        ]
        if not ran:
            problems.append(f"{filename} had no executed test ({len(matched)} collected)")
    if executed < args.min_executed:
        problems.append(f"executed {executed} tests, expected at least {args.min_executed}")
    if problems:
        raise SystemExit("required tests did not run:\n" + "\n".join(problems))
    print(f"executed {executed} tests; required files ran: {', '.join(args.require_file) or '(none)'}")


if __name__ == "__main__":
    main()
