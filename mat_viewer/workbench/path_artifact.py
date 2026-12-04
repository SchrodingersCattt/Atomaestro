"""Assemble the portable path.json document and the constructed path product."""

from __future__ import annotations

from importlib.metadata import version
from ..effects.crystal_codec import encode_json as encoded
from .contracts import Product


def correspondence_rows(source, targets, shifts):
    return [
        {
            "source_site_id": a.site_id,
            "target_site_id": b.site_id,
            "source_label": a.label,
            "target_label": b.label,
            "source_index": a.global_index,
            "target_index": b.global_index,
            "source_site_image": list(a.image_shift),
            "target_site_image": list(b.image_shift),
            "target_image": shift.tolist(),
        }
        for a, b, shift in zip(source.sites, targets, shifts)
    ]



def build_path_artifact(
    inputs,
    options,
    method,
    mapping_method,
    files,
    rows,
    pairs,
    errors,
    diagnostics,
    clashes,
    clash,
):
    source, target = inputs.snapshot, inputs.target_snapshot
    data = {
        "method": method,
        "parameter": "lambda",
        "length_unit": "angstrom",
        "trajectory": "path.extxyz",
        "frames": rows,
        "correspondence": pairs,
        "mapping_method": mapping_method,
        "endpoint_max_error_A": errors,
        "diagnostics": {
            **diagnostics,
            "hard_clashes": clashes,
            "hard_clash_scale": clash.details["scale_used"],
            "hard_clash_tolerance_A": clash.details["tolerance_used"],
        },
    }
    files["path.json"] = encoded(
        {
            "schema": "atomaestro.path/v1",
            **data,
            "parameters": options.model_dump(mode="json"),
            "source_fingerprint": source.fingerprint,
            "target_fingerprint": target.fingerprint,
            "molcryskit_version": version("molcrys-kit"),
        }
    )
    return Product(data, files=files, status="constructed")
