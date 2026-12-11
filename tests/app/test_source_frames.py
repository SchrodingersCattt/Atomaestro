"""Source-frame selection for multi-frame inputs in the Dash viewer (issue 328).

Fixtures are synthetic: a carbon pair whose separation changes per frame,
and a two-structure Mercury document of isolated helium. Source frames are
stored structures of the input, not Plotly paint frames or camera frames.
"""

from __future__ import annotations

import gzip
import math
import threading
import time
from contextlib import contextmanager

import numpy as np
import pytest
from ase import Atoms
from ase.io import write
from dash import no_update

from _layout_helpers import find_component
from mat_viewer.api import handle_ws_message
from mat_viewer.app import create_app
from mat_viewer.app.backend_frames import StaleSourceFrame
from mat_viewer.app.callbacks_frames import (
    PANEL_OUTPUTS,
    commit_frame_request,
    refresh_frame_panel,
)
from mat_viewer.app.frame_controls import frame_panel_values, frame_status_text
from mat_viewer.app.shared import ApiError
from mat_viewer.app.source_frames import SOURCE_FRAME_CACHE_LIMIT, physical_time

SEPARATIONS = (1.30, 1.40, 1.50, 1.60, 1.70, 1.80)
# Bounded waits for the concurrency test. A wait that runs out fails the
# test; the sum stays well under the suite's 60 s per-test timeout.
LOCK_WAIT_S = 10.0
JOIN_WAIT_S = 25.0
CAMERA = {
    "eye": {"x": 1.2, "y": -1.6, "z": 0.8},
    "center": {"x": 0.0, "y": 0.0, "z": 0.0},
    "up": {"x": 0.0, "y": 0.0, "z": 1.0},
}
CONTROLLER_INPUTS = {
    ("source-frame-slider", "value"),
    ("source-frame-input", "value"),
    ("source-frame-timer", "n_intervals"),
    ("source-frame-play", "n_clicks"),
}


def _write_trajectory(path, separations=SEPARATIONS, *, extra_atom_frames=()):
    frames = []
    for index, separation in enumerate(separations):
        positions = [[1.0, 1.0, 1.0], [1.0 + separation, 1.0, 1.0]]
        if index in extra_atom_frames:
            positions.append([1.0, 1.0 + separation, 1.0])
        atoms = Atoms("C" * len(positions), positions=positions, cell=[6.0, 6.0, 6.0], pbc=True)
        atoms.info["time_fs"] = 2.5 * index
        frames.append(atoms)
    write(path, frames, format="extxyz")


def _separation(bundle) -> float:
    first, second = (np.asarray(atom["cart"], dtype=float) for atom in bundle.raw_atoms[:2])
    return float(np.linalg.norm(second - first))


def _two_structure_mryx() -> bytes:
    # Independent artificial geometry: isolated helium in rectangular cells.
    def structure(i):
        return f"""<item><value type="GraphicsCrystal">
        <value type="ConcreteCrystalStructure"><cell><value>
        <a><value>{6 + i}</value></a><b><value>8</value></b><c><value>10</value></c>
        <alpha><value>{math.pi / 2}</value></alpha>
        <beta><value>{math.pi / 2}</value></beta>
        <gamma><value>{math.pi / 2}</value></gamma>
        </value></cell><molecule><value type="Molecule3d"><atoms><item>
        <serial_number>301</serial_number><value type="Atom3d"><label>He47</label>
        <element><code>8100</code></element><site><value>
        <fractional><vector type="Container"><item>0.2</item><item>0.4</item><item>0.6</item></vector></fractional>
        <uncertain_value><value>0.23</value></uncertain_value>
        </value></site></value></item></atoms></value></molecule>
        </value></value></item>"""

    xml = "<All><graphics_crystal>" + structure(0) + structure(1) + "</graphics_crystal></All>"
    return gzip.compress(xml.encode(), mtime=0)


def _app(tmp_path, path):
    return create_app(
        preset_path=str(tmp_path / "preset.json"),
        root_dir=str(tmp_path),
        input_path=str(path),
    )


