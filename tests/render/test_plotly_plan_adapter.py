from __future__ import annotations

from dataclasses import replace

import numpy as np
import pytest

from mat_viewer.render.contracts import (
    CameraSpec,
    LinePrimitive,
    RenderPlan,
    TextPrimitive,
    TriangleMeshPrimitive,
    ViewportPlan,
)
from mat_viewer.render.plotly import build_figure, render


def _plan() -> RenderPlan:
    mesh = TriangleMeshPrimitive(
        "triangle",
        vertices=np.asarray([[0, 0, 0], [1, 0, 0], [0, 1, 0]], dtype=float),
        triangles=np.asarray([[0, 1, 2]], dtype=np.int64),
        rgba=(1.0, 0.0, 0.0, 0.6),
    )
    line = LinePrimitive(
        "line",
        segments=np.asarray([[[0, 0, 0], [0, 0, 1]]], dtype=float),
    )
    text = TextPrimitive("label", (0.0, 0.0, 1.0), "A")
    viewport = ViewportPlan(
        "main",
        camera=CameraSpec.looking_along((0, 0, 1), up=(0, 1, 0)),
        primitives=(mesh, line, text),
    )
    return RenderPlan(
        width=320,
        height=240,
        background=(1.0, 1.0, 1.0, 1.0),
        viewports=(viewport,),
    )


def test_plotly_adapter_consumes_render_plan_and_writes_html(tmp_path) -> None:
    pytest.importorskip("plotly")
    output = tmp_path / "figure.html"

    result = render(_plan(), output)

    assert result.backend == "plotly"
    assert result.format == "html"
    assert output.read_text(encoding="utf-8").lower().find("plotly") >= 0
    assert result.output_sha256


def test_plotly_adapter_preserves_static_failure_without_fallback(monkeypatch) -> None:
    pio = pytest.importorskip("plotly.io")
    monkeypatch.setattr(
        pio,
        "to_image",
        lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("no chrome")),
    )

    with pytest.raises(RuntimeError, match="no fallback was attempted.*no chrome"):
        render(_plan(), "figure.png")


def test_plotly_figure_has_one_trace_per_backend_neutral_primitive() -> None:
    pytest.importorskip("plotly")

    figure = build_figure(_plan())

    assert [trace.name for trace in figure.data] == ["triangle", "line", "label"]


def test_batch_meshes_preserves_geometry_hover_and_visibility():
    pytest.importorskip("plotly")
    plan = _plan()
    view, = plan.viewports
    mesh, line, label = view.primitives
    meshes = tuple(
        replace(mesh, semantic_id=f"{kind}:{idx}", vertices=mesh.vertices + idx,
                rgba=(1., 0., 0., 1.), metadata={"kind": kind, "mv_minor": minor})
        for idx, (kind, minor) in enumerate([
            ("atom", False), ("bond", False), ("atom", True),
            ("atom", False), ("bond", False), ("atom", True),
        ])
    )
    plan = replace(plan, viewports=(replace(view, primitives=(*meshes, line, label)),))
    before = plan.fingerprint()
    original = build_figure(plan, interactive=True)
    figure = build_figure(plan, interactive=True, batch_meshes=True)
    assert plan.fingerprint() == before
    assert len(original.data) == 8
    assert len(figure.data) == 5
    assert figure.layout.scene == original.layout.scene
    assert len({t.uid for t in figure.data}) == 5
    assert [t.name for t in figure.data[-2:]] == ["line", "label"]
    for i, trace in enumerate(figure.data[:3]):
        first, second = meshes[i], meshes[i + 3]
        assert trace.meta["mv_role"] == first.metadata["kind"]
        assert trace.meta["mv_minor"] is first.metadata["mv_minor"]
        assert list(trace.text) == [first.semantic_id] * 3 + [second.semantic_id] * 3
        assert [tuple(r) for r in trace.meta["mv_vertex_ranges"]] == [
            (first.semantic_id, 0, 3), (second.semantic_id, 3, 6)]
        np.testing.assert_array_equal(np.column_stack([trace.x, trace.y, trace.z]),
                                      np.vstack([first.vertices, second.vertices]))
        np.testing.assert_array_equal(np.column_stack([trace.i, trace.j, trace.k]),
                                      [[0, 1, 2], [3, 4, 5]])


