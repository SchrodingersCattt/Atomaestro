"""Collect physical-scale conformance measurements and print them at the end.

The tests in ``tests/conformance`` record one JSON property per check
(``harness.REPORT_PROPERTY``). Properties travel with the test report.
This module is a plugin listed in ``tests/conftest.py`` rather than a
``tests/conformance/conftest.py``: under xdist the controller does not
collect, so only a plugin's hooks run where the reports arrive. The JSON report is written
to ``$MATTERVIS_CONFORMANCE_REPORT`` when set, otherwise to
``scale-conformance.json`` in pytest's base temporary directory.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

REPORT_PROPERTY = "scale_conformance"
_CONFIG: list = []
_ROWS_KEY = "_scale_conformance_rows"


def _rows(config) -> list[dict]:
    rows = getattr(config, _ROWS_KEY, None)
    if rows is None:
        rows = []
        setattr(config, _ROWS_KEY, rows)
    return rows


def _outcome(report) -> str:
    if hasattr(report, "wasxfail"):
        return "xpassed" if report.passed else "xfailed"
    return report.outcome


def pytest_runtest_logreport(report):
    if not _CONFIG or report.when != "call":
        return
    for name, value in getattr(report, "user_properties", ()):
        if name != REPORT_PROPERTY:
            continue
        row = json.loads(value)
        row["outcome"] = _outcome(report)
        _rows(_CONFIG[0]).append(row)


def pytest_configure(config):
    _CONFIG[:] = [config]


def _report_path(config) -> Path:
    configured = os.environ.get("MATTERVIS_CONFORMANCE_REPORT")
    if configured:
        return Path(configured)
    factory = getattr(config, "_tmp_path_factory", None)
    if factory is not None:
        return factory.getbasetemp() / "scale-conformance.json"
    return Path.cwd() / "scale-conformance.json"


def _cell(rows: list[dict]) -> str:
    counts: dict[str, int] = {}
    for row in rows:
        counts[row["outcome"]] = counts.get(row["outcome"], 0) + 1
    labels = {"passed": "pass", "xfailed": "xfail", "failed": "FAIL", "xpassed": "XPASS"}
    return " ".join(f"{label}:{counts[key]}" for key, label in labels.items() if counts.get(key))


def _value(row: dict | None) -> str:
    if row is None:
        return "-"
    if row.get("not_measurable"):
        return "n/m"
    measured, expected = row.get("measured"), row.get("expected")
    if measured is None:
        return "none"
    return f"{measured:.1f}/{expected:.1f}"


def pytest_terminal_summary(terminalreporter, exitstatus, config):
    rows = _rows(config)
    if not rows:
        return
    path = _report_path(config)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(rows, indent=1, default=float) + "\n", encoding="utf-8")
    checks = ("separation", "atom_diameter", "bond_width", "cell_edge", "zoom_ratio")
    backends = sorted({row["backend"] for row in rows})
    write = terminalreporter.write_line
    terminalreporter.section("physical-scale conformance")
    write("outcomes per check over all cases (xfail = held by the ledger);")
    write("base_40 measured/expected in logical px (zoom_ratio: zoom_in_80 ratio)")
    header = f"{'backend':22s}" + "".join(f"{check:>22s}" for check in checks)
    write(header)
    for backend in backends:
        mine = [row for row in rows if row["backend"] == backend]
        outcome = "".join(f"{_cell([r for r in mine if r['check'] == check]):>22s}" for check in checks)
        sample = []
        for check in checks:
            case = "zoom_in_80" if check == "zoom_ratio" else "base_40"
            match = next((r for r in mine if r["check"] == check and r["case"] == case), None)
            sample.append(f"{_value(match):>22s}")
        write(f"{backend:22s}{outcome}")
        write(f"{'':22s}{''.join(sample)}")
    write(f"measurements: {path}")