@pytest.fixture
def trajectory_app(tmp_path, monkeypatch):
    monkeypatch.setenv("MATTERVIS_PREWARM", "0")
    path = tmp_path / "dimer.extxyz"
    _write_trajectory(path)
    app = _app(tmp_path, path)
    try:
        yield app
    finally:
        app.close_extensions()
        app.crystal_backend.close()


def test_switching_frames_moves_atoms_and_keeps_camera_and_style(trajectory_app):
    backend = trajectory_app.crystal_backend
    scene_id = backend.active_scene_id()
    info = backend.source_frame_info(scene_id)
    assert (info["index"], info["count"], info["kind"]) == (0, len(SEPARATIONS), "trajectory")
    assert info["time"]["label"] == "t = 0 fs"
    backend.patch_state({"camera": CAMERA, "atom_scale": 0.8}, scene_id=scene_id, broadcast=False)
    before = backend.get_state(scene_id)

    state = backend.set_source_frame(3, scene_id=scene_id, broadcast=False)

    bundle = backend.get_bundle(state["structure"])
    assert state["structure"] != before["structure"]
    assert bundle.frame_info["frame_index"] == 3
    assert _separation(bundle) == pytest.approx(SEPARATIONS[3])
    for key in ("eye", "center", "up"):
        assert state["camera"][key] == before["camera"][key]
    assert state["camera_revision"] == before["camera_revision"]
    assert state["atom_scale"] == pytest.approx(0.8)
    assert state["scene_label"] == before["scene_label"]
    assert state["geometry_version"] > before["geometry_version"]
    info = backend.source_frame_info(scene_id)
    assert (info["index"], info["count"]) == (3, len(SEPARATIONS))
    assert info["time"] == {
        "value": 7.5,
        "unit": "fs",
        "label": "t = 7.5 fs",
        "source": "frame_info.time_fs",
    }
    # The first frame's bundle still describes frame 0.
    assert _separation(backend.get_bundle(before["structure"])) == pytest.approx(SEPARATIONS[0])
    # Selecting the frame already shown commits nothing.
    assert backend.set_source_frame(3, scene_id=scene_id)["version"] == backend.version


def test_out_of_range_and_malformed_indices_are_rejected(trajectory_app):
    backend = trajectory_app.crystal_backend
    scene_id = backend.active_scene_id()
    count = len(SEPARATIONS)
    with pytest.raises(ValueError, match="out of range"):
        backend.set_source_frame(count, scene_id=scene_id)
    with pytest.raises(ValueError, match="out of range"):
        backend.set_source_frame(-count - 1, scene_id=scene_id)
    with pytest.raises(ValueError, match="out of range"):
        backend.set_source_frame(step=-1, scene_id=scene_id)
    for bad in (True, "two", 1.5, None):
        with pytest.raises(ValueError):
            backend.set_source_frame(bad, scene_id=scene_id)
    with pytest.raises(ValueError, match="exactly one"):
        backend.set_source_frame(1, step=1, scene_id=scene_id)
    with pytest.raises(KeyError):
        backend.set_source_frame(1, scene_id="missing-scene")
    assert backend.source_frame_info(scene_id)["index"] == 0
    backend.set_source_frame(-1, scene_id=scene_id)
    assert backend.source_frame_info(scene_id)["index"] == count - 1


