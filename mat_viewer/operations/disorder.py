from __future__ import annotations

import threading
import warnings
from collections import OrderedDict
from collections.abc import Iterable
from dataclasses import dataclass
from functools import lru_cache
from typing import Any
from .. import disorder

from ..mck_compat.disorder_resolver import DISORDER_RESOLVER_LOCK, resolver_composition_fault
from ..mck_compat.registry import (
    MolCrysKitCompatibilityError,
    installed_version_token,
    require_supported_molcryskit,
    with_unverified_release,
)
from ..structure.disorder_status import (
    CANDIDATES,
    DEGRADED,
    FAILURE,
    NO_DISORDER,
    DisorderResolution,
    DisorderSolverError,
    DisorderSummaries,
    content_token_is_hash,
    disorder_content_token,
)

_VALID_METHODS = {"optimal", "enumerate", "random"}
# Both desktop and phone preview sets use these MCK request limits.
MAX_CANDIDATES_PER_SET = 64
MAX_DISORDER_SEED = 2**32 - 1
# Upper bound of one Resolve request (``_coerce_count``).
_MAX_REPLICA_COUNT = 128


def confirmed_disorder_sites(crystal) -> set[str]:
    """Site IDs omitted by at least one public MolCrysKit exclusive realization."""
    from molcrys_kit.analysis.disorder import DisorderInfo, disorder_realizations

    if not DisorderInfo.from_crystal(crystal).has_disorder:
        return set()
    variants = disorder_realizations(crystal.to_ase(), policy="exclusive", minimum_image=True)
    return {
        str(site.site_id) for site in crystal.get_site_records()
        if any(not variant.mask[site.global_index] for variant in variants)
    }


def _confirmed_raw_indices(raw_atoms: list[dict[str, Any]], confirmed: set[str]) -> set[int]:
    """Raw-atom indices whose MolCrysKit site ID is in ``confirmed``.

    Membership comes from :func:`confirmed_disorder_sites`, not from an
    occupancy threshold, so a partial occupancy without a competing
    component is not a disorder site here.
    """
    return {
        index
        for index, atom in enumerate(raw_atoms)
        if isinstance(atom, dict) and str(atom.get("_mck_atom_id") or "") in confirmed
    }


def _coerce_method(method: Any) -> str:
    value = str(method or "enumerate").strip().lower()
    if value not in _VALID_METHODS:
        raise ValueError("method must be one of: optimal, enumerate, random")
    return value


def _coerce_count(count: Any, *, method: str) -> int:
    if method == "optimal":
        return 1
    try:
        value = int(count)
    except (TypeError, ValueError):
        value = 5
    return max(1, min(value, _MAX_REPLICA_COUNT))


def _coerce_seed(seed: Any) -> int | None:
    if seed in (None, ""):
        return None
    try:
        return int(seed)
    except (TypeError, ValueError):
        return None


@dataclass
class _ReplicaBatch:
    """One solver call, including whether a fallback path produced it."""

    replicas: list[tuple[Any, tuple[int, ...]]]
    resolution: DisorderResolution

    @property
    def status(self) -> str:
        return self.resolution.status


# The legacy index cache holds kept-index tuples only.
_REPLICA_CACHE_SIZE = 32
# Cached batches retain whole crystals, so bound both the number of calls and
# the crystals they hold. One request at the ``_coerce_count`` ceiling fits.
_REPLICA_CACHE_ENTRIES = 8
_REPLICA_CACHE_MAX_CRYSTALS = _MAX_REPLICA_COUNT
_REPLICA_CACHE: OrderedDict[tuple[Any, ...], _ReplicaBatch] = OrderedDict()
# Worker threads share the cache; get/move_to_end/evict run under one lock.
_REPLICA_CACHE_LOCK = threading.Lock()


def clear_disorder_replica_cache() -> None:
    """Drop cached ordered-replica calls, including the legacy index cache."""

    with _REPLICA_CACHE_LOCK:
        _REPLICA_CACHE.clear()
    _cached_mck_replicas.cache_clear()