def test_batch_meshes_keeps_material_and_special_traces_separate():
    pytest.importorskip("plotly")
    plan = _plan()
    view, = plan.viewports
    atom = replace(view.primitives[0], rgba=(1., 0., 0., 1.), metadata={"kind": "atom"})
    items = (
        atom, replace(atom, rgba=(0., 0., 1., 1.)),
        replace(atom, vertex_normals=np.ones((3, 3))),
        replace(atom, metadata={"kind": "atom", "mv_role": "vector"}),
        *[replace(atom, vertex_colors=np.eye(3)) for _ in range(2)],
    )
    primitives = tuple(replace(m, semantic_id=f"atom:{i}") for i, m in enumerate(items))
    plan = replace(plan, viewports=(replace(view, primitives=primitives),))
    assert build_figure(plan, batch_meshes=True).to_json() == build_figure(plan).to_json()
    colored = replace(plan, metadata={"atom_property_color": {"name": "charge"}})
    # The property renderer owns its own grouping and colour scale.
    from mat_viewer.render.plotly import _viewport_traces
    kwargs = {"scene": "scene", "property_active": True}
    for batch in (False, True):
        traces = _viewport_traces(colored.viewports[0], batch_meshes=batch, **kwargs)
        assert all("mv_vertex_ranges" not in trace.meta for trace in traces)


@pytest.mark.parametrize("kind", ["atom", "bond"])
def test_batch_meshes_groups_translucent_by_alpha_and_minor(kind):
    pytest.importorskip("plotly")
    plan = _plan()
    view, = plan.viewports
    base = view.primitives[0]
    cases = [(0.5, False), (0.25, False), (0.5, True)]
    primitives = tuple(
        replace(base, semantic_id=f"{kind}:{i}:{copy}", rgba=(1., 0., 0., alpha),
                metadata={"kind": kind, "mv_minor": minor})
        for copy in range(2) for i, (alpha, minor) in enumerate(cases)
    )
    plan = replace(plan, viewports=(replace(view, primitives=primitives),))
    traces = build_figure(plan, batch_meshes=True).data
    assert [(t.opacity, t.meta["mv_minor"]) for t in traces] == cases
    for i, trace in enumerate(traces):
        assert trace.color == "rgba(255,0,0,1)"
        assert [r[0] for r in trace.meta["mv_vertex_ranges"]] == [
            f"{kind}:{i}:0", f"{kind}:{i}:1"]


def test_batch_meshes_warns_with_property_colouring(tmp_path):
    pytest.importorskip("plotly")
    from mat_viewer.render.plotly import render as plotly_render

    plan = replace(_plan(), metadata={"atom_property_color": {"name": "charge"}})

    def batch_warnings(value, batch):
        result = plotly_render(value, output=tmp_path / "view.html", batch_meshes=batch)
        return [text for text in result.warnings if "batch_meshes" in text]

    warning, = batch_warnings(plan, True)
    assert "atom property colouring" in warning
    assert not batch_warnings(plan, False)
    assert not batch_warnings(_plan(), True)


def test_batch_meshes_requires_html(tmp_path):
    from mat_viewer.agent import render as agent_render

    with pytest.raises(ValueError, match="Plotly HTML"):
        agent_render(_plan(), output=tmp_path / "ignored.png", batch_meshes=True)


def test_batch_periodic_fade_uses_exact_step_opacity_and_bond_role():
    pytest.importorskip("plotly")
    plan = _plan()
    view, = plan.viewports
    base = view.primitives[0]
    metadata = {"kind": "periodic_fade_stub", "mv_role": "bond", "mv_minor": True}
    steps = (0.75, 0.74999999)
    pieces = tuple(
        replace(base, semantic_id=f"periodic_fade:{stub}:{i}", rgba=(1., 0., 0., alpha),
                metadata=metadata, double_sided=False)
        for stub in range(3) for i, alpha in enumerate(steps)
    )
    plan = replace(plan, viewports=(replace(view, primitives=pieces),))
    traces = build_figure(plan, batch_meshes=True).data
    assert tuple(t.opacity for t in traces) == steps
    for trace in traces:
        assert trace.meta["mv_role"] == "bond" and trace.meta["mv_minor"]
        assert trace.color == "rgba(255,0,0,1)"
        assert len(trace.meta["mv_vertex_ranges"]) == 3