def test_rest_and_websocket_intents_switch_frames(trajectory_app):
    backend = trajectory_app.crystal_backend
    scene_id = backend.active_scene_id()
    client = trajectory_app.server.test_client()

    def post(payload, **envelope):
        body = {"type": "set_source_frame", "scene_id": scene_id, "payload": payload}
        body.update(envelope)
        return client.post("/api/v2/intent", json=body)

    response = post({"index": 2})
    assert response.status_code == 200
    body = response.get_json()
    assert (body["type"], body["source_frame"]["index"]) == ("set_source_frame", 2)
    assert "scene_geometry" in body["invalidations"]
    assert backend.get_bundle(body["state"]["structure"]).frame_info["frame_index"] == 2
    # A REST write reaches the open page through the armed state poll.
    assert backend.peek_pending_state()["structure"] == body["state"]["structure"]

    stepped = post({"step": 1}).get_json()
    assert stepped["source_frame"]["index"] == 3
    unchanged = post({"step": 0}).get_json()
    assert (unchanged["source_frame"]["index"], unchanged["invalidations"]) == (3, [])

    out_of_range = post({"index": 99})
    assert out_of_range.status_code == 400
    assert "out of range" in out_of_range.get_json()["error"]
    assert post({"index": 1}, scene_id="missing-scene").status_code == 404
    stale = post({"index": 1}, base_version=-5)
    assert stale.status_code == 409
    assert backend.source_frame_info(scene_id)["index"] == 3

    result = handle_ws_message(
        backend,
        {"type": "intent", "payload": {"type": "set_source_frame", "scene_id": scene_id, "payload": {"index": 4}}},
    )
    assert result["source_frame"]["index"] == 4
    # Other intent types still reach the core reducer.
    with pytest.raises(ValueError, match="unknown intent type"):
        backend.apply_intent({"type": "not-an-intent"})


def test_frames_load_on_demand_with_a_bounded_cache(tmp_path, monkeypatch):
    from mat_viewer.loader import structure_input

    monkeypatch.setenv("MATTERVIS_PREWARM", "0")
    built: list[int] = []
    parsed: list[int] = []
    original_build = structure_input.canonicalise_atomistic_frame
    original_frames = structure_input._ase_frames

    def counting_build(frame, **kwargs):
        built.append(frame.index)
        return original_build(frame, **kwargs)

    def counting_frames(*args, **kwargs):
        for atoms in original_frames(*args, **kwargs):
            parsed.append(1)
            yield atoms

    monkeypatch.setattr(structure_input, "canonicalise_atomistic_frame", counting_build)
    monkeypatch.setattr(structure_input, "_ase_frames", counting_frames)
    count = 10
    separations = tuple(1.2 + 0.05 * index for index in range(count))
    path = tmp_path / "long.extxyz"
    _write_trajectory(path, separations)
    app = _app(tmp_path, path)
    try:
        backend = app.crystal_backend
        scene_id = backend.active_scene_id()
        assert built == [0]
        names = {0: backend.source_frame_info(scene_id)["structure"]}

        parsed.clear()
        backend.set_source_frame(2, scene_id=scene_id)
        assert built == [0, 2]
        # The reader stops at the requested frame instead of reading all ten.
        assert len(parsed) == 3
        names[2] = backend.source_frame_info(scene_id)["structure"]
        backend.set_source_frame(0, scene_id=scene_id)
        assert built == [0, 2]

        for index in range(1, count):
            backend.set_source_frame(index, scene_id=scene_id)
            names[index] = backend.source_frame_info(scene_id)["structure"]
            bundle = backend.get_bundle(names[index])
            assert _separation(bundle) == pytest.approx(separations[index])
        assert sorted(built) == sorted([0, *range(1, count)])

        retained = {names[0]} | {
            names[index] for index in range(count - SOURCE_FRAME_CACHE_LIMIT, count)
        }
        loaded = {name for name in names.values() if name in backend.bundles}
        assert loaded == retained
        for name in set(names.values()) - retained:
            assert name not in backend.structure_names

        backend.set_source_frame(1, scene_id=scene_id)
        assert built.count(1) == 2
        assert _separation(backend.get_bundle(names[1])) == pytest.approx(separations[1])
    finally:
        app.close_extensions()
        app.crystal_backend.close()


def test_frame_bound_state_resets_when_the_atom_count_changes(tmp_path, monkeypatch):
    monkeypatch.setenv("MATTERVIS_PREWARM", "0")
    path = tmp_path / "growing.extxyz"
    _write_trajectory(path, SEPARATIONS[:2], extra_atom_frames=(1,))
    app = _app(tmp_path, path)
    try:
        backend = app.crystal_backend
        scene_id = backend.active_scene_id()
        backend.patch_state(
            {"selection": {"atom_labels": ["C2"], "active_label": "C2"}},
            scene_id=scene_id,
            broadcast=False,
        )
        assert backend.get_state(scene_id)["selection"]["atom_labels"] == ["C2"]
        state = backend.set_source_frame(1, scene_id=scene_id, broadcast=False)
        assert len(backend.get_bundle(state["structure"]).raw_atoms) == 3
        assert state["selection"]["atom_labels"] == []
    finally:
        app.close_extensions()
        app.crystal_backend.close()