def _parse_replica_items(replicas) -> list[tuple[Any, tuple[int, ...]]]:
    out: list[tuple[Any, tuple[int, ...]]] = []
    for item in replicas or []:
        if not isinstance(item, tuple) or len(item) != 2:
            continue
        crystal, kept_indices = item
        try:
            kept = tuple(sorted({int(idx) for idx in kept_indices}))
        except (TypeError, ValueError):
            continue
        cloned = crystal.copy() if callable(getattr(crystal, "copy", None)) else crystal
        out.append((cloned, kept))
    return out


def _fallback_notice(primary: BaseException) -> dict[str, str]:
    return {
        "source": "atomaestro",
        "category": "ResolverFallback",
        "message": (
            f"The CIF-path resolver raised {type(primary).__name__}: {primary}. "
            "The candidates come from the canonical in-memory crystal the loader "
            "reads; the status is not lowered."
        ),
    }


def _invoke_mck_replicas(
    cif_path: str,
    *,
    method: str,
    count: int,
    seed: int | None,
) -> _ReplicaBatch:
    """Run one generation. A primary failure is retried on the in-memory crystal.

    The retry reads the CIF through ``load_cif``, the same canonical reader the
    loader resolves (it accepts charge-typed symbols such as ``Fe3+``). Its
    candidates are therefore ``candidates`` with a ``ResolverFallback``
    notice, not ``degraded``. If both calls fail, or the retry returns
    nothing, the result is ``failure`` and nothing is cached.
    """

    from molcrys_kit.analysis.disorder import (
        generate_ordered_replicas_from_disordered_sites,
    )

    require_supported_molcryskit()
    with DISORDER_RESOLVER_LOCK, warnings.catch_warnings():
        # MCK's resolver currently trips NumPy 2.5's shape-assignment
        # deprecation inside its geometry path. The warning is unrelated to
        # the caller's operation and pytest treats deprecations as errors.
        warnings.filterwarnings(
            "ignore",
            message=r"Setting the shape on a NumPy array has been deprecated in NumPy 2\.5\.",
            category=DeprecationWarning,
        )
        try:
            replicas = generate_ordered_replicas_from_disordered_sites(
                cif_path,
                generate_count=count,
                method=method,
                random_seed=seed,
                return_kept_indices=True,
            )
        except Exception as primary:
            try:
                from ..structure.cif_parse import load_cif

                parsed = load_cif(cif_path)
                # The loaded crystal is a new object. The caller's crystal is untouched.
                replicas = generate_ordered_replicas_from_disordered_sites(
                    generate_count=count,
                    method=method,
                    random_seed=seed,
                    return_kept_indices=True,
                    crystal=parsed.crystal,
                )
            except Exception as secondary:
                return _ReplicaBatch(
                    [],
                    DisorderResolution.from_error(
                        FAILURE,
                        "the primary disorder resolver and the in-memory crystal "
                        "fallback both failed",
                        secondary,
                        path="crystal_fallback",
                    ),
                )
            parsed_rows = _parse_replica_items(replicas)
            if not parsed_rows:
                return _ReplicaBatch(
                    [],
                    DisorderResolution.from_error(
                        FAILURE,
                        "the in-memory crystal fallback returned no ordered candidates",
                        primary,
                        path="empty_candidates",
                    ),
                )
            return _ReplicaBatch(
                parsed_rows,
                DisorderResolution(
                    CANDIDATES,
                    "the disorder resolver returned ordered candidates from the "
                    "canonical in-memory crystal",
                    path="crystal_fallback",
                    warnings=(_fallback_notice(primary),),
                ),
            )
    parsed_rows = _parse_replica_items(replicas)
    if not parsed_rows:
        return _ReplicaBatch(
            [],
            DisorderResolution(
                FAILURE,
                "the disorder resolver returned no ordered candidates",
                path="empty_candidates",
            ),
        )
    return _ReplicaBatch(
        parsed_rows,
        DisorderResolution(
            CANDIDATES,
            "the disorder resolver returned ordered candidates",
            path="primary",
        ),
    )


def _compatibility_failure(exc: MolCrysKitCompatibilityError) -> DisorderResolution:
    """The version gate refused MolCrysKit. Resolve reports it and does not raise."""

    return DisorderResolution.from_error(FAILURE, exc.detail, exc, path="mck_compat")


