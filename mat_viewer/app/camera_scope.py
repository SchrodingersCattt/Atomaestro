"""Which display scope a stored scene camera was accepted under.

Every camera write goes through ``patch_state``. A browser orbit, pan or zoom
is committed there as a fenced ``set_camera`` (revision and generation
compare-and-set) after ``camera_that_frames`` accepted it: it shows the scene,
though a deliberate pose may leave a unit-cell corner outside the frustum.
Only those fenced writes (and Recommend, also fenced) are recorded as
accepted. Any other write that moves the pose -- a REST ``/camera`` post, a
preset, Reset, Fit or a refit -- clears the record; a write that only changes
the projection keeps it.

Display-scope changes made through the panel install the structure default
themselves (``refit_scene_camera(force=True)``).

A scope change that arrives without that refit (an API patch, another
client) can leave a formula-unit camera in front of a unit cell whose box is
mostly outside the frustum. Only that camera, written under another scope or
of unknown provenance (loaded from a preset, written before this process),
gets the stricter "cell box clipped" refit on a tab return. A camera accepted
under the scope the scene still shows is restored as stored.

The scope is kept in memory per scene: display mode, whether the cell box is
on, and the transforms that size the displayed cell.
"""

from __future__ import annotations

import json
from typing import Any, Optional


def display_scope(state: dict[str, Any]) -> tuple:
    """The display inputs that decide which cell box a camera must frame."""
    options = state.get("display_options") or []
    return (
        str(state.get("display_mode") or ""),
        "unit_cell_box" in options,
        json.dumps(state.get("transforms") or [], sort_keys=True, default=str),
    )


def _pose(state: dict[str, Any]) -> tuple:
    camera = state.get("camera") if isinstance(state.get("camera"), dict) else {}
    return tuple(json.dumps(camera.get(key), sort_keys=True) for key in ("eye", "center", "up"))


class _CameraScopeMixin:
    def _note_camera_write(
        self,
        scene_id: Optional[str],
        before: dict[str, Any],
        after: dict[str, Any],
        fenced: bool,
    ) -> None:
        """Record a fenced camera commit's scope; forget it on other pose writes."""
        if not scene_id:
            return
        from .fit_diagnostics import record_camera_write

        record_camera_write(scene_id, before, after, fenced=fenced)
        scopes = self.__dict__.setdefault("_camera_scopes", {})
        if fenced:
            scopes[str(scene_id)] = display_scope(after)
        elif _pose(before) != _pose(after):
            scopes.pop(str(scene_id), None)

    def camera_accepted_for_display(
        self, scene_id: Optional[str], state: dict[str, Any]
    ) -> bool:
        """True when the stored camera was written under ``state``'s display scope."""
        recorded = self.__dict__.get("_camera_scopes", {}).get(str(scene_id or ""))
        return recorded is not None and recorded == display_scope(state)

    def _refit_clipped_cell_box(
        self,
        state: dict[str, Any],
        camera: dict[str, Any],
        scene: dict[str, Any],
        style: dict[str, Any],
    ) -> tuple[dict[str, Any], bool]:
        """Install the default camera when ``camera`` clips a checked cell box.

        Returns ``(camera, replaced)``. The default is used only when it does
        not clip the box itself.
        """
        from .backend_camera import _unit_cell_box_is_clipped

        if not _unit_cell_box_is_clipped(camera, scene, style):
            return camera, False
        fitted = self.default_camera(state)
        if camera != fitted and not _unit_cell_box_is_clipped(fitted, scene, style):
            return fitted, True
        return camera, False


__all__ = ["_CameraScopeMixin", "display_scope"]
