"""Register disorder previews against an immutable parent.

Generation itself lives in ``operations.disorder_ensemble``. This module
keeps the EffectSession transaction: sibling previews, cancellation, and
release when registration fails.
"""

from __future__ import annotations

from ..mck_compat.registry import require_supported_molcryskit, unverified_release_warning
from ..operations.disorder_ensemble import disorder_request, generate_realizations
from ..structure.disorder_status import candidate_resolution
from .errors import OperationRejected, RevisionConflict
from .refs import StructureRef


def preview_disorder_candidates(
    session, ref, *, method, count, seed, coupled, independent_assemblies, property_policy, cancelled,
):
    request = disorder_request(method, count, seed, coupled, independent_assemblies)
    # Refuse an unsupported MolCrysKit before any checkout or generation.
    installed = require_supported_molcryskit()
    snapshot = session.snapshot(ref)
    source = session.checkout(ref)
    imported = session.snapshot(StructureRef(ref.id, 1, ref.frame_ref))
    source_sha = dict(imported.provenance).get("source_sha256")
    notice = unverified_release_warning(installed)
    result = {
        "schema": "atomaestro.disorder-set/v1", "input": ref.to_dict(),
        "input_fingerprint": snapshot.fingerprint, "source_sha256": source_sha,
        "molcryskit_version": installed, **request,
        "candidates": [], "warnings": [notice] if notice else [],
    }

    def check_current():
        if cancelled and cancelled():
            raise OperationRejected("disorder candidate generation cancelled")
        if session.current_ref(ref.id, ref.frame_ref) != ref:
            raise RevisionConflict("the parent revision changed during disorder candidate generation")

    replicas, warnings = generate_realizations(source, snapshot, request, check_current=check_current)
    result["warnings"].extend(warnings)

    first_handle = {}
    retained = []
    try:
        for index, (crystal, kept_indices, kept_site_ids, identity) in enumerate(replicas):
            check_current()
            preview = session.preview(
                "commit_disorder_candidate",
                {
                    **request, "crystal": crystal, "kept_indices": kept_indices,
                    "kept_site_ids": kept_site_ids, "candidate_index": index,
                    "realization_id": identity, "input_fingerprint": snapshot.fingerprint,
                    "molcryskit_version": result["molcryskit_version"], "source_sha256": source_sha,
                    "generation_warnings": warnings,
                },
                structure_id=ref.id, expected_revision=ref.revision, frame_ref=ref.frame_ref,
                property_policy=property_policy,
            )
            retained.append(preview.candidate_id)
            duplicate_of = first_handle.setdefault(identity, preview.candidate_id)
            result["candidates"].append({
                "candidate_id": preview.candidate_id, "realization_id": identity,
                "fingerprint": preview.fingerprint, "n_sites": preview.n_sites,
                "index": index, "label": f"{method.capitalize()} {index + 1}",
                "kept_indices": kept_indices, "kept_site_ids": kept_site_ids,
                "duplicate_of": duplicate_of if duplicate_of != preview.candidate_id else None,
            })
        check_current()
    except Exception:
        session.release_previews(retained)
        raise
    result["resolution"] = candidate_resolution(result)
    return result
