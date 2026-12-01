"""Project a verified report's source-Cartesian segments onto an existing Scene."""

from ..effects.errors import RevisionConflict, ValidationError


def overlays_for_report(manifest, *, visible=True, selected=None):
    segments = manifest["data"].get("segments", [])
    if selected is not None:
        segments = [row for row in segments if str(row["id"]) == selected]
        if not segments:
            raise ValidationError("the selected contact is absent from this report")
    if not visible or not segments:
        return []
    return [{
        "id": "scientific-report-" + manifest["artifact_id"],
        "scientific_artifact": manifest["artifact_id"],
        "name": manifest["capability"], "magnitude_mode": "absolute", "viewport_policy": "clip",
        "style": {"shaft_radius": 0.05, "head_radius": 0.05, "head_length_ratio": 0.05},
        "arrows": [{"id": str(i), "origin": row["start_A"], "end": row["end_A"],
                    "color": "#007489", "metadata": {"contact_id": row["id"], "kind": row["kind"]}}
                   for i, row in enumerate(segments)],
    }]


def bind(backend, manifest, scene_id, ref, *, visible=True, selected=None):
    if not manifest["inputs"] or manifest["kind"] in {"PeriodicBundle", "StatisticalDisorderModel"}:
        raise ValidationError("inspect the native artifact projection in its own cell")
    parent = manifest["inputs"][0]
    if ref.to_dict() != parent["ref"] or backend.effect_session().fingerprint(ref) != parent["fingerprint"]:
        raise RevisionConflict("scientific artifact and displayed source revision differ")
    groups = overlays_for_report(manifest, visible=visible, selected=selected)
    with backend._hold_backend_lock():
        backend.scientific_scene_ref(scene_id, structure_id=ref.id, expected_revision=ref.revision,
                                     frame_ref=ref.frame_ref)
        state = backend.get_state(scene_id)
        other_layers = [group for group in state.get("vector_overlays", []) if not group.get("scientific_artifact")]
        return backend.patch_state({
            "scientific_artifact": manifest["artifact_id"],
            "vector_overlays": [*other_layers, *groups],
        }, scene_id=scene_id)
