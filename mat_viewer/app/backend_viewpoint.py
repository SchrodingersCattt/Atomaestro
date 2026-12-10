"""``camera/action`` ``recommend``: re-run the shared viewpoint recommendation.

``reset`` restores the stored scene camera. ``recommend`` asks
:func:`mat_viewer.viewpoint.recommend.recommend_view` again for the
scene's source structure (``occlusion`` unless the payload names another
``strategy``), keeps the current look-at point, eye distance and
projection, and points the eye along the recommended direction. The
scorer's result is cached by content, so repeating a load-time strategy
costs no new search; a new strategy or weights runs one search, bounded by
the size policy in :mod:`mat_viewer.viewpoint.scale`.
"""

from __future__ import annotations

from typing import Any, Optional

import numpy as np

from ..viewpoint import recommend as viewpoint_recommend
from .camera_helpers import _camera_payload, _camera_vectors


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
        """Point the camera along a fresh recommendation; return the camera."""
        state = self.get_state(scene_id)
        bundle = self.get_bundle(str(state.get("structure") or ""))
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
        revision = int(state.get("camera_revision", 0) or 0) + 1
        self.patch_state(
            {"camera": camera, "camera_revision": revision},
            scene_id=scene_id,
            broadcast=broadcast,
        )
        key = str(scene_id or getattr(self.scene_store, "active_id", "") or "")
        if not hasattr(self, "_view_recommendations"):
            self._view_recommendations = {}
        self._view_recommendations[key] = recommendation.to_dict()
        return self.get_camera(scene_id)

    def view_recommendation(self, scene_id: Optional[str] = None) -> Optional[dict[str, Any]]:
        """Diagnostics of the last ``recommend`` action for a scene, if any."""
        key = str(scene_id or getattr(self.scene_store, "active_id", "") or "")
        return dict(getattr(self, "_view_recommendations", {}).get(key) or {}) or None


__all__ = ["_ViewpointBackendMixin"]
