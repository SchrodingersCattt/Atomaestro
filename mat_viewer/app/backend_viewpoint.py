"""``camera/action`` ``recommend``: re-run the shared viewpoint recommendation.

``reset`` restores the stored scene camera. ``recommend`` asks
:func:`mat_viewer.viewpoint.recommend.recommend_view` again for the
scene's source structure (``occlusion`` unless the payload names another
``strategy``), keeps the current look-at point, eye distance and
projection, and points the eye along the recommended direction. The
scorer's result is cached by content, so repeating a load-time strategy
costs no new search; a new strategy or weights runs one search, bounded by
the size policy in :mod:`mat_viewer.viewpoint.scale`.

The direction is computed for the source structure's MolCrysKit formula
unit, not for the displayed supercell, slab, crop or fragment selection.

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

    def recommend_camera(
        self,
        scene_id: Optional[str] = None,
        *,
        broadcast: bool = True,
        strategy: Optional[str] = None,
        weights: Optional[dict[str, float]] = None,
        selector: Optional[str] = None,
        **_viewport: Any,
    ) -> dict[str, Any]:
        """Point the camera along a fresh recommendation; return the camera.

        Raises ``ApiError`` (status 409) and leaves the camera unchanged when
        the scene, structure, geometry or camera changed during the search.
        """
        fence = self._recommendation_fence(scene_id)
        structure = fence[2]
        bundle = self.get_bundle(structure)
        recommendation = viewpoint_recommend.recommend_view(
            list(bundle.raw_atoms or []),
            bundle.M,
            bundle.cell,
            strategy=strategy,
            entry="recommend",
            compound_name=bundle.name,
            weights=weights,
            molcrys_analysis=bundle.molcrys_analysis,
            selector=selector,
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
