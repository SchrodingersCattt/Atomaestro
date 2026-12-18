from pathlib import Path
import json
import warnings

import pytest

from mat_viewer.render.structure_preview import structure_preview

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


def test_disordered_images_preserve_indices():
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", message="Structure contains disorder.*")
        p = structure_preview(FIXTURES / "synthetic_boundary_disorder.cif")
    json.dumps(p, allow_nan=False)
    sites = p["structure"]["sites"]
    assert len(sites) == 8
    assert {s["opacity"] for s in sites} == {0.35, 0.65, 1.0}
    assert len({s["source"] for s in sites}) == 4
    found = set()
    for trace in p["figure"]["data"]:
        if trace["mode"] != "markers":
            continue
        for i, row in enumerate(trace["customdata"]):
            found.add(row[7])
            site = sites[row[7]]
            assert site["position"][0] == trace["x"][i]
            assert site["opacity"] == trace["marker"]["opacity"]
    assert found == set(range(len(sites)))


def test_periodic_molecules_crossing_cell():
    p = structure_preview(FIXTURES / "synthetic_periodic_cc_wrapped.extxyz")
    assert p["structure"]["bonds"] >= 1
    assert any(s["image"] != [0, 0, 0] for s in p["structure"]["sites"])
    assert any(t["meta"]["mv_role"] == "unit_cell" for t in p["figure"]["data"])


def test_numeric_dump_is_not_guessed(tmp_path):
    data = tmp_path / "sample.lmp"
    data.write_text("LAMMPS data file\n")
    with pytest.raises(ValueError, match="type-map"):
        structure_preview(data)
