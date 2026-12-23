from __future__ import annotations

import base64
from contextlib import nullcontext
from types import SimpleNamespace

import matplotlib.pyplot as plt
import numpy as np
import pytest
from dash import no_update

from mat_viewer.app import callbacks_view, create_app
from mat_viewer.app.backend_camera import _plotly_camera
from mat_viewer.app.backend import ViewerBackend


def _scene() -> dict:
    return {
        "draw_atoms": [
            {"cart": np.array([0.0, 0.0, 0.0])},
            {"cart": np.array([1.0, 0.0, 0.0])},
        ],
        "bonds": [],
        "M": np.eye(3),
        "cell": SimpleNamespace(),
        "view_direction": np.array([0.0, 0.0, 1.0]),
        "up": np.array([0.0, 1.0, 0.0]),
    }


def test_flat_ortep_figure_has_camera_anchor_and_image(monkeypatch, tmp_path):
    seen: list[np.ndarray] = []

    def fake_render(scene, _style):
        seen.append(np.asarray(scene["view_direction"], dtype=float))
        return plt.figure()

    monkeypatch.setattr("mat_viewer.ortep.flat_render.render_ortep_flat", fake_render)
    backend = ViewerBackend(preset_path=str(tmp_path / "preset.json"), root_dir=str(tmp_path))
    try:
        # Use the same public render entry point as the viewer.  Supplying a
        # tiny scene keeps this assertion independent of the catalog loader
        # while still exercising style resolution and the figure cache path.
        backend.scene_for_state = lambda _state=None: _scene()
        state = backend.get_state()
        state.update(
            {
                "material": "flat",
                "style": "ortep",
                "camera": _plotly_camera(
                    {
                        "eye": {"x": 1.0, "y": 0.0, "z": 0.0},
                        "center": {"x": 0.0, "y": 0.0, "z": 0.0},
                        "up": {"x": 0.0, "y": 0.0, "z": 1.0},
                    }
                ),
            }
        )
        figure, _ = backend.figure_for_state(state)
        payload = figure.to_plotly_json()
    finally:
        backend.close()

    assert payload["layout"]["scene"]["dragmode"] == "orbit"
    assert payload["layout"]["scene"]["uirevision"]
    assert any(trace.get("type") == "scatter3d" for trace in payload["data"])
    assert payload["layout"]["images"]
    assert seen and np.allclose(seen[0], [1.0, 0.0, 0.0])


def test_flat_ortep_cache_key_includes_camera(tmp_path):
    backend = ViewerBackend(preset_path=str(tmp_path / "preset.json"), root_dir=str(tmp_path))
    try:
        state = backend.get_state()
        state.update({"material": "flat", "style": "ortep"})
        first = dict(state)
        second = dict(state)
        first["camera"] = {"eye": {"x": 1.0, "y": 0.0, "z": 0.0}}
        second["camera"] = {"eye": {"x": 0.0, "y": 1.0, "z": 0.0}}
        assert backend._figure_state_cache_key(first) != backend._figure_state_cache_key(second)
    finally:
        backend.close()


def test_flat_ortep_camera_drag_replaces_cached_embedded_image(monkeypatch, tmp_path):
    """A camera orbit must invalidate the cached publication image.

    Drive the same state/cache path used by the viewer after the camera
    capture callback commits a relayout.  Calling ``_flat_ortep_figure``
    directly would always render afresh and would therefore miss a stale
    figure-cache key that dropped the camera.
    """

    seen: list[np.ndarray] = []

    def fake_render(scene, _style):
        figure, axis = plt.subplots(figsize=(2, 2))
        direction = np.asarray(scene["view_direction"], dtype=float)
        seen.append(direction.copy())
        axis.plot([0.0, direction[0]], [0.0, direction[1]], linewidth=3.0)
        axis.set_xlim(-1.0, 1.0)
        axis.set_ylim(-1.0, 1.0)
        axis.axis("off")
        return figure

    monkeypatch.setattr("mat_viewer.ortep.flat_render.render_ortep_flat", fake_render)
    backend = ViewerBackend(preset_path=str(tmp_path / "preset.json"), root_dir=str(tmp_path))
    try:
        # Count only the synchronous ``figure_for_state`` renders. The
        # commit-time worker would rasterize the same cameras again.
        backend._render_worker.request_figure_build = lambda *args, **kwargs: False
        # Keep the test focused on cache/state behaviour while using a tiny
        # deterministic scene in place of the catalog structure.
        backend.scene_for_state = lambda _state=None: _scene()
        camera_a = _plotly_camera(
            {
                "eye": {"x": 1.0, "y": 0.0, "z": 0.0},
                "center": {"x": 0.0, "y": 0.0, "z": 0.0},
                "up": {"x": 0.0, "y": 0.0, "z": 1.0},
            }
        )
        camera_b = _plotly_camera(
            {
                "eye": {"x": 0.0, "y": 1.0, "z": 0.0},
                "center": {"x": 0.0, "y": 0.0, "z": 0.0},
                "up": {"x": 0.0, "y": 0.0, "z": 1.0},
            }
        )
        backend.patch_state(
            {"material": "flat", "style": "ortep", "camera": camera_a},
            broadcast=False,
        )
        first, _ = backend.figure_for_state(backend.get_state())

        # This mirrors ``callbacks_view.capture_camera`` committing a browser
        # orbit through the state API before asking for the next figure.
        backend.apply_intent(
            {
                "type": "set_camera",
                "payload": {"camera": camera_b},
            }
        )
        second, _ = backend.figure_for_state(backend.get_state())
    finally:
        backend.close()

    first_payload = first.to_plotly_json()
    second_payload = second.to_plotly_json()
    assert first_payload["layout"]["images"][0]["source"] != second_payload["layout"]["images"][0]["source"]
    assert len(seen) == 2
    assert np.allclose(seen[0], [1.0, 0.0, 0.0])
    assert np.allclose(seen[1], [0.0, 1.0, 0.0])