def _replica_cache_key(cif_path: str, method: str, count: int, seed: int | None):
    return (
        disorder_content_token(cif_path),
        installed_version_token(),
        cif_path,
        method,
        count,
        seed,
    )


def _cached_replica_batch(key) -> _ReplicaBatch | None:
    with _REPLICA_CACHE_LOCK:
        cached = _REPLICA_CACHE.get(key)
        if cached is not None:
            _REPLICA_CACHE.move_to_end(key)
        return cached


def _cache_replica_batch(key, batch: _ReplicaBatch) -> None:
    token = key[0]
    if not content_token_is_hash(token) or batch.status == FAILURE:
        return
    if len(batch.replicas) > _REPLICA_CACHE_MAX_CRYSTALS:
        return
    with _REPLICA_CACHE_LOCK:
        _REPLICA_CACHE[key] = batch
        _REPLICA_CACHE.move_to_end(key)
        while len(_REPLICA_CACHE) > _REPLICA_CACHE_ENTRIES or (
            sum(len(item.replicas) for item in _REPLICA_CACHE.values())
            > _REPLICA_CACHE_MAX_CRYSTALS
        ):
            _REPLICA_CACHE.popitem(last=False)


def _call_mck_replicas(
    cif_path: str,
    *,
    method: str,
    count: int,
    seed: int | None,
) -> _ReplicaBatch:
    """One MolCrysKit generation, retaining each ordered crystal.

    Deterministic calls are cached by CIF content. Unseeded random calls and
    failed calls are not stored, so a later success is not stuck on the failure.
    """

    cacheable = not (method == "random" and seed is None)
    key = _replica_cache_key(cif_path, method, count, seed) if cacheable else None
    if key is not None and content_token_is_hash(key[0]):
        cached = _cached_replica_batch(key)
        if cached is not None:
            return cached
    try:
        batch = _invoke_mck_replicas(cif_path, method=method, count=count, seed=seed)
    except MolCrysKitCompatibilityError as exc:
        # The version gate must not escape the analysis entry as an exception.
        batch = _ReplicaBatch([], _compatibility_failure(exc))
    batch = _ReplicaBatch(batch.replicas, with_unverified_release(batch.resolution))
    if key is not None:
        _cache_replica_batch(key, batch)
    return batch


def _generate_mck_replicas(
    cif_path: str,
    *,
    method: str,
    count: int,
    seed: int | None,
) -> tuple[tuple[int, ...], ...]:
    batch = _call_mck_replicas(cif_path, method=method, count=count, seed=seed)
    if batch.status == FAILURE:
        raise DisorderSolverError(batch.resolution.detail)
    return tuple(kept for _crystal, kept in batch.replicas)


@lru_cache(maxsize=_REPLICA_CACHE_SIZE)
def _cached_mck_replicas(
    token: str,
    mck_version: str,
    cif_path: str,
    method: str,
    count: int,
    seed: int | None,
) -> tuple[tuple[int, ...], ...]:
    """Cache deterministic index tuples by content token, MCK release, and path.

    A failed generation raises and is therefore not stored. Unseeded random
    calls never reach this function.
    """

    return _generate_mck_replicas(cif_path, method=method, count=count, seed=seed)


def _mck_replicas(
    cif_path: str,
    *,
    method: str,
    count: int,
    seed: int | None,
) -> tuple[tuple[int, ...], ...]:
    if method == "random" and seed is None:
        return _generate_mck_replicas(
            cif_path,
            method=method,
            count=count,
            seed=seed,
        )
    return _cached_mck_replicas(
        disorder_content_token(cif_path),
        installed_version_token(),
        cif_path,
        method,
        count,
        seed,
    )