def test_frame_panel_layout_and_single_frame_source(trajectory_app, tmp_path, monkeypatch):
    layout = trajectory_app.layout()
    assert find_component(layout, "source-frame-panel").hidden is False
    slider = find_component(layout, "source-frame-slider")
    assert (slider.min, slider.max, slider.value, slider.step) == (0, len(SEPARATIONS) - 1, 0, 1)
    assert find_component(layout, "source-frame-input").max == len(SEPARATIONS) - 1
    assert find_component(layout, "source-frame-title").children == "Trajectory frame"
    assert find_component(layout, "source-frame-play-row").hidden is False
    assert find_component(layout, "source-frame-timer").disabled is True
    assert find_component(layout, "source-frame-status").children == "Index 0 · 6 frames · t = 0 fs"

    monkeypatch.setenv("MATTERVIS_PREWARM", "0")
    single_dir = tmp_path / "single"
    single_dir.mkdir()
    path = single_dir / "single.extxyz"
    _write_trajectory(path, SEPARATIONS[:1])
    app = _app(single_dir, path)
    try:
        backend = app.crystal_backend
        assert backend.source_frame_info(backend.active_scene_id()) is None
        assert find_component(app.layout(), "source-frame-panel").hidden is True
        with pytest.raises(ValueError, match="multi-frame"):
            backend.set_source_frame(0)
    finally:
        app.close_extensions()
        app.crystal_backend.close()


def test_dash_commit_and_panel_refresh(trajectory_app):
    backend = trajectory_app.crystal_backend
    scene_id = backend.active_scene_id()

    state, ack, error = commit_frame_request(backend, {"scene_id": scene_id, "index": 4, "seq": 1}, scene_id)
    assert error == ""
    assert (ack["seq"], ack["ok"], ack["index"]) == (1, True, 4)
    assert ack["geometry_version"] == state["geometry_version"]
    assert backend.get_bundle(state["structure"]).frame_info["frame_index"] == 4

    hidden_tab = commit_frame_request(backend, {"scene_id": scene_id, "index": 5, "seq": 2}, "other-tab")
    assert hidden_tab[0] is no_update
    assert hidden_tab[1]["index"] == 5

    failed = commit_frame_request(backend, {"scene_id": scene_id, "index": 99, "seq": 3}, scene_id)
    assert failed[0] is no_update
    assert (failed[1]["seq"], failed[1]["ok"]) == (3, False)
    assert "out of range" in failed[2]
    assert commit_frame_request(backend, None, scene_id) == (no_update,) * 3

    values = refresh_frame_panel(backend, scene_id, None)
    outputs = dict(zip(PANEL_OUTPUTS, values))
    store = {"scene_id": scene_id, "index": 5, "count": len(SEPARATIONS), "kind": "trajectory"}
    assert outputs[("source-frame-store", "data")] == store
    assert outputs[("source-frame-slider", "value")] == 5
    assert outputs[("source-frame-panel", "hidden")] is False
    assert all(item is no_update for item in refresh_frame_panel(backend, scene_id, store, 5, 5))
    # A request still in flight keeps the slider where the user put it.
    in_flight = refresh_frame_panel(
        backend, scene_id, None, 2, 2, {"scene_id": scene_id, "seq": 9}, {"seq": 8}
    )
    assert all(item is no_update for item in in_flight)
    single = dict(zip(PANEL_OUTPUTS, refresh_frame_panel(backend, "missing-scene", store)))
    assert single[("source-frame-panel", "hidden")] is True
    assert single[("source-frame-store", "data")] is None


