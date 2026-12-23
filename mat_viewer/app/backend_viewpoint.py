"""``camera/action`` ``recommend``: re-run the shared viewpoint recommendation.

``reset`` restores the stored scene camera. ``recommend`` asks
:func:`mat_viewer.viewpoint.recommend.recommend_view` again for the scene as
it is drawn: the render plan of the loaded bundle in the scene's display mode
is compiled once and the candidates are scored on its atoms, bonds and cell
box (``axis_tilt`` unless the payload names another ``strategy``). It keeps
the current look-at point, eye distance and projection, and points the eye
along the recommended direction.

The search runs without the backend lock. Before the camera is written,
the scene is compared with what the search read: the target scene, its
``scene_generation``, the structure name, ``geometry_version`` and the
loaded bundle object. Any difference drops the write and raises
``ApiError`` with status 409, so a result for the previous structure,
frame or scene never lands on the new one. The camera write itself uses
the existing ``patch_state`` camera fence (``camera_revision`` and
``scene_generation``) inside the same lock.
"""

from __future__ import annotations

from typing import Any, Optional

import numpy as np

from ..viewpoint import recommend as viewpoint_recommend
from .camera_helpers import StaleCameraWrite, _camera_payload, _camera_vectors
from .shared import ApiError
from .view_updates import state_versions

_STALE_STATUS = 409
_STALE_HINT = "The scene changed while the view was computed; run Recommend again."


class _ViewpointBackendMixin:
    def camera_action(
        self,
        action: str,
        scene_id: Optional[str] = None,
        *,
        broadcast: bool = True,
        **payload,
    ) -> dict[str, Any]:
        if action == "recommend":
            return self.recommend_camera(scene_id, broadcast=broadcast, **payload)
        return super().camera_action(action, scene_id, broadcast=broadcast, **payload)

    def _recommendation_fence(self, scene_id: Optional[str]) -> tuple:
        """The scene identity a recommendation is valid for.

        Every part is a clock or identity the backend already keeps; nothing
        here is a new revision counter.
        """
        state = self.get_state(scene_id)
        return (
            str(scene_id or getattr(self.scene_store, "active_id", "") or ""),
            int(state.get("scene_generation", 0) or 0),
            str(state.get("structure") or ""),
            state_versions(state).geometry,
        )

    @staticmethod
    def _drawn_scene(bundle, state: dict[str, Any]):
        """The drawn set of ``bundle`` in the scene's display mode."""
        from ..render.planning import prepare_render
        from ..structure.inspect import scene_is_nonperiodic
        from ..viewpoint import drawn_from_plan

        plan = prepare_render(
            bundle,
            view={"display": str(state.get("display_mode") or "formula_unit")},
            render={
                # Scored with the cell edges of a periodic crystal, drawn or not.
                "show_cell": not scene_is_nonperiodic(bundle.scene),
                "show_hydrogen": bool(state.get("show_hydrogen", True)),
                "representation": "ball_stick",
            },
        )
        return drawn_from_plan(plan)

    def recommend_camera(
        self,
        scene_id: Optional[str] = None,
        *,
        broadcast: bool = True,
        strategy: Optional[str] = None,
        tilt_weight: Optional[float] = None,
        **_viewport: Any,
    ) -> dict[str, Any]:
        """Point the camera along a fresh recommendation; return the camera.

        Raises ``ApiError`` (status 409) and leaves the camera unchanged when
        the scene, structure, geometry or camera changed during the search.
        """
        fence = self._recommendation_fence(scene_id)
        structure = fence[2]
        bundle = self.get_bundle(structure)
        scene_state = self.get_state(scene_id)
        drawn = self._drawn_scene(bundle, scene_state)
        recommendation = viewpoint_recommend.recommend_view(
            drawn,
            bundle.M,
            strategy=strategy,
            entry="recommend",
            tilt_weight=tilt_weight,
        )
        # Read the revision before the camera: a camera command landing
        # between the two reads then fails the fence instead of being lost.
        state = self.get_state(scene_id)
        expected_revision = int(state.get("camera_revision", 0) or 0)
        current = self.get_camera(scene_id)
        eye, center, _up = _camera_vectors(current)
        distance = float(np.linalg.norm(eye - center))
        if distance < 1e-6:
            distance = 1.8
        projection = None
        proj_payload = (current or {}).get("projection")
        if isinstance(proj_payload, dict) and proj_payload.get("type"):
            projection = str(proj_payload["type"])
        elif isinstance(state.get("projection"), str):
            projection = state["projection"]
        direction = np.asarray(recommendation.direction, dtype=float)
        direction = direction / np.linalg.norm(direction)
        camera = _camera_payload(
            center + distance * direction,
            center,
            np.asarray(recommendation.up, dtype=float),
            projection=projection,
        )
        with self._hold_backend_lock():
            now = self._recommendation_fence(scene_id)
            if now != fence or self.bundles.get(structure) is not bundle:
                raise ApiError(
                    f"stale recommendation for structure {structure!r}: the scene "
                    f"changed during the search ({fence} -> {now}); camera not changed",
                    hint=_STALE_HINT,
                    status_code=_STALE_STATUS,
                )
            try:
                self.patch_state(
                    {"camera": camera, "camera_revision": expected_revision + 1},
                    scene_id=scene_id,
                    broadcast=broadcast,
                    expected_camera_revision=expected_revision,
                    expected_scene_generation=fence[1],
                    _camera_fence=True,
                )
            except StaleCameraWrite as exc:
                raise ApiError(
                    f"stale recommendation for structure {structure!r}: the camera "
                    "changed before the write; camera not changed",
                    hint=_STALE_HINT,
                    status_code=_STALE_STATUS,
                ) from exc
            key = fence[0]
            if not hasattr(self, "_view_recommendations"):
                self._view_recommendations = {}
            self._view_recommendations[key] = recommendation.to_dict()
        return self.get_camera(scene_id)

    def view_recommendation(self, scene_id: Optional[str] = None) -> Optional[dict[str, Any]]:
        """Diagnostics of the last ``recommend`` action for a scene, if any."""
        key = str(scene_id or getattr(self.scene_store, "active_id", "") or "")
        return dict(getattr(self, "_view_recommendations", {}).get(key) or {}) or None


__all__ = ["_ViewpointBackendMixin"]
