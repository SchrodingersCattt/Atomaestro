"""Regression: ``backend.save_preset`` / ``load_preset_from_path``
must reject any client-controlled ``path`` that escapes ``<root>/.local``.

Pre-fix, the ``/api/v{1,2}/preset/save`` and ``/preset/load`` handlers
piped the JSON ``path`` field straight into ``open()``. Anyone able to
reach the API could overwrite arbitrary files (with a JSON-shaped
payload) and read back any JSON file the server process could.

DO NOT REMOVE -- this guards an arbitrary-file-read/write bug.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from mat_viewer.app import ViewerBackend
from mat_viewer.presets import default_preset_path


@pytest.fixture
def backend(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> ViewerBackend:
    monkeypatch.delenv("ATOMAESTRO_ALLOW_EXTERNAL_PRESETS", raising=False)
    return ViewerBackend(preset_path=default_preset_path(), root_dir=str(tmp_path))


def _safe_local_root(tmp_path: Path) -> Path:
    """Resolve the directory that ``backend.save_preset(path="x.json")``
    will land relative paths into.

    The autouse ``_isolated_local_state`` fixture in ``tests/conftest.py``
    redirects ``LOCAL_STATE_DIRNAME`` from the literal ``".local"`` to a
    per-test absolute path so the developer's
    ``<repo>/.local/crystal_view_uploads.json`` no longer leaks into the
    suite. That redirect makes ``os.path.join(root_dir,
    LOCAL_STATE_DIRNAME, ...)`` discard ``root_dir`` (because the second
    arg is absolute), so these tests must compare against the redirected
    path rather than ``tmp_path / ".local"``. Read the live value from
    production code to stay in sync if the fixture path scheme changes.
    """
    from mat_viewer.app import backend_io as _backend_io  # local import for monkeypatched value

    return Path(_backend_io.LOCAL_STATE_DIRNAME).resolve()


def test_save_preset_rejects_absolute_path_outside_local(backend: ViewerBackend, tmp_path: Path) -> None:
    target = tmp_path / "evil.json"
    with pytest.raises(ValueError, match="preset path must resolve inside"):
        backend.save_preset(path=str(target))
    assert not target.exists(), "absolute attacker path got written"


def test_save_preset_rejects_dotdot_relative(backend: ViewerBackend) -> None:
    with pytest.raises(ValueError, match="preset path must resolve inside"):
        backend.save_preset(path="../escape.json")


def test_load_preset_rejects_absolute_path_outside_local(backend: ViewerBackend) -> None:
    with pytest.raises(ValueError, match="preset path must resolve inside"):
        backend.load_preset_from_path("/etc/passwd.json")


def test_load_preset_rejects_dotdot_relative(backend: ViewerBackend) -> None:
    with pytest.raises(ValueError, match="preset path must resolve inside"):
        backend.load_preset_from_path("../../etc/preset.json")


def test_save_preset_with_none_uses_default(backend: ViewerBackend) -> None:
    """Backwards compatibility: ``path=None`` keeps using ``self.preset_path``."""
    result = backend.save_preset(path=None)
    assert "path" in result
    assert Path(result["path"]).exists()


def test_save_preset_with_relative_filename_lands_in_local(
    backend: ViewerBackend, tmp_path: Path
) -> None:
    """A bare filename without ``..`` is allowed and lands under the
    safe local root (``<root>/.local`` in production; redirected
    per-test by the autouse ``_isolated_local_state`` fixture)."""
    result = backend.save_preset(path="custom_preset.json")
    written = Path(result["path"]).resolve()
    safe_root = _safe_local_root(tmp_path)
    assert str(written).startswith(str(safe_root))
    assert written.name == "custom_preset.json"
    assert written.exists()


def test_load_preset_with_relative_filename_works(backend: ViewerBackend, tmp_path: Path) -> None:
    """Round-trip: save under a relative name, load it back via the same name."""
    backend.save_preset(path="roundtrip.json")
    result = backend.load_preset_from_path("roundtrip.json")
    written = Path(result["path"]).resolve()
    safe_root = _safe_local_root(tmp_path)
    assert str(written).startswith(str(safe_root))


def test_preset_v2_round_trips_multiple_scenes(backend: ViewerBackend) -> None:
    first_id = backend.active_scene_id()
    structure = backend.get_state()["structure"]
    second = backend.create_scene(structure=structure, label="second view")
    backend.patch_state({"display_mode": "unit_cell"}, scene_id=second["id"])

    saved = backend.save_preset(path="multi_scene.json")
    assert saved["scenes"] >= 2

    backend.delete_scene(second["id"])
    assert second["id"] not in {scene["id"] for scene in backend.scene_options()}

    loaded = backend.load_preset_from_path("multi_scene.json")
    scene_ids = {scene["id"] for scene in backend.scene_options()}
    assert first_id in scene_ids
    assert second["id"] in scene_ids
    assert loaded["state"]["scene_id"] in scene_ids
    assert backend.get_state(second["id"])["display_mode"] == "unit_cell"


def test_preset_style_overrides_promote_into_fresh_defaults(backend: ViewerBackend) -> None:
    """Target paint edits survive a preset load even without scene records."""
    backend.patch_state(
        {
            "style_overrides": {
                "mesh-test": {"kind": "geometry", "color": "#123456", "opacity": 0.4}
            }
        }
    )
    saved = backend.save_preset(path="style-overrides.json")

    from mat_viewer.presets import load_preset

    backend.preset = load_preset(saved["path"])
    defaults = backend.default_state(backend.get_state()["structure"])
    assert defaults["style_overrides"]["mesh-test"] == {
        "kind": "geometry",
        "color": "#123456",
        "opacity": 0.4,
    }


def test_request_allow_external_cannot_retarget_save_or_load(backend: ViewerBackend, tmp_path: Path) -> None:
    """A request flag must not open a path outside the server jail.

    Loading that path used to replace ``preset_path``, so a later save
    wrote to the attacker-chosen file. Both calls stay inside the jail.
    """
    from flask import Blueprint, Flask

    from mat_viewer.api.v2_export import register_export_routes

    outside = tmp_path / "evil.json"
    app = Flask("preset-boundary")
    blueprint = Blueprint("preset_boundary_v2", __name__, url_prefix="/api/v2")
    register_export_routes(blueprint, backend)
    app.register_blueprint(blueprint)
    client = app.test_client()
    startup = backend.preset_path

    saved = client.post(
        "/api/v2/preset/save?allow_external=true",
        json={"path": str(outside), "allow_external": True},
    )
    loaded = client.post(
        "/api/v2/preset/load",
        json={"path": str(outside), "allow_external": True},
    )

    assert saved.status_code == 400
    assert loaded.status_code == 400
    assert not outside.exists()
    assert backend.preset_path == startup
    followed = backend.save_preset()
    assert Path(followed["path"]).resolve() != outside.resolve()
    assert not outside.exists()


def test_server_external_preset_switch_is_shared_by_load_and_later_save(
    backend: ViewerBackend, tmp_path: Path
) -> None:
    outside = tmp_path / "operator-preset.json"
    outside.write_text('{"version": 1}\n', encoding="utf-8")
    with pytest.raises(ValueError, match="preset path must resolve inside"):
        backend.load_preset_from_path(str(outside))

    backend.allow_external_presets = True
    loaded = backend.load_preset_from_path(str(outside))
    assert Path(loaded["path"]).resolve() == outside.resolve()
    saved = backend.save_preset()
    assert Path(saved["path"]).resolve() == outside.resolve()
    written = outside.read_text(encoding="utf-8")

    backend.allow_external_presets = False
    with pytest.raises(ValueError, match="preset path must resolve inside"):
        backend.save_preset()
    assert outside.read_text(encoding="utf-8") == written


def test_operator_startup_preset_outside_local_still_saves(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ATOMAESTRO_ALLOW_EXTERNAL_PRESETS", raising=False)
    preset = tmp_path / "operator.json"
    root = tmp_path / "workspace"
    root.mkdir()
    backend = ViewerBackend(preset_path=str(preset), root_dir=str(root))
    try:
        saved = backend.save_preset()
        assert Path(saved["path"]).resolve() == preset.resolve()
        assert preset.is_file()
    finally:
        backend.close()


def test_relative_startup_preset_saves_back_to_the_launch_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``mat-vis serve --preset my.json`` loads and saves the same file.

    A relative startup path is anchored to the directory the server was
    launched from. A later save writes that file even after the process
    changed directory, never ``.local/my.json``.
    """
    import json

    monkeypatch.delenv("ATOMAESTRO_ALLOW_EXTERNAL_PRESETS", raising=False)
    launch = tmp_path / "launch"
    elsewhere = tmp_path / "elsewhere"
    root = tmp_path / "workspace"
    for directory in (launch, elsewhere, root):
        directory.mkdir()
    preset = launch / "my.json"
    preset.write_text('{"version": 1}\n', encoding="utf-8")
    monkeypatch.chdir(launch)
    backend = ViewerBackend(preset_path="my.json", root_dir=str(root))
    try:
        assert Path(backend.preset_path).is_absolute()
        assert Path(backend.preset_path).resolve() == preset.resolve()
        monkeypatch.chdir(elsewhere)
        saved = backend.save_preset()
        assert Path(saved["path"]).resolve() == preset.resolve()
        assert json.loads(preset.read_text(encoding="utf-8"))["version"] == 2
        assert not (elsewhere / "my.json").exists()
        assert not (_safe_local_root(tmp_path) / "my.json").exists()
    finally:
        backend.close()


def test_preset_reload_advances_scene_generation_for_stale_frame_rejection(
    backend: ViewerBackend,
) -> None:
    backend.save_preset(path="generation.json")
    before = backend.scene_generation()
    backend.load_preset_from_path("generation.json")
    assert backend.scene_generation() > before
