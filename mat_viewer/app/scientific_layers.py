"""Presentation adapter that binds a verified report's overlays onto a Scene."""

from __future__ import annotations

from ..effects.errors import RevisionConflict, ValidationError
from ..workbench.layers import overlays_for_report


def bind(backend, manifest, scene_id, ref, *, visible=True, selected=None, network_index=None, kinds=None):
    if not manifest["inputs"] or manifest["kind"] in {"PeriodicBundle", "StatisticalDisorderModel"}:
        raise ValidationError("inspect the native artifact projection in its own cell")
    parent = manifest["inputs"][0]
    if ref.to_dict() != parent["ref"] or backend.effect_session().fingerprint(ref) != parent["fingerprint"]:
        raise RevisionConflict("scientific artifact and displayed source revision differ")
    groups = overlays_for_report(manifest, visible=visible, selected=selected, network_index=network_index, kinds=kinds)
    with backend._hold_backend_lock():
        backend.scientific_scene_ref(scene_id, structure_id=ref.id, expected_revision=ref.revision,
                                     frame_ref=ref.frame_ref)
        state = backend.get_state(scene_id)
        other_layers = [group for group in state.get("vector_overlays", []) if not group.get("scientific_artifact")]
        return backend.patch_state({
            "scientific_artifact": manifest["artifact_id"],
            "vector_overlays": [*other_layers, *groups],
        }, scene_id=scene_id)
