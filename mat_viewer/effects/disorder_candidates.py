"""Review a bounded MolCrysKit disorder ensemble against an immutable parent."""

from __future__ import annotations

import hashlib
import json
import secrets
from importlib.metadata import version

from molcrys_kit.analysis.disorder import generate_ordered_replicas_from_disordered_sites

from ..operations.disorder import MAX_CANDIDATES_PER_SET, MAX_DISORDER_SEED, confirmed_disorder_sites
from ..operations.scientific_warnings import capture_scientific_warnings
from .errors import OperationRejected, RevisionConflict, ValidationError
from .refs import StructureRef


# The MCK exclusion graph allocates pairwise arrays for the expanded cell.
MAX_DISORDER_SITES = 2000


def disorder_request(method, count, seed, coupled, independent_assemblies):
    if method not in ("optimal", "enumerate", "random"):
        raise ValidationError("method must be optimal, enumerate or random")
    if type(count) is not int or not 1 <= count <= MAX_CANDIDATES_PER_SET:
        raise ValidationError(f"count must be an integer from 1 to {MAX_CANDIDATES_PER_SET}")
    if seed is not None and (type(seed) is not int or not 0 <= seed <= MAX_DISORDER_SEED):
        raise ValidationError(f"seed must be an integer from 0 to {MAX_DISORDER_SEED}")
    if not isinstance(coupled, bool) or not isinstance(independent_assemblies, bool):
        raise ValidationError("coupled and independent_assemblies must be booleans")
    return dict(
        method=method, count=count,
        seed=secrets.randbits(32) if method == "random" and seed is None else seed,
        coupled=coupled, independent_assemblies=independent_assemblies,
    )


def _realization_id(input_fingerprint, kept_site_ids):
    identity = json.dumps([input_fingerprint, sorted(kept_site_ids)], separators=(",", ":"))
    return hashlib.sha256(identity.encode("utf-8")).hexdigest()


def preview_disorder_candidates(
    session, ref, *, method, count, seed, coupled, independent_assemblies, property_policy, cancelled,
):
    request = disorder_request(method, count, seed, coupled, independent_assemblies)
    snapshot = session.snapshot(ref)
    if snapshot.n_sites > MAX_DISORDER_SITES:
        raise ValidationError(f"disorder generation supports up to {MAX_DISORDER_SITES} expanded sites")
    source = session.checkout(ref)
    input_by_id = {site.site_id: site for site in snapshot.sites}
    imported = session.snapshot(StructureRef(ref.id, 1, ref.frame_ref))
    source_sha = dict(imported.provenance).get("source_sha256")
    result = {
        "schema": "atomaestro.disorder-set/v1", "input": ref.to_dict(),
        "input_fingerprint": snapshot.fingerprint, "source_sha256": source_sha,
        "molcryskit_version": version("molcrys-kit"), **request,
        "candidates": [], "warnings": [],
    }

    def check_current():
        if cancelled and cancelled():
            raise OperationRejected("disorder candidate generation cancelled")
        if session.current_ref(ref.id, ref.frame_ref) != ref:
            raise RevisionConflict("the parent revision changed during disorder candidate generation")

    check_current()
    with capture_scientific_warnings() as warnings:
        confirmed = confirmed_disorder_sites(source)
        if confirmed:
            replicas = generate_ordered_replicas_from_disordered_sites(
                crystal=source, generate_count=1 if method == "optimal" else count,
                method=method, random_seed=request["seed"], coupled=coupled,
                independent_assemblies=independent_assemblies, return_kept_indices=True,
            )
        else:
            replicas = []
    check_current()
    result["warnings"].extend(warnings)
    if not confirmed:
        result["warnings"].append({
            "category": "NoExclusiveSites", "source": "molcrys_kit",
            "message": "The exclusive disorder policy found no competing refined sites.",
        })
        return result
    if not replicas:
        raise OperationRejected("MolCrysKit produced no ordered candidates for the selected policy")
    if len(replicas) > count:
        raise OperationRejected("MolCrysKit returned more candidates than requested")

    first_handle = {}
    retained = []
    try:
        for index, (crystal, kept) in enumerate(replicas):
            check_current()
            sites = crystal.get_site_records()
            kept_site_ids = [str(site.site_id) for site in sites]
            kept_indices = [int(i) for i in kept]
            occupancies = {str(site.site_id): site.occupancy for site in sites}
            if not occupancies.keys() <= input_by_id.keys():
                raise OperationRejected("the replica has a site without a stable source identity")
            # Some MCK versions normalize even a lone partial site to one.
            # Refuse that replica if the MCK exclusive policy found no choice
            # for the affected site. A mixed source can contain both cases.
            for site_id in input_by_id.keys() - confirmed:
                if occupancies.get(site_id) != input_by_id[site_id].occupancy:
                    raise OperationRejected(f"the resolver changed unselected refined site {site_id}")
            identity = _realization_id(snapshot.fingerprint, kept_site_ids)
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
    return result