def _source_disorder_detected(bundle: Any) -> tuple[bool | None, dict[str, str] | None]:
    """Return source disorder status when the CIF scanner can determine it.

    MolCrysKit emits one ordered structure even for a fully ordered CIF, so
    treating any resolver result as a disorder replica makes the UI claim
    disorder where none exists.  Prefer the public ``scan_cif_disorder``
    contract and fall back to the raw atom provenance carried by MatterVis.
    ``None`` means the source could not be inspected; callers may continue
    resolving in that case for synthetic/test bundles.
    """
    cif_path = str(getattr(bundle, "cif_path", "") or "")
    scanner_status: bool | None = None
    scanner_warning: dict[str, str] | None = None
    if cif_path:
        try:
            from molcrys_kit.io import scan_cif_disorder

            info = scan_cif_disorder(cif_path)
            scanner_status = bool(getattr(info, "has_disorder", False))
        except Exception as exc:
            scanner_warning = {
                "source": "molcrys_kit",
                "category": type(exc).__name__,
                "message": str(exc),
            }

    raw_atoms = list(getattr(bundle, "raw_atoms", []) or [])
    if not raw_atoms:
        return scanner_status, scanner_warning
    for atom in raw_atoms:
        if not isinstance(atom, dict):
            continue
        if disorder.occupancy(atom) < 0.999:
            return True, scanner_warning
        for value in (
            *disorder.site_tags(atom),
            atom.get("_atom_site_disorder_group"),
            atom.get("_atom_site_disorder_assembly"),
        ):
            value = str(value or "").strip()
            if value and value not in {".", "?", "0"}:
                return True, scanner_warning
    if scanner_status is not None:
        return scanner_status, scanner_warning
    return None, scanner_warning


def _disorder_raw_indices(raw_atoms: list[dict[str, Any]]) -> set[int]:
    """Raw-atom indices with a refined occupancy below 1.

    This is only the resolver's early exit for an input without partial
    sites. It does not decide disorder membership; highlights use
    :func:`_confirmed_raw_indices`.
    """
    out: set[int] = set()
    for idx, atom in enumerate(raw_atoms):
        if not isinstance(atom, dict):
            continue
        if disorder.occupancy(atom) < 0.999:
            out.add(idx)
    return out


def _finish(
    rows,
    resolution: DisorderResolution,
    retained: dict[str, dict[str, Any]] | None = None,
    diagnostics: Iterable[dict[str, str]] = (),
) -> tuple[DisorderSummaries, dict[str, dict[str, Any]]]:
    """Wrap rows with their resolution. Captured diagnostics stay attached."""

    resolution = resolution.with_warnings(diagnostics)
    return DisorderSummaries(rows, resolution=resolution), retained or {}


def resolve_disorder(
    bundle: Any,
    *,
    method: str,
    count: int,
    seed: int | None = None,
) -> DisorderSummaries:
    summaries, _crystals = resolve_disorder_with_crystals(bundle, method=method, count=count, seed=seed)
    return summaries