def test_frame_callbacks_do_not_feed_back_into_the_controller(trajectory_app):
    """The commit writes ``agent-state-store``; the panel must not read it.

    Otherwise slider -> request -> state -> panel -> slider is a callback
    cycle that Dash reports as a dependency error.
    """
    edges: dict[tuple[str, str], set[tuple[str, str]]] = {}
    for spec in trajectory_app.callback_map.values():
        outputs = spec["output"] if isinstance(spec["output"], list) else [spec["output"]]
        targets = {
            (output.component_id, output.component_property)
            for output in outputs
            if isinstance(output.component_id, str)
        }
        for item in spec.get("inputs", []):
            component = item.get("id")
            if isinstance(component, str) and not component.startswith("{"):
                edges.setdefault((component, item.get("property")), set()).update(targets)
    reached: set[tuple[str, str]] = set()
    stack = [("source-frame-request", "data")]
    while stack:
        node = stack.pop()
        if node in reached:
            continue
        reached.add(node)
        stack.extend(edges.get(node, ()))
    assert ("agent-state-store", "data") in reached
    assert not reached & CONTROLLER_INPUTS


# pytest.warns re-emits unmatched warnings from this module, where the
# repository's ASE-module-only filter for this upstream warning cannot match.
@pytest.mark.filterwarnings(
    r"ignore:Setting the shape on a NumPy array has been deprecated in NumPy 2\.5\.:DeprecationWarning"
)
def test_mercury_document_structures_are_selected_by_document_index(tmp_path):
    from mat_viewer.app import ViewerBackend
    from mat_viewer.presets import default_preset_path

    backend = ViewerBackend(preset_path=default_preset_path(), root_dir=str(tmp_path))
    backend._upload_sync_mode = True
    try:
        with pytest.warns(UserWarning, match="MRYX"):
            first = backend.add_uploaded_file_bytes(_two_structure_mryx(), "document.mryx")
        scene_id = backend.upload_scene_id(first)
        info = backend.source_frame_info(scene_id)
        assert (info["kind"], info["count"], info["index"]) == ("document", 2, 0)
        assert (info["time"], info["step"]) == (None, None)
        panel = dict(zip(PANEL_OUTPUTS, frame_panel_values(info)))
        assert panel[("source-frame-play-row", "hidden")] is True
        assert panel[("source-frame-title", "children")] == "Stored structure"

        with pytest.warns(UserWarning, match="MRYX"):
            state = backend.set_source_frame(1, scene_id=scene_id, broadcast=False)
        second = backend.get_bundle(state["structure"])
        assert second is not first
        assert second.frame_info["mryx"]["structure_index"] == 1
        assert second.raw_atoms[0]["label"] == "He47"
        np.testing.assert_allclose(second.M, np.diag([7, 8, 10]))
        scene = backend.scene_for_state(state)
        assert scene["source_structure_count"] == 2
        assert "input_diagnostics" in scene
        info = backend.source_frame_info(scene_id)
        assert info["index"] == 1 and info["time"] is None
        assert "not a time series" in frame_status_text(info)

        # The uploaded first structure keeps its name and stays loaded.
        state = backend.set_source_frame(0, scene_id=scene_id, broadcast=False)
        assert backend.get_bundle(state["structure"]) is first
    finally:
        backend.close()


def test_time_labels_come_only_from_source_metadata():
    assert physical_time({"time_ps": 1.5})["label"] == "t = 1.5 ps"
    assert physical_time({"time_fs": 0})["unit"] == "fs"
    assert physical_time({"timestep": 1000}) is None
    assert physical_time({"frame_index": 3}) is None
    assert physical_time({"mryx": {"structure_index": 1}}) is None
    base = {"index": 1, "count": 3, "kind": "trajectory", "time": None}
    assert frame_status_text({**base, "step": 1000}) == "Index 1 · 3 frames · step 1000"
    assert frame_status_text({**base, "step": None}) == (
        "Index 1 · 3 frames · no time recorded in the source"
    )


def _frame_intent(scene_id, payload, **envelope):
    return {"type": "set_source_frame", "scene_id": scene_id, "payload": payload, **envelope}


