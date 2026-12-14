"""Contract tests for the two interactive HTML products and the host API."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest

from mat_viewer.render.contracts import (
    CameraSpec,
    RenderPlan,
    TextPrimitive,
    TriangleMeshPrimitive,
    ViewportPlan,
)
from mat_viewer.render.html_export import (
    CAMERA_SCHEMA,
    EXPORT_SCHEMA,
    STYLE_SCHEMA,
    compose_host_page,
    export_payload,
    interactive_fragment,
    interactive_helper_script,
    interactive_html,
    resolve_include_plotlyjs,
    write_interactive_html,
    write_shared_interactive_assets,
)
from mat_viewer.render.plotly import build_figure, interactive_document, render
from mat_viewer.render.point_export import point_payload


def test_compact_points_are_source_indexed_and_preserve_cartesian_geometry():
    payload = point_payload(["C", "O"], [[0, 0, 0], [1.3, 0, 0]],
                            labels=["<first>", "second"], atom_indices=[9, 3],
                            bonds=[[0, 1]], cell=np.eye(3))
    cell, bond, markers = payload["figure"]["data"]
    assert payload["camera"]["projection"] == "perspective"
    assert cell["x"].count(None) == 12
    assert bond["x"] == [0., 1.3, None]
    assert markers["customdata"][0][2] == "&lt;first&gt;"
    assert [row[7] for row in markers["customdata"]] == [9, 3]
    json.dumps(payload, allow_nan=False)
    with pytest.raises(ValueError):
        point_payload(["C"], [[0, 0, 0]], bonds=[[-1, 0]])
    with pytest.raises(ValueError):
        point_payload(["C"], [[0, 0, np.nan]])
    with pytest.raises(ValueError):
        point_payload(["C"], [[0, 0, 0]], atom_indices=[0.1])


ROOT = Path(__file__).resolve().parents[2]
ASSETS = ROOT / "mat_viewer" / "render" / "assets"
SCRIPT_SRC = re.compile(
    r"<script\b[^>]*\bsrc\s*=\s*['\"]([^'\"]+)['\"]",
    re.IGNORECASE,
)


def _plan(*, representation: str | None = "ball_stick") -> RenderPlan:
    mesh = TriangleMeshPrimitive(
        "triangle",
        vertices=np.asarray([[0, 0, 0], [1, 0, 0], [0, 1, 0]], dtype=float),
        triangles=np.asarray([[0, 1, 2]], dtype=np.int64),
        rgba=(1.0, 0.0, 0.0, 1.0),
        metadata={"kind": "atom"},
    )
    viewport = ViewportPlan(
        "main",
        camera=CameraSpec.looking_along((0, 0, 1), up=(0, 1, 0)),
        primitives=(
            mesh,
            TextPrimitive(
                "label",
                (0.0, 0.0, 1.0),
                "A",
                metadata={"kind": "atom_label"},
            ),
        ),
    )
    metadata = {
        "lattice_compass": {
            "visible": True,
            "matrix": np.eye(3).tolist(),
            "labels": ["a", "b", "c"],
            "colors": ["#C7372F", "#22A660", "#2E86C1"],
        }
    }
    if representation is not None:
        metadata["representation"] = representation
        metadata["shading"] = "smooth"
        metadata["view"] = "unit_cell"
    return RenderPlan(
        width=320,
        height=240,
        background=(1.0, 1.0, 1.0, 1.0),
        viewports=(viewport,),
        metadata=metadata,
    )


def _figure():
    pytest.importorskip("plotly")
    return build_figure(_plan(), interactive=True)


def _script_srcs(html: str) -> list[str]:
    return SCRIPT_SRC.findall(html)


def test_script_mode_defaults_and_explicit_names():
    assert resolve_include_plotlyjs(full_html=True, include_plotlyjs=None) is True
    assert resolve_include_plotlyjs(full_html=False, include_plotlyjs=None) is False
    assert resolve_include_plotlyjs(full_html=True, include_plotlyjs="inline") is True
    assert resolve_include_plotlyjs(full_html=False, include_plotlyjs="shared") is False
    assert resolve_include_plotlyjs(full_html=True, include_plotlyjs="cdn") == "cdn"
    assert (
        resolve_include_plotlyjs(full_html=False, include_plotlyjs="directory")
        == "directory"
    )
    with pytest.raises(ValueError, match="include_plotlyjs"):
        resolve_include_plotlyjs(full_html=True, include_plotlyjs="remote")


def test_export_payload_keeps_render_plan_traces_and_camera():
    figure = _figure()
    plan = _plan()
    payload = export_payload(figure, plan=plan)

    assert payload["schema"] == EXPORT_SCHEMA
    assert payload["camera"]["schema"] == CAMERA_SCHEMA
    assert payload["style"]["schema"] == STYLE_SCHEMA
    assert payload["style"]["representation"] == "ball_stick"
    assert payload["style"]["view"] == "unit_cell"
    assert [trace["name"] for trace in payload["figure"]["data"]] == [
        "triangle",
        "label",
    ]
    mesh = payload["figure"]["data"][0]
    assert mesh["hoverinfo"] == "name"
    assert mesh["meta"]["mv_role"] == "atom"
    assert "i" in mesh and "j" in mesh and "k" in mesh
    scene = payload["figure"]["layout"]["scene"]
    assert payload["camera"]["projection"] == scene["camera"]["projection"]["type"]
    assert payload["camera"]["eye"]["z"] == pytest.approx(scene["camera"]["eye"]["z"])
    assert payload["camera"]["ranges"]["x"] == list(scene["xaxis"]["range"])
    assert "near" not in payload["camera"]
    assert "compass" in payload["figure"]["layout"]["meta"]


def test_complete_document_inlines_plotly_and_rejects_cdn_on_the_document_api(tmp_path):
    pytest.importorskip("plotly")
    plan = _plan()
    output = tmp_path / "complete.html"
    render(plan, output)
    html = output.read_text(encoding="utf-8")

    assert "<html" in html.lower()
    assert "Plotly.newPlot" in html
    assert _script_srcs(html) == []
    assert not any("mathjax" in src.lower() for src in _script_srcs(html))
    assert "{plot_id}" not in html
    assert "data-mattervis-compass" in html
    assert "__mvStandaloneCompass" in html
    assert "internal.getCamera()" in html
    assert 'gd.on("plotly_relayout"' in html
    assert 'svg.style.pointerEvents = "none"' in html
    assert "MatterVis" in html
    assert "mattervis.plotly-camera/v1" in html
    assert "setCamera" in html

    with pytest.raises(ValueError, match="CDN"):
        interactive_document(build_figure(plan, interactive=True), include_plotlyjs="cdn")


def test_explicit_cdn_and_directory_are_opt_in(tmp_path):
    figure = _figure()
    cdn = interactive_html(figure, full_html=True, include_plotlyjs="cdn", div_id="cdn_view")
    directory = tmp_path / "directory.html"
    write_interactive_html(
        figure,
        directory,
        include_plotlyjs="directory",
        div_id="directory_view",
    )
    directory_html = directory.read_text(encoding="utf-8")

    assert any("cdn.plot.ly" in src for src in _script_srcs(cdn))
    assert any(src == "plotly.min.js" for src in _script_srcs(directory_html))
    assert not any("cdn.plot.ly" in src for src in _script_srcs(directory_html))
    assert "Plotly.newPlot" in directory_html


def test_fragment_has_no_document_wrapper_and_no_bundled_plotly():
    figure = _figure()
    plan = _plan()
    first = interactive_fragment(figure, div_id="fragment_one", plan=plan)
    second = interactive_fragment(figure, div_id="fragment_two", plan=plan)

    for html, identifier in ((first, "fragment_one"), (second, "fragment_two")):
        assert not re.search(r"<html[\s>]", html, re.IGNORECASE)
        assert not re.search(r"<body[\s>]", html, re.IGNORECASE)
        assert _script_srcs(html) == []
        assert "Plotly.newPlot" not in html
        assert f'MatterVis.mount(document.getElementById("{identifier}")' in html
        assert EXPORT_SCHEMA in html
        assert "function attachStandaloneCompass" not in html

    encoded = first.split("MatterVis.mount(", 1)[1]
    encoded = encoded.split(",", 1)[1].rsplit(");", 1)[0]
    payload = json.loads(encoded)
    assert payload["schema"] == EXPORT_SCHEMA
    assert payload["style"]["representation"] == "ball_stick"
    assert payload["camera"]["schema"] == CAMERA_SCHEMA
    assert payload["figure"]["data"][0]["hoverinfo"] == "name"


def test_host_page_loads_plotly_and_the_helper_once():
    pytest.importorskip("plotly")
    from plotly.offline import get_plotlyjs

    figure = _figure()
    fragments = [
        interactive_fragment(figure, div_id="panel_a"),
        interactive_fragment(figure, div_id="panel_b"),
    ]
    page = compose_host_page(fragments, include_plotlyjs=True)
    bundle = get_plotlyjs()

    assert page.count(bundle[:240]) == 1
    assert len(page) < len(bundle) * 2
    assert page.count("function attachStandaloneCompass") == 1
    assert page.count("MatterVis.mount(") == 2
    assert _script_srcs(page) == []
    assert not any("cdn.plot.ly" in src for src in _script_srcs(page))
    assert "<html" in page.lower()

    directory_page = compose_host_page(fragments, include_plotlyjs="directory")
    assert _script_srcs(directory_page) == ["plotly.min.js"]
    assert "function attachStandaloneCompass" in directory_page
    assert bundle[:240] not in directory_page


def test_shared_assets_are_local_files(tmp_path):
    pytest.importorskip("plotly")
    written = write_shared_interactive_assets(tmp_path)

    plotly_js = written["plotly"].read_text(encoding="utf-8")
    helper = written["helper"].read_text(encoding="utf-8")
    assert written["plotly"].name == "plotly.min.js"
    assert "Plotly" in plotly_js
    assert helper == interactive_helper_script()
    assert "MatterVis" in helper
    assert CAMERA_SCHEMA in helper
    assert STYLE_SCHEMA in helper
    assert not (tmp_path / "index.html").exists()


def test_host_api_node_contract():
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is needed to execute the interactive host contract")
    script = Path(__file__).with_name("interactive_host_contract.js")
    result = subprocess.run(
        [
            node,
            str(script),
            str(ASSETS / "standalone_compass.js"),
            str(ASSETS / "interactive_host.js"),
        ],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, (result.stderr or result.stdout)[-4000:]