def test_batch_meshes_cli_preflight(tmp_path, capsys):
    import json
    from mat_viewer.cli import main

    pytest.importorskip("plotly")
    args = ["render", str(tmp_path / "unused.cif"), "--check", "--json", "--batch-meshes"]
    main([*args, "--backend", "plotly", "-o", str(tmp_path / "view.html")])
    assert json.loads(capsys.readouterr().out)["render"]["batch_meshes"]
    with pytest.raises(SystemExit):
        main([*args, "--backend", "cpu", "-o", str(tmp_path / "view.png")])
    assert "--batch-meshes" in capsys.readouterr().out


def test_plotly_trace_uids_are_css_safe_for_react_updates() -> None:
    pytest.importorskip("plotly")
    import re

    figure = build_figure(_plan())
    uids = [str(trace.uid) for trace in figure.data]
    assert uids
    assert all(re.fullmatch(r"[A-Za-z_-][A-Za-z0-9_-]*", uid) for uid in uids)
    assert all(":" not in uid for uid in uids)


def test_plotly_layout_uses_explicit_target_direction_and_ranges() -> None:
    pytest.importorskip("plotly")
    target = np.asarray([10.0, -4.0, 2.0])
    mesh = TriangleMeshPrimitive(
        "offset",
        vertices=np.asarray(
            [target + [-1, 0, 0], target + [1, 0, 0], target + [0, 1, 0]],
            dtype=float,
        ),
        triangles=np.asarray([[0, 1, 2]], dtype=np.int64),
    )
    camera = CameraSpec(
        position=tuple(target + [0.0, 0.0, 8.0]),
        target=tuple(target),
        up=(0.0, 1.0, 0.0),
        projection="orthographic",
        ortho_scale=3.0,
    )
    plan = RenderPlan(
        width=400,
        height=200,
        background=(1.0, 1.0, 1.0, 1.0),
        viewports=(ViewportPlan("main", camera=camera, primitives=(mesh,)),),
    )

    scene = build_figure(plan).layout.scene
    range_centres = np.asarray(
        [
            np.mean(scene.xaxis.range),
            np.mean(scene.yaxis.range),
            np.mean(scene.zaxis.range),
        ]
    )
    eye = np.asarray([scene.camera.eye.x, scene.camera.eye.y, scene.camera.eye.z])
    assert np.allclose(range_centres, target)
    assert scene.xaxis.autorange is False
    assert scene.yaxis.autorange is False
    assert scene.zaxis.autorange is False
    assert np.allclose(eye[:2], 0.0)
    assert eye[2] > 0.0


def test_plotly_figure_paints_requested_lattice_compass() -> None:
    pytest.importorskip("plotly")
    base = _plan()
    plan = RenderPlan(
        width=base.width,
        height=base.height,
        background=base.background,
        viewports=base.viewports,
        metadata={
            "lattice_compass": {
                "visible": True,
                "matrix": np.eye(3).tolist(),
                "labels": ["a", "b", "c"],
                "colors": ["#C7372F", "#22A660", "#2E86C1"],
            }
        },
    )

    figure = build_figure(plan)
    assert len(figure.layout.annotations) == 5
    assert len(figure.layout.shapes) == 1


def test_plotly_html_uses_live_lattice_compass(tmp_path) -> None:
    pytest.importorskip("plotly")
    base = _plan()
    plan = RenderPlan(
        width=base.width,
        height=base.height,
        background=base.background,
        viewports=base.viewports,
        metadata={
            "lattice_compass": {
                "visible": True,
                "matrix": np.eye(3).tolist(),
                "labels": ["a", "b", "c"],
                "colors": ["#C7372F", "#22A660", "#2E86C1"],
            }
        },
    )
    output = tmp_path / "interactive.html"

    render(plan, output)

    html = output.read_text(encoding="utf-8")
    assert "data-mattervis-compass" in html
    assert "__mvStandaloneCompass" in html
    assert '"compass":{' in html


def _atoms(count: int) -> RenderPlan:
    """A plan with ``count`` batchable atoms, plus one line and one label."""

    plan = _plan()
    view, = plan.viewports
    mesh, line, label = view.primitives
    atoms = tuple(
        replace(mesh, semantic_id=f"atom:{i}", metadata={"kind": "atom"})
        for i in range(count)
    )
    return replace(plan, viewports=(replace(view, primitives=(*atoms, line, label)),))


def _html_traces(plan, monkeypatch, **kwargs):
    """Render ``plan`` and return the result and the figure's trace names."""

    from mat_viewer.render import plotly as adapter

    names = []

    def document(figure, **_):
        names.extend(trace.name for trace in figure.data)
        return figure.to_json().encode()

    monkeypatch.setattr(adapter, "interactive_document", document)
    return render(plan, **kwargs), names


