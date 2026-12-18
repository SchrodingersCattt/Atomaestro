"""Single scientific session: snapshots, candidates, and atomic commits.

Display and Analysis receive snapshots. Only ``commit`` advances a
structure revision. Candidates stay out of the committed history until
that boundary succeeds.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from copy import deepcopy
from dataclasses import dataclass, field
from threading import RLock
from types import MappingProxyType
from typing import Any
from uuid import uuid4

from .analysis import AnalysisResult, analyze, canonical_query, query_key
from .errors import (
    InjectedFailure,
    OperationRejected,
    RevisionConflict,
    ValidationError,
)
from .lineage import SiteLineage, validate_lineage
from .operations import IMPLEMENTED_COMMANDS, Outcome, run_operation
from .properties import apply_property_policy, normalize_properties
from .refs import StructureRef
from .snapshot import ScientificSnapshot, snapshot_from_crystal


@dataclass
class _Revision:
    ref: StructureRef
    crystal: Any
    properties: dict[str, Any]
    provenance: dict[str, Any]
    fingerprint: str
    snapshot: ScientificSnapshot


@dataclass
class Candidate:
    candidate_id: str
    command: str
    input_ref: StructureRef
    request_id: str | None
    status: str
    mappings: list[dict[str, Any]]
    diagnostics: list[str]
    provenance: dict[str, Any]
    fingerprint: str
    crystal: Any
    properties: dict[str, Any]
    lineage: tuple[SiteLineage, ...]
    invalid_structure_fields: set[str]
    property_policy: dict[str, Any]
    request_fingerprint: str = ""
    sealed_mappings: tuple[str, ...] = ()
    sealed_lineage: tuple[SiteLineage, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "candidate_id": self.candidate_id,
            "command": self.command,
            "input": self.input_ref.to_dict(),
            "request_id": self.request_id,
            "status": self.status,
            "mappings": deepcopy(self.mappings),
            "lineage": [edge.as_dict() for edge in self.lineage],
            "diagnostics": list(self.diagnostics),
            "provenance": self.provenance,
            "fingerprint": self.fingerprint,
            "n_sites": int(sum(len(molecule) for molecule in self.crystal.molecules)),
        }


@dataclass(frozen=True, slots=True)
class CandidateView:
    """Detached preview. It does not carry the scientific crystal."""

    candidate_id: str
    command: str
    input_ref: StructureRef
    request_id: str | None
    status: str
    mappings: tuple
    lineage: tuple[SiteLineage, ...]
    diagnostics: tuple[str, ...]
    provenance: Mapping[str, Any]
    fingerprint: str
    n_sites: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "candidate_id": self.candidate_id,
            "command": self.command,
            "input": self.input_ref.to_dict(),
            "request_id": self.request_id,
            "status": self.status,
            "mappings": [deepcopy(dict(item)) for item in self.mappings],
            "lineage": [edge.as_dict() for edge in self.lineage],
            "diagnostics": list(self.diagnostics),
            "provenance": dict(self.provenance),
            "fingerprint": self.fingerprint,
            "n_sites": self.n_sites,
        }


@dataclass
class CommitResult:
    input_ref: StructureRef
    output_ref: StructureRef
    command: str
    request_id: str | None
    candidate_id: str
    mappings: list[dict[str, Any]]
    diagnostics: list[str]
    warnings: list[dict[str, str]]
    fingerprint: str
    request_fingerprint: str = ""
    idempotent_replay: bool = False
    viewer_name: str | None = None
    lineage: tuple[SiteLineage, ...] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": "committed",
            "command": self.command,
            "input": self.input_ref.to_dict(),
            "output": self.output_ref.to_dict(),
            "request_id": self.request_id,
            "candidate_id": self.candidate_id,
            "mappings": deepcopy(self.mappings),
            **({"lineage": [edge.as_dict() for edge in self.lineage]} if self.lineage is not None else {}),
            "diagnostics": list(self.diagnostics),
            "property_warnings": list(self.warnings),
            "fingerprint": self.fingerprint,
            "request_fingerprint": self.request_fingerprint,
            "idempotent_replay": self.idempotent_replay,
            "viewer_name": self.viewer_name,
        }


@dataclass
class Counters:
    structure_builds: int = 0
    scientific_computations: int = 0
    cache_hits: int = 0
    commits: int = 0
    rejected_commits: int = 0
    display_edits: int = 0


@dataclass
class EffectSession:
    """Authoritative structure revisions and their effect services."""

    counters: Counters = field(default_factory=Counters)
    _lock: RLock = field(default_factory=RLock)
    _frames: dict[tuple[str, str], list[_Revision]] = field(default_factory=dict)
    _cursor: dict[tuple[str, str], int] = field(default_factory=dict)
    _history_generation: dict[tuple[str, str], int] = field(default_factory=dict)
    _candidates: dict[str, Candidate] = field(default_factory=dict)
    _requests: dict[str, CommitResult] = field(default_factory=dict)
    _results: dict[str, AnalysisResult] = field(default_factory=dict)
    _analysis_cache: dict[str, str] = field(default_factory=dict)
    _viewer_names: dict[tuple[str, str, int], str] = field(default_factory=dict)
    _next_revision: dict[tuple[str, str], int] = field(default_factory=dict)

    def register(
        self,
        crystal,
        *,
        structure_id: str,
        frame_ref: str | int | None = "0",
        properties: Mapping[str, Any] | None = None,
        provenance: Mapping[str, Any] | None = None,
        viewer_name: str | None = None,
    ) -> StructureRef:
        """Register an imported crystal as revision 1 without copying later edits into it."""

        with self._lock:
            key = (str(structure_id), str(frame_ref))
            if key in self._frames:
                return self._frames[key][self._cursor[key]].ref
            ref = StructureRef(structure_id, 1, str(frame_ref))
            revision = self._make_revision(
                crystal.copy(),
                ref=ref,
                properties=normalize_properties(properties),
                provenance={"origin": "import", **dict(provenance or {})},
            )
            self._frames[key] = [revision]
            self._cursor[key] = 0
            self._history_generation[key] = 1
            # Revision numbers only increase. Undo never makes the next commit reuse one.
            self._next_revision[key] = 2
            self._viewer_names[(ref.id, ref.frame_ref, ref.revision)] = viewer_name or ref.id
            self.counters.structure_builds += 1
            return ref

    def has(self, structure_id: str, frame_ref: str | int | None = "0") -> bool:
        return (str(structure_id), str(frame_ref)) in self._frames

    def current_ref(self, structure_id: str, frame_ref: str | int | None = "0") -> StructureRef:
        with self._lock:
            return self._current(structure_id, frame_ref).ref

    def snapshot(self, ref: StructureRef | None = None, *, structure_id: str | None = None, frame_ref: str | int | None = None) -> ScientificSnapshot:
        with self._lock:
            revision = self._resolve(ref, structure_id=structure_id, frame_ref=frame_ref)
            return revision.snapshot

    def checkout(self, ref: StructureRef):
        """Return a private crystal copy. Callers cannot alias the stored object."""

        with self._lock:
            return self._resolve(ref).crystal.copy()

    def preview_disorder_candidates(
        self, ref: StructureRef, *, method="enumerate", count=5, seed=None,
        coupled=False, independent_assemblies=False, property_policy=None, cancelled=None,
    ) -> dict:
        """Generate retained sibling previews of one pinned scientific revision."""
        from .disorder_candidates import preview_disorder_candidates

        return preview_disorder_candidates(
            self, ref, method=method, count=count, seed=seed, coupled=coupled,
            independent_assemblies=independent_assemblies, property_policy=property_policy,
            cancelled=cancelled,
        )

    def export_scientific_revision(self, ref: StructureRef) -> dict:
        """Return the P1 CIF and its JSON provenance from the same explicit revision."""
        from .revision_export import export_scientific_revision

        return export_scientific_revision(self, ref)

    def candidate_parent(self, candidate_id: str) -> StructureRef:
        with self._lock:
            return self._candidates[candidate_id].input_ref

    def release_previews(self, candidate_ids: Iterable[str]) -> None:
        """Release discarded set members. Published revisions retain their history."""
        with self._lock:
            for candidate_id in candidate_ids:
                candidate = self._candidates.get(candidate_id)
                if candidate is not None and candidate.status != "committed":
                    del self._candidates[candidate_id]

    def fingerprint(self, ref: StructureRef | None = None, *, structure_id: str | None = None, frame_ref: str | int | None = None) -> str:
        return self.snapshot(ref, structure_id=structure_id, frame_ref=frame_ref).fingerprint

    def note_display_edit(self) -> None:
        """Record a view-only edit. This cannot advance a structure revision."""

        with self._lock:
            self.counters.display_edits += 1

    def analyze(self, ref: StructureRef, query: Mapping[str, Any]) -> AnalysisResult:
        with self._lock:
            revision = self._resolve(ref)
            query = canonical_query(query)
            key = f"{revision.ref.revision}:{query_key(revision.snapshot, query)}"
            cached = self._analysis_cache.get(key)
            if cached is not None:
                self.counters.cache_hits += 1
                return self._results[cached]
            self.counters.scientific_computations += 1
            result = analyze(revision.snapshot, query, result_id=f"analysis-{uuid4().hex[:12]}")
            self._results[result.result_id] = result
            self._analysis_cache[key] = result.result_id
            return result

    def result(self, result_id: str) -> AnalysisResult:
        with self._lock:
            try:
                return self._results[result_id]
            except KeyError as exc:
                raise KeyError(result_id) from exc

    def bind_result(self, result: AnalysisResult, ref: StructureRef) -> AnalysisResult:
        """Refuse to attach a result computed for a different revision or frame."""

        if result.ref.id != ref.id or result.ref.revision != ref.revision or result.ref.frame_ref != ref.frame_ref:
            raise RevisionConflict(
                "analysis result "
                f"{result.ref.id}@{result.ref.revision} frame {result.ref.frame_ref} "
                f"cannot bind to {ref.id}@{ref.revision} frame {ref.frame_ref}"
            )
        return result

    def preview(self, command: str, params: Mapping[str, Any] | None = None, **kwargs) -> Candidate:
        return self.operate(command, params, preview=True, **kwargs)

    def operate(
        self,
        command: str,
        params: Mapping[str, Any] | None = None,
        *,
        structure_id: str,
        expected_revision: int,
        frame_ref: str | int | None = "0",
        request_id: str | None = None,
        preview: bool = False,
        property_policy: Mapping[str, Any] | None = None,
        inject_failure: str | None = None,
        viewer_name: str | None = None,
    ) -> CandidateView | CommitResult:
        with self._lock:
            request_key = self._request_key(structure_id, frame_ref, request_id) if request_id else None
            incoming_request = _request_fingerprint(command, params, property_policy)
            if request_key and not preview and request_key in self._requests and inject_failure is None:
                return self._replay_request(self._requests[request_key], incoming_request, request_id=request_id)
            if inject_failure == "validate":
                self.counters.rejected_commits += 1
                raise InjectedFailure("injected validation failure")
            current = self._current(structure_id, frame_ref)
            if int(expected_revision) != current.ref.revision:
                self.counters.rejected_commits += 1
                raise RevisionConflict(
                    f"expected revision {expected_revision} but {current.ref.id} is at {current.ref.revision}"
                )
            if inject_failure == "construct":
                self.counters.rejected_commits += 1
                raise InjectedFailure("injected construction failure")
            outcome = run_operation(command, current.crystal.copy(), params or {})
            candidate, warnings = self._stage_outcome(
                command, outcome, property_policy, request_id, incoming_request,
                destination=current, source=current, status="preview" if preview else "ready",
            )
            if preview or inject_failure == "cancel":
                if inject_failure == "cancel":
                    candidate.status = "cancelled"
                return _public_candidate(candidate)
            if candidate.status == "cancelled":
                raise OperationRejected("cancelled candidates cannot be committed")
            return self._commit_locked(candidate, warnings=list(warnings), inject_failure=inject_failure, viewer_name=viewer_name)

    def preview_outcome(self, ref: StructureRef | None, command: str, outcome: Outcome, *,
                        parameters: Mapping[str, Any], property_policy=None,
                        destination_ref: StructureRef | None = None) -> CandidateView:
        """Stage an archived output, validating its ancestry against its scientific input."""
        with self._lock:
            destination = destination_ref or ref
            if destination is None:
                raise ValidationError("a candidate requires a destination revision")
            current = self._current(destination.id, destination.frame_ref)
            if current.ref != destination:
                raise RevisionConflict("the destination revision changed during computation")
            source = self._resolve(ref) if ref is not None else None
            if source is not None and self._current(ref.id, ref.frame_ref).ref != ref:
                raise RevisionConflict("the source revision changed during computation")
            fingerprint = _request_fingerprint(command, parameters, property_policy)
            candidate, _ = self._stage_outcome(
                command, outcome, property_policy, None, fingerprint,
                destination=current, source=source, status="preview",
            )
            return _public_candidate(candidate)

    def _stage_outcome(self, command, outcome, property_policy, request_id, request_fingerprint, *,
                       destination: _Revision, source: _Revision | None, status):
        ancestry = validate_lineage(outcome, source.snapshot if source is not None else None)
        properties, warnings = apply_property_policy(
            source.properties if source is not None else {}, property_policy, command=command,
            ancestry=ancestry, invalid_structure_fields=set(outcome.invalid_structure_fields),
        )
        candidate = Candidate(
            candidate_id=f"cand-{uuid4().hex[:12]}", command=command, input_ref=destination.ref,
            request_id=request_id, status=status, mappings=ancestry.mappings, lineage=ancestry.edges,
            diagnostics=list(outcome.diagnostics),
            provenance={**outcome.provenance, "scientific_source": source.ref.to_dict() if source else None},
            fingerprint="", crystal=outcome.crystal, properties=properties,
            invalid_structure_fields=set(outcome.invalid_structure_fields),
            property_policy=dict(property_policy or {}), request_fingerprint=request_fingerprint,
        )
        candidate.fingerprint = snapshot_from_crystal(
            candidate.crystal, ref=destination.ref, properties=properties, provenance=candidate.provenance,
        ).fingerprint
        candidate.sealed_lineage = ancestry.edges
        candidate.sealed_mappings = tuple(_mapping_token(item) for item in candidate.mappings)
        self._candidates[candidate.candidate_id] = candidate
        return candidate, warnings

    def commit_candidate(
        self,
        candidate_id: str,
        *,
        expected_revision: int,
        request_id: str | None = None,
        inject_failure: str | None = None,
        viewer_name: str | None = None,
    ) -> CommitResult:
        with self._lock:
            candidate = self._candidates.get(candidate_id)
            if candidate is None:
                raise KeyError(candidate_id)
            if candidate.status == "cancelled":
                raise OperationRejected("cancelled candidates cannot be committed")
            if candidate.status == "committed" and candidate.request_id:
                if request_id and request_id != candidate.request_id:
                    self.counters.rejected_commits += 1
                    raise RevisionConflict(
                        f"request_id {request_id!r} does not match the committed candidate"
                    )
                request_key = self._request_key(candidate.input_ref.id, candidate.input_ref.frame_ref, candidate.request_id)
                replay = self._requests.get(request_key)
                if replay is not None:
                    return self._replay_request(
                        replay,
                        candidate.request_fingerprint,
                        request_id=candidate.request_id,
                    )
            if request_id:
                request_key = self._request_key(candidate.input_ref.id, candidate.input_ref.frame_ref, request_id)
                existing = self._requests.get(request_key)
                if existing is not None:
                    return self._replay_request(
                        existing,
                        candidate.request_fingerprint,
                        request_id=request_id,
                    )
            if candidate.status == "committed":
                raise RevisionConflict(f"candidate {candidate_id} has already been committed")
            current = self._current(candidate.input_ref.id, candidate.input_ref.frame_ref)
            if current.ref.revision != candidate.input_ref.revision or int(expected_revision) != current.ref.revision:
                self.counters.rejected_commits += 1
                raise RevisionConflict(
                    f"candidate {candidate_id} was built at revision {candidate.input_ref.revision} "
                    f"but the structure is now at {current.ref.revision}"
                )
            if request_id:
                candidate.request_id = request_id
            return self._commit_locked(candidate, warnings=[], inject_failure=inject_failure, viewer_name=viewer_name)

    def cancel(self, candidate_id: str) -> CandidateView:
        with self._lock:
            candidate = self._candidates[candidate_id]
            if candidate.status == "committed":
                raise RevisionConflict(f"candidate {candidate_id} has already been committed")
            candidate.status = "cancelled"
            return _public_candidate(candidate)

    def checkout_candidate(self, candidate_id: str):
        """Return a private copy of a retained candidate crystal."""

        with self._lock:
            candidate = self._candidates.get(candidate_id)
            if candidate is None:
                raise KeyError(candidate_id)
            if candidate.status == "cancelled":
                raise OperationRejected("cancelled candidates cannot be checked out")
            return candidate.crystal.copy()

    def candidate_snapshot(self, candidate_id: str) -> dict[str, Any]:
        """Return a read-only site and bond snapshot for one candidate.

        The snapshot describes the candidate crystal. ``input`` is the
        revision it was built from. Reading it does not commit.
        """

        with self._lock:
            candidate = self._candidates.get(candidate_id)
            if candidate is None:
                raise KeyError(candidate_id)
            if candidate.status == "cancelled":
                raise OperationRejected("cancelled candidates have no structure snapshot")
            snapshot = snapshot_from_crystal(
                candidate.crystal,
                ref=candidate.input_ref,
                properties=candidate.properties,
                provenance=candidate.provenance,
            )
            return {
                "candidate_id": candidate.candidate_id,
                "command": candidate.command,
                "status": candidate.status,
                "input": candidate.input_ref.to_dict(),
                "preview": candidate.status != "committed",
                "lineage": [edge.as_dict() for edge in candidate.lineage],
                "snapshot": snapshot.to_dict(),
            }

    def candidate_input(self, candidate_id: str, parent: StructureRef):
        """Read a live candidate and its frozen scientific metadata in one operation."""
        with self._lock:
            candidate = self._candidates[candidate_id]
            if candidate.input_ref != parent:
                raise RevisionConflict("candidate does not belong to this parent revision")
            if candidate.status == "cancelled":
                raise OperationRejected("candidate was cancelled")
            snapshot = snapshot_from_crystal(candidate.crystal, ref=parent,
                                             properties=candidate.properties, provenance=candidate.provenance)
            if snapshot.fingerprint != candidate.fingerprint:
                raise OperationRejected("candidate fingerprint changed")
            return candidate.crystal.copy(), snapshot

    def find_request_replay(
        self,
        *,
        structure_id: str,
        frame_ref: str | int | None = "0",
        request_id: str | None = None,
        command: str,
        params: Mapping[str, Any] | None = None,
        property_policy: Mapping[str, Any] | None = None,
    ) -> CommitResult | None:
        """Return a recorded commit for this request without moving the pointer."""

        if not request_id:
            return None
        with self._lock:
            replay = self._requests.get(self._request_key(structure_id, frame_ref, request_id))
            if replay is None:
                return None
            return self._replay_request(
                replay,
                _request_fingerprint(command, params, property_policy),
                request_id=request_id,
            )

    def publication_checkpoint(self, candidate_id: str):
        """Keep a redo branch live only until a newly staged Scene installs."""
        with self._lock:
            parent = self.candidate_parent(candidate_id)
            key = (parent.id, parent.frame_ref)
            future = self._frames[key][self._cursor[key] + 1:]
            if not future:
                return None
            refs = {revision.ref for revision in future}
            reports = {k: v for k, v in self._results.items() if v.ref in refs}
            cache = {k: v for k, v in self._analysis_cache.items() if v in reports}
            return future, reports, cache

    def rollback_commit(self, result: CommitResult, checkpoint=None) -> StructureRef:
        """Undo a commit that never became the published structure.

        The request id is released so a later retry can commit again.
        The retired revision number is not reused.
        """

        with self._lock:
            key = (result.output_ref.id, result.output_ref.frame_ref)
            current = self._frames[key][self._cursor[key]]
            if current.ref != result.output_ref:
                raise RevisionConflict("cannot roll back a commit that is not current")
            if self._cursor[key] <= 0:
                raise ValidationError("cannot roll back the imported revision")
            self._frames[key].pop(self._cursor[key])
            self._cursor[key] -= 1
            self._history_generation[key] -= 1
            self._invalidate_revisions([current])
            self._viewer_names.pop((current.ref.id, current.ref.frame_ref, current.ref.revision), None)
            if checkpoint is not None:
                future, reports, cache = checkpoint
                self._frames[key].extend(future)
                self._results.update(reports)
                self._analysis_cache.update(cache)
            if result.request_id:
                self._requests.pop(
                    self._request_key(result.output_ref.id, result.output_ref.frame_ref, result.request_id),
                    None,
                )
            candidate = self._candidates.get(result.candidate_id)
            if candidate is not None and candidate.status == "committed":
                candidate.status = "ready"
            if self.counters.commits:
                self.counters.commits -= 1
            if self.counters.structure_builds:
                self.counters.structure_builds -= 1
            return self._frames[key][self._cursor[key]].ref

    def history_actions(self, ref: StructureRef) -> dict[str, bool]:
        """Return the available moves for this exact displayed revision."""
        with self._lock:
            key = (ref.id, ref.frame_ref)
            cursor = self._cursor[key]
            current = self._frames[key][cursor].ref == ref
            return {"undo": current and cursor > 0, "redo": current and cursor + 1 < len(self._frames[key])}

    def _check_history_revision(self, key, expected_revision):
        if expected_revision is None:
            return
        if type(expected_revision) is not int:
            raise ValidationError("expected_revision must be an integer")
        revision = self._frames[key][self._cursor[key]].ref.revision
        if revision != expected_revision:
            raise RevisionConflict(f"expected revision {expected_revision} but the current revision is {revision}")

    def undo(self, structure_id: str, frame_ref: str | int | None = "0", *, expected_revision=None) -> StructureRef:
        with self._lock:
            key = (str(structure_id), str(frame_ref))
            cursor = self._cursor[key]
            self._check_history_revision(key, expected_revision)
            if cursor <= 0:
                raise ValidationError("no structural operation to undo")
            self._cursor[key] = cursor - 1
            self._history_generation[key] += 1
            return self._frames[key][self._cursor[key]].ref

    def redo(self, structure_id: str, frame_ref: str | int | None = "0", *, expected_revision=None) -> StructureRef:
        with self._lock:
            key = (str(structure_id), str(frame_ref))
            cursor = self._cursor[key]
            self._check_history_revision(key, expected_revision)
            if cursor + 1 >= len(self._frames[key]):
                raise ValidationError("no structural operation to redo")
            self._cursor[key] = cursor + 1
            self._history_generation[key] += 1
            return self._frames[key][self._cursor[key]].ref

    def revisions(self, structure_id: str, frame_ref: str | int | None = "0") -> list[StructureRef]:
        with self._lock:
            key = (str(structure_id), str(frame_ref))
            limit = self._cursor[key] + 1
            return [item.ref for item in self._frames[key][:limit]]

    def viewer_name(self, ref: StructureRef) -> str:
        return self._viewer_names.get((ref.id, ref.frame_ref, ref.revision), ref.id)

    def capabilities(self) -> dict[str, Any]:
        return {
            "schema": "mattervis.operate/v1",
            "commands": [
                {"name": name, "implemented": True, "effect": "operate"}
                for name in IMPLEMENTED_COMMANDS
            ],
            "workflows": [
                {
                    "name": "delete_periodic_copy",
                    "implemented": True,
                    "steps": ["build_supercell", "delete_sites"],
                    "commits": 1,
                },
                {
                    "name": "disorder_candidates",
                    "implemented": True,
                    "input": "StructureRef",
                    "output": "atomaestro.disorder-set/v1",
                    "endpoint": "/api/v2/operate/disorder-candidates",
                    "effect": "preview",
                    "commits": 0,
                },
            ],
            "aliases_rejected": ["operate supercell", "supercell"],
        }

    def _commit_locked(self, candidate: Candidate, *, warnings, inject_failure, viewer_name) -> CommitResult:
        self._revalidate_candidate(candidate)
        if inject_failure == "persist":
            self.counters.rejected_commits += 1
            raise InjectedFailure("injected persistence failure")
        if inject_failure == "commit":
            self.counters.rejected_commits += 1
            raise InjectedFailure("injected commit-boundary failure")
        key = (candidate.input_ref.id, candidate.input_ref.frame_ref)
        current = self._frames[key][self._cursor[key]]
        if current.ref != candidate.input_ref:
            self.counters.rejected_commits += 1
            raise RevisionConflict("structure revision changed before commit")
        next_revision = self._allocate_revision(key)
        ref = StructureRef(current.ref.id, next_revision, current.ref.frame_ref)
        provenance = {
            "command": candidate.command,
            "parent": current.ref.to_dict(),
            "candidate_id": candidate.candidate_id,
            "request_id": candidate.request_id,
            **candidate.provenance,
            "lineage": [edge.as_dict() for edge in candidate.lineage],
        }
        revision = self._make_revision(
            candidate.crystal.copy(),
            ref=ref,
            properties=candidate.properties,
            provenance=provenance,
        )
        # Replace the redo branch only after the new revision exists, so a
        # failure while building it leaves the previous redo stack intact.
        # Retired numbers stay retired: the replacement gets a fresh revision.
        discarded = list(self._frames[key][self._cursor[key] + 1 :])
        kept = self._frames[key][: self._cursor[key] + 1]
        self._frames[key] = [*kept, revision]
        self._invalidate_revisions(discarded)
        self._cursor[key] = len(self._frames[key]) - 1
        self._history_generation[key] += 1
        name = viewer_name or f"{ref.id}@{ref.revision}"
        self._viewer_names[(ref.id, ref.frame_ref, ref.revision)] = name
        candidate.status = "committed"
        result = CommitResult(
            input_ref=candidate.input_ref,
            output_ref=ref,
            command=candidate.command,
            request_id=candidate.request_id,
            candidate_id=candidate.candidate_id,
            mappings=deepcopy(candidate.mappings),
            lineage=candidate.lineage,
            diagnostics=list(candidate.diagnostics),
            warnings=list(warnings),
            fingerprint=revision.fingerprint,
            request_fingerprint=candidate.request_fingerprint,
            viewer_name=name,
        )
        if candidate.request_id:
            self._requests[self._request_key(ref.id, ref.frame_ref, candidate.request_id)] = result
        self.counters.commits += 1
        self.counters.structure_builds += 1
        return result

    @staticmethod
    def _request_key(structure_id: str, frame_ref: str | int | None, request_id: str) -> str:
        return f"{structure_id}\n{frame_ref}\n{request_id}"

    def _revalidate_candidate(self, candidate: Candidate) -> None:
        from ..operations.scientific_warnings import capture_scientific_warnings

        failure = "candidate content no longer matches its sealed fingerprint and site mappings"
        try:
            # Inspect this thread's diagnostics without changing warnings.filters.
            # Phone requests can generate and commit on different threads.
            with capture_scientific_warnings() as diagnostics:
                probe = snapshot_from_crystal(
                    candidate.crystal,
                    ref=candidate.input_ref,
                    properties=candidate.properties,
                    provenance=candidate.provenance,
                )
        except (ValueError, UserWarning) as exc:
            self.counters.rejected_commits += 1
            raise OperationRejected(failure) from exc
        if any(
            item["category"] == "UserWarning"
            and item["message"].startswith("Bond record ")
            and "does not match the current coordinates" in item["message"]
            for item in diagnostics
        ):
            self.counters.rejected_commits += 1
            raise OperationRejected(failure)
        tokens = tuple(_mapping_token(item) for item in candidate.mappings)
        if (probe.fingerprint != candidate.fingerprint or tokens != candidate.sealed_mappings
                or candidate.lineage != candidate.sealed_lineage):
            self.counters.rejected_commits += 1
            raise OperationRejected(failure)

    def _replay_request(self, replay: CommitResult, incoming: str, *, request_id: str | None) -> CommitResult:
        """Return the recorded commit without moving the scientific pointer."""

        if replay.request_fingerprint != incoming:
            self.counters.rejected_commits += 1
            raise RevisionConflict(
                f"request_id {request_id!r} was already used for a different operation"
            )
        replay.idempotent_replay = True
        return replay

    def _allocate_revision(self, key: tuple[str, str]) -> int:
        nxt = self._next_revision.get(key)
        if nxt is None:
            existing = [item.ref.revision for item in self._frames.get(key, ())]
            nxt = (max(existing) if existing else 0) + 1
        self._next_revision[key] = int(nxt) + 1
        return int(nxt)

    def _invalidate_revisions(self, revisions: list[_Revision]) -> None:
        if not revisions:
            return
        retired = {
            (item.ref.id, item.ref.frame_ref, item.ref.revision)
            for item in revisions
        }
        dropped = [
            result_id
            for result_id, result in self._results.items()
            if (result.ref.id, result.ref.frame_ref, result.ref.revision) in retired
        ]
        for result_id in dropped:
            self._results.pop(result_id, None)
        if dropped:
            gone = set(dropped)
            self._analysis_cache = {
                key: value for key, value in self._analysis_cache.items() if value not in gone
            }

    def _current(self, structure_id: str, frame_ref: str | int | None) -> _Revision:
        key = (str(structure_id), str(frame_ref))
        try:
            return self._frames[key][self._cursor[key]]
        except KeyError as exc:
            raise KeyError(f"unknown structure {structure_id} frame {frame_ref}") from exc

    def _resolve(self, ref: StructureRef | None, *, structure_id: str | None = None, frame_ref: str | int | None = None) -> _Revision:
        if ref is None:
            if structure_id is None:
                raise ValidationError("a structure reference is required")
            return self._current(structure_id, "0" if frame_ref is None else frame_ref)
        key = (ref.id, ref.frame_ref)
        for revision in self._frames.get(key, ()):
            if revision.ref.revision == ref.revision:
                return revision
        raise KeyError(f"unknown revision {ref.id}@{ref.revision} frame {ref.frame_ref}")

    def _make_revision(self, crystal, *, ref: StructureRef, properties: dict[str, Any], provenance: dict[str, Any]) -> _Revision:
        snapshot = snapshot_from_crystal(crystal, ref=ref, properties=properties, provenance=provenance)
        return _Revision(
            ref=ref,
            crystal=crystal,
            properties=properties,
            provenance=dict(provenance),
            fingerprint=snapshot.fingerprint,
            snapshot=snapshot,
        )


def _public_candidate(candidate: Candidate) -> CandidateView:
    return CandidateView(
        candidate_id=candidate.candidate_id,
        command=candidate.command,
        input_ref=candidate.input_ref,
        request_id=candidate.request_id,
        status=candidate.status,
        mappings=tuple(MappingProxyType(deepcopy(item)) for item in candidate.mappings),
        lineage=candidate.lineage,
        diagnostics=tuple(candidate.diagnostics),
        provenance=MappingProxyType(deepcopy(candidate.provenance)),
        fingerprint=candidate.fingerprint,
        n_sites=int(sum(len(molecule) for molecule in candidate.crystal.molecules)),
    )


def _mapping_token(mapping: Mapping[str, Any]) -> str:
    return json.dumps(dict(mapping), sort_keys=True, separators=(",", ":"), default=str)


def _request_fingerprint(command: str, params: Mapping[str, Any] | None, property_policy: Mapping[str, Any] | None) -> str:
    body = {
        "command": str(command),
        "params": _plain_request_value(params or {}),
        "property_policy": _plain_request_value(property_policy or {}),
    }
    return json.dumps(body, sort_keys=True, separators=(",", ":"))


def _plain_request_value(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, Mapping):
        return {str(key): _plain_request_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain_request_value(item) for item in value]
    tolist = getattr(value, "tolist", None)
    if callable(tolist) and not isinstance(value, (str, bytes)):
        return _plain_request_value(tolist())
    if hasattr(value, "lattice") and hasattr(value, "molecules"):
        molecules = []
        for molecule in value.molecules:
            positions = getattr(molecule, "positions", [])
            molecules.append(
                {
                    "symbols": [str(symbol) for symbol in molecule.get_chemical_symbols()],
                    "positions": _plain_request_value(positions),
                }
            )
        return {
            "lattice": _plain_request_value(value.lattice),
            "pbc": [bool(item) for item in value.pbc],
            "molecules": molecules,
        }
    raise ValidationError(
        f"request parameters contain a non-canonical value of type {type(value).__name__}"
    )


__all__ = ["Candidate", "CandidateView", "CommitResult", "Counters", "EffectSession"]