@pytest.mark.parametrize(
    "source,has_adp",
    [
        ("tests/fixtures/scientific_io.cif", True),
        ("benchmarks/structures/molecular_water.cif", False),
    ],
)
def test_flat_ortep_download_or_missing_adp_banner(tmp_path, monkeypatch, source, has_adp):
    warning = pytest.warns(UserWarning, match="Structure contains disorder") if has_adp else nullcontext()
    with warning:
        app = create_app(
            preset_path=str(tmp_path / "preset.json"),
            root_dir=str(tmp_path),
            cif_paths=[source],
        )
    try:
        callback = next(
            spec["callback"].__wrapped__
            for spec in app.callback_map.values()
            if getattr(spec.get("callback"), "__name__", None) == "save_or_export"
        )
        backend = app.crystal_backend
        state = {**backend.get_state(), "material": "flat", "style": "ortep"}
        monkeypatch.setattr(backend, "get_state", lambda: state)
        monkeypatch.setattr(
            callbacks_view, "callback_context",
            SimpleNamespace(triggered=[{"prop_id": "export-btn.n_clicks"}]),
        )
        message, class_name, download, cif = callback(0, 1, 0)
        assert cif is no_update
        if has_adp:
            assert class_name.endswith("--success")
            assert download["filename"].endswith("_ortep.pdf") and download["base64"]
            assert message == f"Export ready: {download['filename']}"
            pdf = base64.b64decode(download["content"])
            assert pdf.startswith(b"%PDF-") and b"/Subject" in pdf
        else:
            assert class_name.endswith("--error")
            assert "no ADP data" in message
            assert download is no_update
    finally:
        app.close_extensions()
        app.crystal_backend.close()


def test_preview_batches_layers_without_dropping_disorder_or_bond_halves():
    from mat_viewer.ortep.flat_render import render_ortep_flat

    scene = _scene()
    a, b = scene["draw_atoms"]
    a.update(elem="C", uiso=0.02)
    b.update(elem="O", uiso=0.03, occ=0.5, is_disordered=True)
    scene["bonds"] = [{"i": 0, "j": 1, "start": a["cart"], "end": b["cart"]}]
    preview = render_ortep_flat(scene, {"_batch_preview": True})
    original = render_ortep_flat(scene)
    try:
        axes = preview.axes[0]
        layers = {layer.get_zorder(): layer for layer in axes.collections}
        assert len(layers[1].get_segments()) == 2
        assert len(layers[2].get_paths()) == 1
        assert len(layers[4].get_paths()) == 2
        assert layers[4].get_linestyles()[1][1] is not None
        assert len(original.axes[0].patches) == 3
        assert len(original.axes[0].lines) == 2
        assert not axes.lines and not axes.patches
        preview.canvas.draw()
    finally:
        plt.close(preview)
        plt.close(original)


def test_scene_callbacks_only_receive_compact_figure_state(tmp_path):
    app = create_app(preset_path=str(tmp_path / "preset.json"), root_dir=str(tmp_path))
    try:
        states = [
            (entry["id"], entry["property"])
            for callback in app.callback_map.values() if "callback" in callback
            for entry in callback["state"]
        ]
        assert ("crystal-graph", "figure") not in states
        assert states.count(("mounted-figure-info", "data")) == 2
    finally:
        app.crystal_backend.close()
