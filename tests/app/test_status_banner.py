from __future__ import annotations

import shutil
import subprocess

import pytest
from dash import dcc

from mat_viewer.app import _status_class, _status_message, create_app
from mat_viewer.app.callbacks_view import _SCHEDULE_STATUS_DISMISS

from _layout_helpers import (  # noqa: E402  shared helper
    find_component,
    has_component_id as _has_component_id,
)


def test_status_message_assigns_level_class():
    message, class_name = _status_message("Saved preset", "success")

    assert message == "Saved preset"
    assert class_name == "status-banner status-banner--success"
    assert _status_class("idle") == "status-banner status-banner--idle"


def test_layout_contains_status_banner_and_download(tmp_path):
    app = create_app(preset_path=str(tmp_path / "preset.json"), root_dir=str(tmp_path))

    layout = app.layout() if callable(app.layout) else app.layout
    assert _has_component_id(layout, "status-banner")
    assert _has_component_id(layout, "export-download")
    assert any(
        isinstance(item, dcc.Download)
        for item in layout.children
        if hasattr(dcc, "Download")
    )


def test_status_banner_stays_available_in_every_tool_pane(tmp_path):
    app = create_app(preset_path=str(tmp_path / "preset.json"), root_dir=str(tmp_path))
    try:
        layout = app.layout()
        common = find_component(layout, "left-panel").children[0]
        assert _has_component_id(common, "status-banner")
        assert _has_component_id(common, "status")
        assert find_component(common, "status-banner").role == "status"
        for pane in ("display", "analysis", "operation"):
            assert not _has_component_id(
                find_component(layout, f"{pane}-panel-content"), "status-banner"
            )
    finally:
        app.close_extensions()
        app.crystal_backend.close(wait=False)


def test_repeated_warning_gets_a_full_dismissal_period():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js is needed to execute the frontend regression")
    script = (
        r"""
const assert = require("node:assert/strict");
const pending = new Map(), writes = [];
let now = 0, nextId = 0;
const window = {
  setTimeout(callback, delay) {
    pending.set(++nextId, {at: now + delay, callback});
    return nextId;
  },
  clearTimeout(id) { pending.delete(id); },
  dash_clientside: {set_props(id, props) { writes.push([id, props]); }},
};
function advance(to) {
  now = to;
  for (const [id, event] of pending) {
    if (event.at > now) continue;
    pending.delete(id);
    event.callback();
  }
}
const schedule = ("""
        + _SCHEDULE_STATUS_DISMISS
        + r""");
const warning = "Warning: display_mode=formula_unit will trim transform output";
const first = schedule(warning, null);
advance(4200);
const second = schedule(warning, first);
advance(5000);
assert.deepEqual(writes, []);
advance(9199);
assert.deepEqual(writes, []);
advance(9200);
assert.deepEqual(writes, [["status-banner", {children: "", className: "status-banner status-banner--idle"}]]);
assert.equal(schedule("", second), null);
assert.equal(pending.size, 0);
"""
    )
    result = subprocess.run(
        [node, "-e", script], capture_output=True, text=True, timeout=15
    )
    assert result.returncode == 0, result.stderr
