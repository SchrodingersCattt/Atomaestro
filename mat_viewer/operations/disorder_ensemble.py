"""One disorder-ensemble generator for session previews and workbench assembly.

EffectSession registration stays in ``effects.disorder_candidates``. Replica
assembly calls this function, or reads a frozen ``disorder_candidates``
archive, instead of keeping a second generator.
"""

from __future__ import annotations

import hashlib
import json
import secrets
from typing import NamedTuple

from molcrys_kit.analysis.disorder import generate_ordered_replicas_from_disordered_sites

from ..effects.errors import OperationRejected, ValidationError
from ..mck_compat.disorder_resolver import DISORDER_RESOLVER_LOCK, resolver_composition_fault
from ..mck_compat.registry import require_supported_molcryskit
from .budgets import MAX_DISORDER_SITES
from .disorder import MAX_CANDIDATES_PER_SET, MAX_DISORDER_SEED, confirmed_disorder_sites
from .scientific_warnings import capture_scientific_warnings

# The MCK exclusion graph allocates pairwise arrays for the expanded cell.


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


class Realization(NamedTuple):
    crystal: object
    kept_indices: list[int]
    kept_site_ids: list[str]
    realization_id: str


def generate_realizations(source, snapshot, request, *, check_current=lambda: None):
    """Generate one bounded set for inspection or explicit per-cell assembly.

    The Dash Operate panel, REST, the CLI, and replica assembly all reach
    MolCrysKit here, so the version gate runs first. A missing, unparseable,
    or out-of-range release raises ``MolCrysKitCompatibilityError`` before
    any MolCrysKit call.
    """
    require_supported_molcryskit()
    if snapshot.n_sites > MAX_DISORDER_SITES:
        raise ValidationError(f"disorder generation supports up to {MAX_DISORDER_SITES} expanded sites")
    check_current()
    with capture_scientific_warnings() as warnings:
        confirmed = confirmed_disorder_sites(source)
        if confirmed:
            with DISORDER_RESOLVER_LOCK:
                replicas = generate_ordered_replicas_from_disordered_sites(
                    crystal=source, generate_count=1 if request["method"] == "optimal" else request["count"],
                    method=request["method"], random_seed=request["seed"], coupled=request["coupled"],
                    independent_assemblies=request["independent_assemblies"], return_kept_indices=True,
                )
        else:
            replicas = []
    check_current()
    if not confirmed:
        warnings.append({"category": "NoExclusiveSites", "source": "molcrys_kit",
                         "message": "The exclusive disorder policy found no competing refined sites."})
        return [], warnings
    if not replicas:
        raise OperationRejected("MolCrysKit produced no ordered candidates for the selected policy")
    if len(replicas) > request["count"]:
        raise OperationRejected("MolCrysKit returned more candidates than requested")
    inputs = {s.site_id: s for s in snapshot.sites}
    results, refused = [], []
    for crystal, kept in replicas:
        check_current()
        reason = resolver_composition_fault(crystal)
        if reason:
            refused.append(reason)
            continue
        sites = crystal.get_site_records()
        ids = [str(s.site_id) for s in sites]
        occupancies = {str(s.site_id): s.occupancy for s in sites}
        if not occupancies.keys() <= inputs.keys():
            raise OperationRejected("the replica has a site without a stable source identity")
        # Older MCK versions can normalize unrelated partial sites to one.
        for site_id in inputs.keys() - confirmed:
            if occupancies.get(site_id) != inputs[site_id].occupancy:
                raise OperationRejected(f"the resolver changed unselected refined site {site_id}")
        results.append(Realization(crystal, [int(i) for i in kept], ids, _realization_id(snapshot.fingerprint, ids)))
    if not results:
        raise OperationRejected(f"MolCrysKit reports an incomplete ordered structure: {refused[0]}")
    for reason in refused:
        warnings.append({"category": "IncompleteRealization", "source": "molcrys_kit",
                         "message": f"An ordered candidate was left out: {reason}"})
    return results, warnings
