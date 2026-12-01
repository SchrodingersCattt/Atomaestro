"""Project a verified report's source-Cartesian segments onto an existing Scene."""

from ..effects.errors import RevisionConflict, ValidationError


def overlays_for_report(manifest, *, visible=True, selected=None, network_index=None, kinds=None):
    data = manifest["data"]
    segments = data.get("segments", [])
    if selected is not None:
        segments = [row for row in segments if str(row["id"]) == selected]
        if not segments:
            raise ValidationError("the selected contact is absent from this report")
    if manifest["capability"] == "polyhedron_network":
        networks = data.get("networks", [])
        if network_index is None:
            network_index = segments[0]["network_index"] if selected is not None else 0
        if type(network_index) is not int or not 0 <= network_index < len(networks):
            raise ValidationError("select an existing network realization by its zero-based index")
        segments = [row for row in segments if row["network_index"] == network_index]
        if selected is not None and not segments:
            raise ValidationError("the selected contact belongs to another network realization")
    elif network_index is not None:
        raise ValidationError("network_index applies to polyhedron_network reports")
    if kinds is not None:
        if not isinstance(kinds, list) or not all(isinstance(kind, str) and kind for kind in kinds):
            raise ValidationError("kinds must be a list of contact families, subtypes or relations")
        segments = [row for row in segments if row["kind"] in kinds or row.get("subtype") in kinds]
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
