"""Project a constructed disorder_candidates archive onto session previews.

The Operate panel starts generation through the workbench artifact path
and only then stages members at the existing commit boundary.
"""

from __future__ import annotations

from pathlib import Path as FilePath

from ..effects.errors import OperationRejected
from ..structure.disorder_status import candidate_resolution
from ..workbench.service import ScientificWorkbench


def scientific_workbench(backend) -> ScientificWorkbench:
    return ScientificWorkbench(
        backend.effect_session(),
        FilePath(backend.root_dir) / ".local" / "scientific-artifacts",
    )


def project_disorder_artifact(board, manifest, *, property_policy=None, cancelled=None):
    """Stage each archived realization and return the Operate-panel row shape."""
    data = manifest.get("data") or {}
    params = manifest.get("effective_parameters") or manifest.get("parameters") or {}
    parent = (manifest.get("inputs") or [{}])[0]
    method = data.get("method") or params.get("method") or "enumerate"
    rows = []
    first = {}
    retained = []
    try:
        for index, report in enumerate(data.get("members") or []):
            if cancelled and cancelled():
                raise OperationRejected("scientific job was cancelled")
            evidence = report.get("evidence") or {}
            view = board.preview(
                manifest["artifact_id"], index, property_policy=property_policy
            )
            retained.append(view.candidate_id)
            identity = evidence.get("realization_id")
            duplicate_of = first.setdefault(identity, view.candidate_id)
            rows.append(
                {
                    "candidate_id": view.candidate_id,
                    "realization_id": identity,
                    "fingerprint": view.fingerprint,
                    "n_sites": view.n_sites,
                    "index": index,
                    "label": report.get("label") or f"{str(method).capitalize()} {index + 1}",
                    "kept_indices": list(evidence.get("kept_indices") or []),
                    "kept_site_ids": list(evidence.get("kept_site_ids") or []),
                    "duplicate_of": duplicate_of if duplicate_of != view.candidate_id else None,
                }
            )
    except Exception:
        board.session.release_previews(retained)
        raise
    projected = {
        "schema": "atomaestro.disorder-set/v1",
        "ensemble_artifact_id": manifest["artifact_id"],
        "input": parent.get("ref"),
        "input_fingerprint": parent.get("fingerprint"),
        "source_sha256": parent.get("source_sha256"),
        "molcryskit_version": manifest.get("molcryskit_version"),
        "method": method,
        "count": data.get("requested_count", params.get("count")),
        "seed": data.get("effective_seed", params.get("seed")),
        "coupled": params.get("coupled", False),
        "independent_assemblies": params.get("independent_assemblies", False),
        "candidates": rows,
        "warnings": list(manifest.get("warnings") or []),
    }
    projected["resolution"] = candidate_resolution(projected)
    return projected
