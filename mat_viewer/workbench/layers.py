"""Project a verified report's source-Cartesian segments onto an existing Scene."""

from ..effects.errors import ValidationError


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
