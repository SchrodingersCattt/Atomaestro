"""Per-scene poll snapshots.

The unscoped slot is the snapshot the active scene's poll reads. A write
for another scene stays in that scene's map and does not replace the slot.
"""

from __future__ import annotations


def pending_slot(backend):
    """Last snapshot armed for the active scene's poll."""
    return getattr(backend, "_pending_slot", None)


def set_pending_slot(backend, value) -> None:
    if value is None:
        previous = pending_slot(backend)
        backend._pending_slot = None
        if isinstance(previous, dict):
            mapping = getattr(backend, "_pending_by_scene", None) or {}
            scene_id = str(previous.get("scene_id") or "")
            if scene_id and mapping.get(scene_id) is previous:
                mapping.pop(scene_id, None)
        return
    remember_pending(backend, value, replace_slot=True)


def remember_pending(backend, state, *, replace_slot: bool = True) -> None:
    """Queue a snapshot for its scene without dropping another scene's queue."""
    if not isinstance(state, dict):
        return
    mapping = getattr(backend, "_pending_by_scene", None)
    if mapping is None:
        mapping = {}
        backend._pending_by_scene = mapping
    scene_id = str(state.get("scene_id") or "")
    if scene_id:
        mapping[scene_id] = state
    if replace_slot:
        backend._pending_slot = state


def queued_pending(backend, scene_id):
    if not scene_id:
        return None
    mapping = getattr(backend, "_pending_by_scene", None) or {}
    state = mapping.get(str(scene_id))
    if isinstance(state, dict):
        return state
    slot = pending_slot(backend)
    if isinstance(slot, dict) and str(slot.get("scene_id") or "") == str(scene_id):
        return slot
    return None
