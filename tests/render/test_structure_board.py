"""Compact scenes and the interactive page for many structures."""

from __future__ import annotations

import base64
import json
import re
from pathlib import Path

import numpy as np
import pytest

from mat_viewer.agent import load_structure, prepare_render
from mat_viewer.cli import main
from mat_viewer.render.contracts import RenderSpec, ViewSpec
from mat_viewer.render.structure_board import (
    BOARD_CYLINDER_SIDES,
    BOARD_SPHERE_DETAIL,
    BoardEntry,
    board_html,
    compact_scene,
)

# The disordered fixture makes MolCrysKit repeat its occupancy notice.
pytestmark = pytest.mark.filterwarnings("ignore:Structure contains disorder:UserWarning")

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
DISORDERED = FIXTURES / "synthetic_disordered_cation.cif"


def _plan(path: Path, **spec):
    return prepare_render(
        load_structure(path),
        view=ViewSpec(display="unit_cell"),
        render_spec=RenderSpec(
            sphere_detail=BOARD_SPHERE_DETAIL, cylinder_sides=BOARD_CYLINDER_SIDES, **spec
        ),
    )


def _array(text: str, dtype: str, width: int) -> np.ndarray:
    return np.frombuffer(base64.b64decode(text), dtype).reshape(-1, width)


def _positions(scene, text: str) -> np.ndarray:
    return (_array(text, "<i2", 3) + 32767.0) * scene["step"] + scene["origin"]


def test_scene_keeps_every_atom_and_bond_end() -> None:
    plan = _plan(DISORDERED)
    scene = compact_scene(plan)
    spheres = [p for p in plan.primitives if p.metadata.get("_raster_shape") == "sphere"]
    tubes = [p for p in plan.primitives if p.metadata.get("_raster_shape") == "cylinder"]
    assert scene["atom_count"] == len(spheres) > 0
    assert scene["omitted"] == {}
    points = _positions(scene, scene["points"])
    looks = _array(scene["atoms"], "u1", 2)
    for sphere, point, (colour, radius) in zip(spheres, points, looks):
        assert np.allclose(point, sphere.metadata["_raster_center"], atol=scene["step"])
        assert scene["radii"][radius] == pytest.approx(sphere.metadata["_raster_radius"], abs=1e-4)
        assert scene["palette"][colour] == "".join(f"{round(v * 255):02x}" for v in sphere.rgba)
    ends = points[_array(scene["bond_ends"], "<u2", 2)]
    assert len(ends) == scene["bond_count"] > 0
    drawn = sum(np.linalg.norm(end - start) for start, end in ends)
    expected = sum(
        np.linalg.norm(np.subtract(t.metadata["_raster_end"], t.metadata["_raster_start"]))
        for t in tubes
    )
    assert drawn == pytest.approx(expected, rel=1e-3)


def test_partial_occupancy_stays_translucent() -> None:
    palette = compact_scene(_plan(DISORDERED))["palette"]
    assert any(int(colour[6:], 16) < 250 for colour in palette)


def test_board_escapes_text_and_needs_no_network() -> None:
    scene = compact_scene(_plan(DISORDERED))
    page = board_html(
        [BoardEntry("</script><b>x", scene, "a < b", {"k": "<!--"})], title="<T>", shading="flat"
    )
    assert "</script><b>" not in page and "<title>&lt;T&gt;</title>" in page
    assert not re.search(r"(src|href)=|https?://", page)
    # The body carries data-shading too and must not act as a button.
    assert 'querySelectorAll("button[data-shading]")' in page
    data = json.loads(re.search(r'id="board-data">(.*?)</script>', page, re.S)[1])
    assert data[0]["title"] == "</script><b>x" and data[0]["fields"] == {"k": "<!--"}
    with pytest.raises(ValueError):
        board_html([])
    with pytest.raises(ValueError):
        board_html([BoardEntry("x", scene)], shading="cartoon")


def test_command_writes_all_structures(tmp_path, capsys) -> None:
    captions = tmp_path / "captions.json"
    captions.write_text(json.dumps({DISORDERED.stem: {"title": "Cation", "fields": {"a": "b"}}}))
    bad = tmp_path / "bad.cif"
    bad.write_text("not a cif")
    output = tmp_path / "board.html"
    command = ["board", str(DISORDERED), str(FIXTURES / "synthetic_ordered_octahedron.cif"),
               str(bad), "-o", str(output), "--captions", str(captions)]
    with pytest.raises(SystemExit):
        main(command)
    assert not output.exists()
    main([*command, "--skip-errors"])
    printed = capsys.readouterr()
    assert "2 structures" in printed.out and "skipped" in printed.err
    page = output.read_text(encoding="utf-8")
    assert "Cation" in page and "synthetic_ordered_octahedron" in page
    assert len(page) < 300_000
