"""Viewer adapter for selecting the source frame a scene shows.

A trajectory frame or a stored Mercury structure is loaded outside the
backend lock, registered as an ordinary structure bundle, and committed to
the scene as one structure change through the reducer path. The commit
keeps the camera and the frame-invariant drawing state, schedules the
complete frame on the existing render worker, and leaves render builds for
the previous frame to the usual stale-identity checks. Source frames are
not Plotly paint frames or camera frames.
"""

from __future__ import annotations

import copy
import os
from typing import Any, Callable, Optional

from .source_frames import (
    SOURCE_FRAME_CACHE_LIMIT,
    SOURCE_FRAME_INTENT,
    SourceFrames,
    carried_display_state,
    frame_metadata,
)


def _bundle_frame_index(bundle: Any) -> int:
    info = getattr(bundle, "frame_info", None) or {}
    try:
        return int(info.get("frame_index", 0) or 0)
    except (TypeError, ValueError):
        return 0


class _SourceFrameBackendMixin:
    def register_source_frames(
        self,
        bundle: Any,
        loaded: Any,
        *,
        type_map: Optional[list[str]] = None,
        cache_limit: int = SOURCE_FRAME_CACHE_LIMIT,
    ) -> Optional[SourceFrames]:
        """Make the frames of ``loaded`` selectable in scenes of ``bundle``.

        ``loaded`` is the ``StructureInput`` that produced ``bundle``. A
        single-frame input returns ``None`` and shows no frame controls.
        """
        total = int(getattr(loaded, "total_frames", 1) or 1)
        if total < 2:
            return None
        source = SourceFrames(
            path=loaded.path,
            input_format=getattr(loaded, "input_format", None),
            total=total,
            base_name=bundle.name,
            title=bundle.title,
            type_map=type_map,
            property_manifest=getattr(loaded, "property_manifest", None),
            cache_limit=cache_limit,
        )
        with self._lock:
            source.adopt(_bundle_frame_index(bundle), bundle.name)
            bundle._source_frames = source
        return source

    def _source_frames_for(self, bundle: Any) -> Optional[SourceFrames]:
        """Return the frame source of ``bundle``. The caller holds the lock."""
        source = getattr(bundle, "_source_frames", None)
        if isinstance(source, SourceFrames):
            return source
        # A Mercury upload opens on its first stored structure and records
        # the document length. The rest of the document stays selectable
        # while the uploaded file exists.
        scene = getattr(bundle, "scene", None)
        if not isinstance(scene, dict) or scene.get("input_format") != "mryx":
            return None
        try:
            total = int(scene.get("source_structure_count") or 1)
        except (TypeError, ValueError):
            return None
        path = str(getattr(bundle, "cif_path", "") or "")
        if total < 2 or not path or not os.path.isfile(path):
            return None
        source = SourceFrames(
            path=path,
            input_format="mryx",
            total=total,
            base_name=bundle.name,
            title=bundle.title,
        )
        source.adopt(_bundle_frame_index(bundle), bundle.name)
        bundle._source_frames = source
        return source

    def _scene_source_frames(self, scene_id: Any):
        """Return ``(scene_id, structure, bundle, source)`` under the lock."""
        target = str(scene_id or self.active_scene_id() or "")
        if target not in self.scene_store.scenes:
            raise KeyError(f"unknown scene: {target or scene_id}")
        name = str(self.scene_store.get(target).structure_name)
        bundle = self.bundles.get(name)
        source = None if bundle is None else self._source_frames_for(bundle)
        return target, name, bundle, source

    def source_frame_info(self, scene_id: Optional[str] = None) -> Optional[dict[str, Any]]:
        """Describe the source frame a scene shows.

        Returns ``None`` for an unknown scene and for a single-frame source.
        ``index`` is the 0-based source index; ``time`` is present only when
        the frame itself records ``time_fs``, ``time_ps`` or ``time_ns``.
        """
        with self._lock:
            try:
                target, name, bundle, source = self._scene_source_frames(scene_id)
            except KeyError:
                return None
            if source is None:
                return None
            index = _bundle_frame_index(bundle)
            info = dict(getattr(bundle, "frame_info", None) or {})
        return {
            "scene_id": target,
            "structure": name,
            "index": index,
            "count": source.total,
            "kind": source.kind,
            "input_format": source.input_format,
            **frame_metadata(info),
        }

    def set_source_frame(
        self,
        index: Any = None,
        *,
        step: Any = None,
        scene_id: Optional[str] = None,
        broadcast: bool = True,
    ) -> dict[str, Any]:
        """Show source frame ``index`` (or ``current + step``) in a scene.

        Returns the committed scene state. Selecting the frame already shown
        is a no-op. Raises ``KeyError`` for an unknown scene and
        ``ValueError`` for a single-frame source or an index out of range.
        """
        target, source, current, frame = self._resolve_source_frame(scene_id, index, step)
        if frame == current:
            return self.get_state(target)
        name, bundle = self._load_source_frame(source, frame)
        return self._commit_source_frame(
            target,
            source,
            frame,
            name,
            bundle,
            lambda patch: self.commit_patch(patch, scene_id=target, broadcast=broadcast),
        )

    def apply_intent(self, payload: dict[str, Any], *, broadcast: bool | None = None) -> dict[str, Any]:
        """Route ``set_source_frame`` intents; every other type is unchanged.

        The frame change itself is committed as a ``patch_state`` intent, so
        ``base_version``, ``client_seq`` and broadcast handling are the same
        as for any other intent.
        """
        parent = super().apply_intent
        if not isinstance(payload, dict) or str(payload.get("type") or "") != SOURCE_FRAME_INTENT:
            return parent(payload, broadcast=broadcast)
        data = payload.get("payload") or {}
        if not isinstance(data, dict):
            raise ValueError("intent payload.payload must be an object")
        scene_id = payload.get("scene_id") or data.get("scene_id")
        target, source, current, frame = self._resolve_source_frame(
            scene_id, data.get("index"), data.get("step")
        )
        if frame == current:
            result = {
                "ok": True,
                "invalidations": [],
                "version": self.version,
                "state": self.get_state(target),
            }
        else:
            name, bundle = self._load_source_frame(source, frame)
            envelope = {
                key: value
                for key, value in payload.items()
                if key not in {"type", "payload", "scene_id"}
            }

            def commit(patch: dict[str, Any]) -> dict[str, Any]:
                return parent(
                    {**envelope, "type": "patch_state", "scene_id": target, "payload": patch},
                    broadcast=broadcast,
                )

            result = self._commit_source_frame(target, source, frame, name, bundle, commit)
        result["type"] = SOURCE_FRAME_INTENT
        result["operation"] = SOURCE_FRAME_INTENT
        result["source_frame"] = self.source_frame_info(target)
        return result

    # ---- internals -----------------------------------------------------------
    def _resolve_source_frame(self, scene_id: Any, index: Any, step: Any):
        if (index is None) == (step is None):
            raise ValueError("pass exactly one of index or step")
        with self._lock:
            target, _name, bundle, source = self._scene_source_frames(scene_id)
            if source is None:
                raise ValueError(f"scene {target} does not show a multi-frame source")
            current = _bundle_frame_index(bundle)
        if step is None:
            frame = source.resolve(index)
        else:
            frame = source.resolve_step(current, step)
        return target, source, current, frame

    def _source_frame_name(self, source: SourceFrames, frame: int) -> str:
        """Structure name for ``frame``; the caller holds the lock."""
        name = source.structure_name(frame)
        existing = self.bundles.get(name)
        if existing is None and name not in self.structure_names:
            return name
        if existing is not None and getattr(existing, "_source_frames", None) is source:
            return name
        suffix = 2
        while f"{name}_{suffix}" in self.bundles or f"{name}_{suffix}" in self.structure_names:
            suffix += 1
        source.assign_name(frame, f"{name}_{suffix}")
        return source.structure_name(frame)

    def _load_source_frame(self, source: SourceFrames, frame: int):
        """Return ``(name, bundle)``, parsing the frame only when it is not loaded."""
        with source.loading():
            with self._lock:
                name = self._source_frame_name(source, frame)
                bundle = self.bundles.get(name)
            if bundle is None:
                bundle = source.load(frame)
        return name, bundle

    def _source_frame_camera(self, state: dict[str, Any]) -> Optional[dict[str, Any]]:
        """Camera the scene is drawn with when its state stores none."""
        try:
            camera = self.scene_for_state(state).get("camera")
        except (KeyError, OSError, TypeError, ValueError):
            return None
        return copy.deepcopy(camera) if isinstance(camera, dict) else None

    def _commit_source_frame(
        self,
        scene_id: str,
        source: SourceFrames,
        frame: int,
        name: str,
        bundle: Any,
        commit: Callable[[dict[str, Any]], dict[str, Any]],
    ) -> dict[str, Any]:
        # Read the state and commit under one lock, so a camera captured
        # between the read and the write is not replaced by an older pose.
        # Render scheduling waits for the lock to be released.
        with self._hold_backend_lock():
            if name not in self.bundles:
                self.bundles[name] = bundle
            if name not in self.structure_names:
                self.structure_names.append(name)
            source.touch(frame)
            state = self.get_state(scene_id)
            patch = carried_display_state(state)
            if not isinstance(patch.get("camera"), dict):
                camera = self._source_frame_camera(state)
                if camera is None:
                    patch.pop("camera", None)
                else:
                    patch["camera"] = camera
            patch["structure"] = name
            result = commit(patch)
            self._release_source_frames(source)
        return result

    def _release_source_frames(self, source: SourceFrames) -> None:
        """Drop frames past the cache limit that no scene shows."""
        in_use = {str(scene.structure_name) for scene in self.scene_store.scenes.values()}
        evicted = source.evictable(in_use)
        if not evicted:
            return
        from ..render.retention import clear_bundle_render_caches

        for name in evicted:
            bundle = self.bundles.pop(name, None)
            if name in self.structure_names:
                self.structure_names.remove(name)
            if bundle is not None:
                clear_bundle_render_caches(bundle)


__all__ = ["_SourceFrameBackendMixin"]