def test_noop_frame_intent_obeys_the_intent_ordering_contract(trajectory_app):
    backend = trajectory_app.crystal_backend
    scene_id = backend.active_scene_id()
    version = backend.version

    for payload in ({"step": 0}, {"index": 0}):
        with pytest.raises(ApiError, match="stale intent base_version") as stale:
            backend.apply_intent(_frame_intent(scene_id, payload, base_version=version + 1))
        assert stale.value.status_code == 409

    result = backend.apply_intent(
        _frame_intent(scene_id, {"step": 0}, base_version=version, client_id="page", client_seq=5),
        broadcast=False,
    )
    assert (result["ok"], result["invalidations"], result["version"]) == (True, [], version)
    assert result["source_frame"]["index"] == 0

    # The no-op recorded sequence 5: a replay or an older sequence is
    # refused for a frame intent and for any other intent of that client.
    for seq in (5, 4):
        with pytest.raises(ApiError, match="out-of-order") as replay:
            backend.apply_intent(_frame_intent(scene_id, {"index": 0}, client_id="page", client_seq=seq))
        assert replay.value.status_code == 409
        with pytest.raises(ApiError, match="out-of-order"):
            backend.apply_intent(
                {"type": "set_style", "client_id": "page", "client_seq": seq, "payload": {"atom_scale": 0.9}}
            )
    # Another client's sequence is independent.
    other = backend.apply_intent(_frame_intent(scene_id, {"step": 0}, client_id="other", client_seq=1))
    assert other["ok"] is True
    later = backend.apply_intent(_frame_intent(scene_id, {"step": 0}, client_id="page", client_seq=6))
    assert later["ok"] is True
    assert backend.version == version
    assert backend.source_frame_info(scene_id)["index"] == 0


def _add_second_trajectory(backend, tmp_path):
    """Register another multi-frame input whose structure a scene can switch to."""
    from mat_viewer.loader.structure_input import load_structure_input

    path = tmp_path / "other.extxyz"
    _write_trajectory(path, (2.0, 2.1, 2.2))
    loaded = load_structure_input(str(path), frame_indices=[0])
    bundle = loaded.frames[0].bundle
    with backend._lock:
        backend.bundles[bundle.name] = bundle
        if bundle.name not in backend.structure_names:
            backend.structure_names.append(bundle.name)
    backend.register_source_frames(bundle, loaded)
    return bundle


@pytest.mark.parametrize("via", ["python", "intent"])
def test_frame_loaded_for_a_replaced_source_is_dropped(trajectory_app, tmp_path, monkeypatch, via):
    backend = trajectory_app.crystal_backend
    scene_id = backend.active_scene_id()
    first = backend.get_state(scene_id)["structure"]
    source = backend.get_bundle(first)._source_frames
    other = _add_second_trajectory(backend, tmp_path)
    assert other.name != first
    real_load = backend._load_source_frame
    switched: list[dict] = []

    def load_then_switch(frame_source, frame):
        # The user picks another structure while frame 3 is being parsed.
        loaded = real_load(frame_source, frame)
        backend.commit_patch({"structure": other.name}, scene_id=scene_id, broadcast=False)
        switched.append({"state": backend.get_state(scene_id), "version": backend.version})
        return loaded

    monkeypatch.setattr(backend, "_load_source_frame", load_then_switch)
    with pytest.raises(StaleSourceFrame, match="changed while frame 3 was loading") as stale:
        if via == "python":
            backend.set_source_frame(3, scene_id=scene_id, broadcast=False)
        else:
            backend.apply_intent(
                _frame_intent(scene_id, {"index": 3}, client_id="page", client_seq=3), broadcast=False
            )
    assert stale.value.status_code == 409
    assert len(switched) == 1

    # Nothing was committed after the switch, and frame 3 was not registered.
    state = backend.get_state(scene_id)
    assert backend.version == switched[0]["version"]
    assert state["structure"] == other.name
    assert state["geometry_version"] == switched[0]["state"]["geometry_version"]
    stale_name = source.structure_name(3)
    assert stale_name not in backend.bundles
    assert stale_name not in backend.structure_names
    info = backend.source_frame_info(scene_id)
    assert (info["structure"], info["index"], info["count"]) == (other.name, 0, 3)

    if via == "intent":
        # A dropped intent does not consume its sequence; it can be resent.
        monkeypatch.setattr(backend, "_load_source_frame", real_load)
        retry = backend.apply_intent(
            _frame_intent(scene_id, {"index": 1}, client_id="page", client_seq=3), broadcast=False
        )
        assert retry["source_frame"]["index"] == 1
        assert backend.get_bundle(retry["state"]["structure"])._source_frames is other._source_frames