@pytest.mark.parametrize("count, requested, batched", [
    (3, None, False),
    (4, None, True),
    (3, True, True),
    (4, False, False),
])
def test_batch_meshes_default_follows_mesh_count(monkeypatch, count, requested, batched):
    pytest.importorskip("plotly")
    from mat_viewer.render import plotly as adapter

    monkeypatch.setattr(adapter, "AUTO_BATCH_MIN_MESHES", 4)
    plan = _atoms(count)
    kwargs = {} if requested is None else {"batch_meshes": requested}
    result, names = _html_traces(plan, monkeypatch, **kwargs)

    assert result.metadata["batch_meshes"] is batched
    assert len(names) == (3 if batched else count + 2)
    assert not [text for text in result.warnings if "batch_meshes" in text]
    expected = build_figure(plan, interactive=True, batch_meshes=batched)
    assert result.data == expected.to_json().encode()


def test_batch_meshes_default_at_the_real_threshold(monkeypatch):
    pytest.importorskip("plotly")
    from mat_viewer.render.plotly import AUTO_BATCH_MIN_MESHES, _auto_batch

    assert not _auto_batch(_atoms(AUTO_BATCH_MIN_MESHES - 1))
    result, names = _html_traces(_atoms(AUTO_BATCH_MIN_MESHES), monkeypatch)
    assert result.metadata["batch_meshes"] is True
    assert names == ["atom", "line", "label"]
    assert len(build_figure(_atoms(AUTO_BATCH_MIN_MESHES)).data) == AUTO_BATCH_MIN_MESHES + 2


def test_batch_meshes_default_skips_property_colouring(monkeypatch):
    pytest.importorskip("plotly")
    from mat_viewer.render import plotly as adapter

    monkeypatch.setattr(adapter, "AUTO_BATCH_MIN_MESHES", 1)
    plan = replace(_atoms(2), metadata={"atom_property_color": {"name": "charge"}})
    result, _ = _html_traces(plan, monkeypatch)

    assert result.metadata["batch_meshes"] is False
    assert not [text for text in result.warnings if "batch_meshes" in text]


@pytest.mark.parametrize("suffix", ["png", "svg"])
def test_batch_meshes_default_leaves_static_plotly_output_alone(tmp_path, monkeypatch, suffix):
    pio = pytest.importorskip("plotly.io")
    from mat_viewer.render import plotly as adapter

    monkeypatch.setattr(adapter, "AUTO_BATCH_MIN_MESHES", 1)
    counts = []

    def image(figure, **_):
        counts.append(len(figure.data))
        return b"<svg/>"

    monkeypatch.setattr(pio, "to_image", image)
    monkeypatch.setattr("mat_viewer.render.export.tag_plotly_png", lambda data, _: data)
    result = render(_atoms(3), tmp_path / f"view.{suffix}")

    assert counts == [5]
    assert result.metadata["batch_meshes"] is False


def test_batch_meshes_default_is_accepted_by_the_cpu_backend(tmp_path):
    from mat_viewer.agent import render as agent_render

    result = agent_render(_atoms(2), output=tmp_path / "view.png")

    assert result.backend == "cpu"
    assert "batch_meshes" not in result.metadata


@pytest.mark.parametrize("flags, requested", [
    ([], "auto"),
    (["--batch-meshes"], True),
    (["--no-batch-meshes"], False),
])
def test_batch_meshes_cli_check_reports_request(tmp_path, capsys, flags, requested):
    import json
    from mat_viewer.cli import main

    pytest.importorskip("plotly")
    main(["render", str(tmp_path / "unused.cif"), "--check", "--json", *flags,
          "--backend", "plotly", "-o", str(tmp_path / "view.html")])
    assert json.loads(capsys.readouterr().out)["render"]["batch_meshes"] == requested


@pytest.mark.parametrize("flags", [[], ["--no-batch-meshes"]])
def test_batch_meshes_cli_default_and_opt_out_fit_any_backend(tmp_path, capsys, flags):
    import json
    from mat_viewer.cli import main

    main(["render", str(tmp_path / "unused.cif"), "--check", "--json", *flags,
          "-o", str(tmp_path / "view.png")])
    assert not json.loads(capsys.readouterr().out)["warnings"]
