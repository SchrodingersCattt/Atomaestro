from __future__ import annotations

import pytest

from mat_viewer.perf import stages
from mat_viewer.perf.manifest import fixture_paths, load_manifest


def _water_path() -> str:
    entries = {entry["id"]: entry for entry in fixture_paths(load_manifest())}
    return entries["molecular-water"]["path"]


@pytest.mark.parametrize("stage", ["bonds", "scene", "plan"])
def test_stage_counts_are_deterministic(stage) -> None:
    first = stages.measure_here(stage, _water_path(), warm=1)
    second = stages.measure_here(stage, _water_path(), warm=0)

    assert first["counts"] == second["counts"]
    assert first["counts"]["atoms"] == 3
    assert first["counts"]["bonds"] == 2
    assert first["cold_ms"] > 0
    assert len(first["warm_ms"]) == 1


def test_stage_report_uses_fresh_processes_for_cold_samples() -> None:
    report = stages.run_stages(fixture_ids=["molecular-water"], stages=["parse"], cold=2, warm=1)

    assert report["schema"] == stages.SCHEMA
    assert report["environment"]["packages"]["molcrys-kit"]
    assert len(report["fixtures"][0]["sha256"]) == 64
    (row,) = report["results"]
    assert row["status"] == "ok", row.get("error")
    assert row["cold"]["n"] == 2
    assert row["warm"]["n"] == 2
    assert row["counts"] == {"atoms": 3}


@pytest.mark.parametrize(
    "kwargs, message",
    [
        ({"stages": ["browser"]}, "unknown stage"),
        ({"fixture_ids": ["absent"]}, "unknown fixture"),
        ({"cold": 0}, "cold must be"),
    ],
)
def test_stage_filters_reject_bad_selection(kwargs, message) -> None:
    with pytest.raises(ValueError, match=message):
        stages.run_stages(**kwargs)