class _ProbedClientLocks:
    """Stand-in for the per-client intent locks that cannot wedge a test.

    ``reached`` is set once the probed thread has either taken the lock or
    found it held. A blocking acquire gives up after ``LOCK_WAIT_S`` and
    raises, so an inverted lock order fails the test instead of hanging it.
    """

    def __init__(self, probed_thread: str):
        self._lock = threading.Lock()
        self._probed = probed_thread
        self.reached = threading.Event()
        self.timed_out: list[str] = []

    @contextmanager
    def hold(self, _key):
        name = threading.current_thread().name
        acquired = self._lock.acquire(blocking=False)
        if name == self._probed:
            self.reached.set()
        if not acquired and not self._lock.acquire(timeout=LOCK_WAIT_S):
            self.timed_out.append(name)
            raise RuntimeError(f"{name} timed out waiting for the client intent lock")
        try:
            yield
        finally:
            self._lock.release()


def test_frame_and_style_intents_of_one_client_take_locks_in_one_order(trajectory_app, monkeypatch):
    """A frame commit holds the backend lock while a style intent arrives.

    With the client lock taken after the backend lock, the style intent
    would hold the client lock and wait for the backend lock while the
    frame commit waits for the client lock.
    """
    backend = trajectory_app.crystal_backend
    scene_id = backend.active_scene_id()
    probe = _ProbedClientLocks("style-intent")
    monkeypatch.setattr(backend, "_intent_client_locks", probe)
    source = backend.get_bundle(backend.get_state(scene_id)["structure"])._source_frames
    committing = threading.Event()
    missed: list[str] = []
    real_touch = source.touch

    def touch_then_wait(index):
        # Called under the backend lock just before the frame commit.
        if threading.current_thread().name == "frame-intent":
            committing.set()
            if not probe.reached.wait(LOCK_WAIT_S):
                missed.append("the style intent never reached the client lock")
        real_touch(index)

    monkeypatch.setattr(source, "touch", touch_then_wait)
    results: dict[str, dict] = {}
    errors: dict[str, BaseException] = {}

    def run(payload):
        name = threading.current_thread().name
        try:
            results[name] = backend.apply_intent(payload, broadcast=False)
        except BaseException as exc:  # noqa: BLE001 - reported by the assertions below
            errors[name] = exc

    frame = threading.Thread(
        target=run,
        name="frame-intent",
        args=(_frame_intent(scene_id, {"index": 2}, client_id="page", client_seq=1),),
        daemon=True,
    )
    style = threading.Thread(
        target=run,
        name="style-intent",
        args=(
            {
                "type": "set_style",
                "scene_id": scene_id,
                "client_id": "page",
                "client_seq": 2,
                "payload": {"atom_scale": 0.7},
            },
        ),
        daemon=True,
    )
    frame.start()
    assert committing.wait(LOCK_WAIT_S), "the frame intent never reached its commit"
    style.start()
    deadline = time.monotonic() + JOIN_WAIT_S
    for thread in (frame, style):
        thread.join(max(0.0, deadline - time.monotonic()))
    assert not frame.is_alive() and not style.is_alive(), "intent threads did not finish"
    assert probe.timed_out == [], f"lock-order inversion: {probe.timed_out} waited out the client lock"
    assert missed == []
    assert errors == {}

    assert results["frame-intent"]["source_frame"]["index"] == 2
    assert results["style-intent"]["state"]["atom_scale"] == pytest.approx(0.7)
    state = backend.get_state(scene_id)
    assert backend.get_bundle(state["structure"]).frame_info["frame_index"] == 2
    assert state["atom_scale"] == pytest.approx(0.7)