def resolve_disorder_with_crystals(
    bundle: Any,
    *,
    method: str,
    count: int,
    seed: int | None = None,
) -> tuple[DisorderSummaries, dict[str, dict[str, Any]]]:
    """Return ordered-replica summaries for a loaded CIF bundle.

    Each summary carries ``highlight_indices`` -- the ``raw_atoms`` indices
    this replica selects differently from the optimal solution (the
    alternative orientation it chose), falling back to the disorder sites
    it keeps when it *is* the optimal one. Disorder sites are those
    MolCrysKit confirms (:func:`confirmed_disorder_sites`). MCK's
    ``kept_indices`` index directly into MatterVis ``raw_atoms`` (same
    bridge the loader uses for ``_is_minor``), and ``draw_atoms`` carry a
    ``_source_index`` back to ``raw_atoms``, so the renderer maps these by
    index -- the proven, label/coordinate-independent path.

    The summaries carry a ``resolution`` that follows the decision table in
    ``docs/agents/effects_api.md``. Diagnostics captured while loading and
    classifying the source are attached to it.
    """
    cif_path = str(getattr(bundle, "cif_path", "") or "")
    raw_atoms = list(getattr(bundle, "raw_atoms", []) or [])
    # Occupancy below 1 is this resolver's membership test. The structure
    # summary does not decide it. Enumerating an ordered atom list still
    # used to return MolCrysKit replicas. An empty raw-atom list is not
    # that signal: callers that only have a CIF path still go through
    # MolCrysKit.
    if raw_atoms and not _disorder_raw_indices(raw_atoms):
        return _finish(
            [],
            DisorderResolution(
                NO_DISORDER,
                "no partial-occupancy sites were found",
                path="occupancy",
            ),
        )

    source_crystal = getattr(bundle, "crystal", None)
    if not cif_path and source_crystal is None:
        return _finish(
            [],
            DisorderResolution(
                FAILURE,
                "disorder resolution has no CIF source or crystal to inspect",
                path="missing_source",
            ),
        )

    # Gate every MolCrysKit call below, including the canonical classifier.
    try:
        require_supported_molcryskit()
    except MolCrysKitCompatibilityError as exc:
        return _finish([], _compatibility_failure(exc))

    from .scientific_warnings import capture_scientific_warnings

    diagnostics: list[dict[str, str]] = []
    confirmed: set[str] = set()
    if source_crystal is None:
        from pathlib import Path

        if Path(cif_path).is_file():
            from ..structure.cif_parse import load_cif

            try:
                with capture_scientific_warnings() as captured:
                    source_crystal = load_cif(cif_path).crystal
            except Exception as exc:
                return _finish(
                    [],
                    DisorderResolution.from_error(
                        FAILURE,
                        "the CIF could not be loaded for disorder resolution",
                        exc,
                        path="load",
                    ),
                )
            diagnostics.extend(captured)
    if source_crystal is not None:
        try:
            with capture_scientific_warnings() as captured:
                confirmed = confirmed_disorder_sites(source_crystal)
        except Exception as exc:
            return _finish(
                [],
                DisorderResolution.from_error(
                    FAILURE,
                    "disorder inspection failed",
                    exc,
                    path="inspect",
                ),
                diagnostics=diagnostics,
            )
        diagnostics.extend(captured)
        if not confirmed:
            return _finish(
                [],
                DisorderResolution(
                    NO_DISORDER,
                    "the exclusive disorder policy found no competing sites",
                    path="exclusive",
                ),
                diagnostics=diagnostics,
            )
    if not cif_path:
        # The canonical classifier confirmed competing sites on an in-memory
        # crystal. The replica resolver and its index bridge need the CIF.
        return _finish(
            [],
            DisorderResolution(
                FAILURE,
                "disorder was confirmed, but there is no CIF source for the resolver",
                path="missing_source",
            ),
            diagnostics=diagnostics,
        )

    method = _coerce_method(method)
    count = _coerce_count(count, method=method)
    seed = _coerce_seed(seed)

    source_disorder, scanner_warning = _source_disorder_detected(bundle)
    if source_disorder is False:
        return _finish(
            [],
            DisorderResolution(
                NO_DISORDER,
                "the CIF scanner found no disorder",
                path="scanner",
                warnings=(scanner_warning,) if scanner_warning else (),
            ),
            diagnostics=diagnostics,
        )
    if scanner_warning:
        diagnostics.append(scanner_warning)

    optimal_batch = _call_mck_replicas(cif_path, method="optimal", count=1, seed=None)
    replica_batch = _call_mck_replicas(cif_path, method=method, count=count, seed=seed)
    if replica_batch.status == FAILURE or not replica_batch.replicas:
        return _finish([], replica_batch.resolution, diagnostics=diagnostics)

    optimal_full = optimal_batch.replicas
    replica_full = replica_batch.replicas
    optimal_sets = tuple(kept for _crystal, kept in optimal_full)
    replica_sets = tuple(kept for _crystal, kept in replica_full)

    disorder_sites = _confirmed_raw_indices(raw_atoms, confirmed)

    # MCK kept indices from the CIF path live in ``scan_cif_disorder`` space,
    # which does not line up with MatterVis ``raw_atoms`` (DAN-2: 1249 vs
    # 1081). Bridge them to raw-atom positions by coordinate so the diff and
    # the highlight are computed in the space the renderer resolves via
    # ``_source_index``. A batch from the canonical in-memory crystal already
    # uses its global site order, which is the raw-atom order
    # (``cif_parse._raw_atoms_from_crystal``); the loader maps it the same way.
    from ..structure.disorder_index import map_mck_indices_to_raw

    def _index_map(batch: _ReplicaBatch) -> dict[int, int]:
        indices = {int(i) for _crystal, kept in batch.replicas for i in kept}
        if batch.resolution.path == "crystal_fallback":
            return {i: i for i in indices if 0 <= i < len(raw_atoms)}
        if not indices:
            return {}
        return map_mck_indices_to_raw(cif_path, raw_atoms, indices)

    replica_map = _index_map(replica_batch)
    optimal_map = _index_map(optimal_batch)

    def _to_raw(indices: Iterable[int], idx_map: dict[int, int]) -> set[int]:
        return {idx_map[int(i)] for i in indices if int(i) in idx_map}

    optimal = (
        _to_raw(optimal_sets[0], optimal_map)
        if optimal_sets
        else _to_raw(replica_sets[0], replica_map)
    )

    out: list[dict[str, Any]] = []
    seen: set[tuple[int, ...]] = set()
    for index, kept_tuple in enumerate(replica_sets, start=1):
        if kept_tuple in seen:
            continue
        seen.add(kept_tuple)
        kept = _to_raw(kept_tuple, replica_map)
        added = sorted(kept - optimal)
        dropped = sorted(optimal - kept)
        if added:
            # The alternative-orientation atoms this replica selected.
            highlight = added
        else:
            # This replica equals the optimal solution; highlight the
            # disorder-involved sites it keeps so hover still shows what
            # orientation it selected.
            highlight = sorted(kept & disorder_sites)
        out.append(
            {
                "id": f"{method}-{index}",
                "label": f"{method.capitalize()} {index}",
                "method": method,
                "index": index,
                "kept_indices": list(kept_tuple),
                "kept_raw_indices": sorted(kept),
                "kept_count": len(kept_tuple),
                "highlight_indices": highlight,
                "added_indices": added,
                "dropped_indices": dropped,
            }
        )
    by_kept: dict[tuple[int, ...], Any] = {}
    for crystal, kept in replica_full:
        by_kept.setdefault(kept, crystal)
    retained: dict[str, dict[str, Any]] = {}
    for summary in out:
        kept_tuple = tuple(int(index) for index in summary["kept_indices"])
        crystal = by_kept.get(kept_tuple)
        if crystal is None:
            continue
        summary["candidate_id"] = str(summary["id"])
        fault = resolver_composition_fault(crystal)
        if fault:
            # The row stays so that the user can see it; the commit is refused.
            summary["incomplete"] = fault
            diagnostics.append(
                {
                    "category": "IncompleteRealization",
                    "source": "molcrys_kit",
                    "message": f"{summary['label']} cannot be committed: {fault}",
                }
            )
        retained[str(summary["id"])] = {
            "crystal": crystal.copy() if callable(getattr(crystal, "copy", None)) else crystal,
            "kept_indices": list(kept_tuple),
        }
    status = replica_batch.status
    detail = replica_batch.resolution.detail
    path = replica_batch.resolution.path
    error_type = replica_batch.resolution.error_type
    error_message = replica_batch.resolution.error_message
    if optimal_batch.status == FAILURE:
        # Rows exist, but their diff is against the first replica, not the
        # optimal selection.
        status = DEGRADED
        path = "optimal_reference"
        error_type = optimal_batch.resolution.error_type
        error_message = optimal_batch.resolution.error_message
        if optimal_batch.resolution.detail not in detail:
            detail = (
                f"{detail}; the optimal reference failed: "
                f"{optimal_batch.resolution.detail}"
            )
    if raw_atoms and not replica_map:
        # The index bridge produced nothing (for example a failed scan), so
        # every row has empty raw indices and highlights.
        status = DEGRADED
        path = "index_map"
        detail = (
            f"{detail}; MolCrysKit site indices could not be mapped onto the "
            "loaded atoms, so candidate highlights are unavailable"
        )
    return _finish(
        out,
        DisorderResolution(
            status,
            detail,
            path=path,
            error_type=error_type,
            error_message=error_message,
            warnings=replica_batch.resolution.warnings,
        ),
        retained,
        diagnostics=diagnostics,
    )
