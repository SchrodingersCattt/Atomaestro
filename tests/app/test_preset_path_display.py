"""The workbench names the preset by file name only (#262).

The full preset path is kept in a closed details block next to Save Preset,
so screenshots of the normal workflow do not show local directory names.
"""

from __future__ import annotations

import os
from types import SimpleNamespace

from dash.development.base_component import Component

from _layout_helpers import find_component
from mat_viewer.app import callbacks_view, create_app
from mat_viewer.app.preset_display import (
    PRESET_FILE_DETAILS_ID,
    PRESET_FILE_PATH_ID,
    preset_label,
)

PRIVATE_DIR = "private-preset-dir"
PRESET_NAME = "lab_preset.json"


def _strings(node, *, skip_id=None):
    """Yield every string a layout renders or carries in a prop."""
    if isinstance(node, str):
        yield node
    elif isinstance(node, (list, tuple)):
        for item in node:
            yield from _strings(item, skip_id=skip_id)
    elif isinstance(node, dict):
        for item in node.values():
            yield from _strings(item, skip_id=skip_id)
    elif isinstance(node, Component):
        if skip_id is not None and getattr(node, "id", None) == skip_id:
            return
        yield from _strings(node.to_plotly_json().get("props", {}), skip_id=skip_id)


def _app(tmp_path, monkeypatch):
    monkeypatch.setenv("MATTERVIS_PREWARM", "0")
    preset = tmp_path / PRIVATE_DIR / PRESET_NAME
    app = create_app(preset_path=str(preset), root_dir=str(tmp_path))
    return app, preset


def test_preset_label_keeps_only_the_file_name():
    assert preset_label("/home/alice/work/lab_preset.json") == "lab_preset.json"
    assert preset_label(r"C:\Users\alice\work\lab_preset.json") == "lab_preset.json"
    assert preset_label("lab_preset.json") == "lab_preset.json"
    assert preset_label("") == ""
    assert preset_label(None) == ""


def test_workbench_shows_preset_name_and_keeps_full_path_in_closed_details(
    tmp_path, monkeypatch
):
    app, preset = _app(tmp_path, monkeypatch)
    try:
        layout = app.layout()
        banner = find_component(layout, "status-banner")
        assert banner.children == f"Preset: {PRESET_NAME}"

        # Nothing outside the details block names the preset directory.
        visible = list(_strings(layout, skip_id=PRESET_FILE_DETAILS_ID))
        assert visible, "the layout walk must find text"
        assert not any(PRIVATE_DIR in text for text in visible)

        details = find_component(layout, PRESET_FILE_DETAILS_ID)
        assert details is not None
        assert not details.open, "the full path starts collapsed"
        path_node = find_component(details, PRESET_FILE_PATH_ID)
        assert path_node.children == os.path.abspath(str(preset))

        # The block sits with Save Preset, not in the common controls
        # below the upload zone.
        common = find_component(layout, "left-panel").children[0]
        assert find_component(common, PRESET_FILE_DETAILS_ID) is None
        assert find_component(common, "status-banner") is banner
    finally:
        app.close_extensions()
        app.crystal_backend.close()


def test_saved_preset_status_names_the_file_only(tmp_path, monkeypatch):
    app, preset = _app(tmp_path, monkeypatch)
    try:
        callback = next(
            spec["callback"].__wrapped__
            for spec in app.callback_map.values()
            if spec.get("callback") is not None
            and spec["callback"].__name__ == "save_or_export"
        )
        monkeypatch.setattr(
            callbacks_view,
            "callback_context",
            SimpleNamespace(
                triggered=[{"prop_id": "save-preset-btn.n_clicks"}],
            ),
        )
        monkeypatch.setattr(
            app.crystal_backend,
            "save_preset",
            lambda: {"path": str(preset), "structure": "x", "scenes": 1},
        )
        message, class_name, *_ = callback(1, 0, 0)
        assert message == f"Saved preset: {PRESET_NAME}"
        assert PRIVATE_DIR not in message
        assert class_name == "status-banner status-banner--success"
    finally:
        app.close_extensions()
        app.crystal_backend.close()
