"""Lossless effect-session persistence and strict legacy migration.

Internal files store the scientific snapshot payload, not a CIF. CIF
export is a separate, lossy projection. Legacy scene files are copied
to a backup and rewritten as view configuration; migration does not
commit a structure.
"""

from __future__ import annotations

import json
import os
import shutil
import threading
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from typing import Any

from .crystal_codec import CrystalCodec
from .errors import MigrationError, PersistenceError
from .lineage import SiteLineage
from .properties import normalize_properties
from .refs import StructureRef
from .session import EffectSession
from .snapshot import snapshot_from_crystal

SCHEMA = "mattervis.effects/v2"
PREVIOUS_SCHEMA = "mattervis.effects/v1"
LEGACY_SCENE_VERSION = 1
# flock is per open-file description. A second descriptor in the thread
# that already holds the lock waits on itself, so re-entry is counted here.
_SESSION_LOCKS = threading.local()


def _lock_session_file(descriptor: int, *, release: bool) -> None:
    if os.name == "nt":
        import msvcrt

        os.lseek(descriptor, 0, os.SEEK_SET)
        msvcrt.locking(descriptor, msvcrt.LK_UNLCK if release else msvcrt.LK_LOCK, 1)
    else:
        import fcntl

        fcntl.flock(descriptor, fcntl.LOCK_UN if release else fcntl.LOCK_EX)


@contextmanager
def session_file_lock(path: str) -> Iterator[None]:
    """Exclusive lock for one effect-session file.

    Every process that commits or flushes that file takes this lock
    first. The thread that already holds it may re-enter. The lock is
    released on the way out, including when the body raises.
    """

    key = os.path.abspath(path)
    held = getattr(_SESSION_LOCKS, "depths", None)
    if held is None:
        held = {}
        _SESSION_LOCKS.depths = held
    depth = int(held.get(key, 0))
    if depth:
        held[key] = depth + 1
        try:
            yield
        finally:
            held[key] = depth
        return
    directory = os.path.dirname(key)
    if directory:
        os.makedirs(directory, exist_ok=True)
    descriptor = os.open(key + ".lock", os.O_CREAT | os.O_RDWR, 0o644)
    try:
        _lock_session_file(descriptor, release=False)
        held[key] = 1
        try:
            yield
        finally:
            _lock_session_file(descriptor, release=True)
    finally:
        os.close(descriptor)
        held.pop(key, None)


def adopt_committed(memory: EffectSession, disk: EffectSession) -> bool:
    """Copy committed frames from ``disk`` when that file is ahead.

    Candidates stay in ``memory``. Every published commit, undo or redo
    advances the frame's generation, even when the history cursor moves
    back. A stale process can therefore flush without reviving an undone
    revision. The next-revision clock also retains unpublished allocations.
    """

    changed = False
    with memory._lock, disk._lock:
        adopted: list[tuple[str, str]] = []
        for key in set(disk._frames):
            disk_rank = (disk._history_generation[key], disk._next_revision[key])
            memory_rank = (memory._history_generation.get(key, 0), memory._next_revision.get(key, 0))
            if disk_rank <= memory_rank:
                continue
            structure_id, frame_ref = key
            for revision_key in list(memory._viewer_names):
                if revision_key[0] == structure_id and revision_key[1] == frame_ref:
                    memory._viewer_names.pop(revision_key, None)
            memory._frames[key] = list(disk._frames[key])
            memory._cursor[key] = disk._cursor[key]
            memory._history_generation[key] = disk._history_generation[key]
            memory._next_revision[key] = disk._next_revision[key]
            for revision_key, name in disk._viewer_names.items():
                if revision_key[0] == structure_id and revision_key[1] == frame_ref:
                    memory._viewer_names[revision_key] = name
            adopted.append(key)
            changed = True
        if adopted:
            adopted_keys = set(adopted)
            for request_key, result in list(memory._requests.items()):
                frame_key = (result.output_ref.id, result.output_ref.frame_ref)
                if frame_key in adopted_keys:
                    memory._requests.pop(request_key, None)
            for request_key, result in disk._requests.items():
                frame_key = (result.output_ref.id, result.output_ref.frame_ref)
                if frame_key in adopted_keys:
                    memory._requests[request_key] = result
    return changed


def session_to_payload(session: EffectSession) -> dict[str, Any]:
    structures: dict[str, Any] = {}
    with session._lock:
        for (structure_id, frame_ref), revisions in session._frames.items():
            frame_key = f"{structure_id}\n{frame_ref}"
            structures[frame_key] = {
                "structure_id": structure_id,
                "frame_ref": frame_ref,
                "cursor": session._cursor[(structure_id, frame_ref)],
                "history_generation": session._history_generation[(structure_id, frame_ref)],
                "next_revision": session._next_revision.get(
                    (structure_id, frame_ref),
                    max(item.ref.revision for item in revisions) + 1,
                ),
                "revisions": [
                    _revision_payload(
                        item,
                        viewer_name=session._viewer_names.get(
                            (structure_id, frame_ref, item.ref.revision)
                        ),
                    )
                    for item in revisions
                ],
            }
        requests = {
            key: value.to_dict()
            for key, value in session._requests.items()
        }
    return {"schema": SCHEMA, "structures": structures, "requests": requests}


def save_session(session: EffectSession, path: str) -> None:
    directory = os.path.dirname(os.path.abspath(path))
    if directory:
        os.makedirs(directory, exist_ok=True)
    payload = session_to_payload(session)
    temporary = path + ".tmp"
    with open(temporary, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=2, sort_keys=True)
        handle.write("\n")
    os.replace(temporary, path)


def load_session(path: str) -> EffectSession:
    try:
        with open(path, "r", encoding="utf-8") as handle:
            payload = json.load(handle)
    except json.JSONDecodeError as exc:
        raise PersistenceError(f"corrupt session file: {path}") from exc
    except OSError as exc:
        raise PersistenceError(f"cannot read session file: {path}") from exc
    if not isinstance(payload, dict) or payload.get("schema") not in (PREVIOUS_SCHEMA, SCHEMA):
        raise PersistenceError(f"unknown effect-session schema in {path}")
    session = EffectSession()
    migrated = {}
    for frame in payload.get("structures", {}).values():
        structure_id = str(frame["structure_id"])
        frame_ref = str(frame["frame_ref"])
        built = []
        for item in frame["revisions"]:
            crystal = _crystal_from_payload(item["crystal"])
            ref = StructureRef(structure_id, int(item["revision"]), frame_ref)
            properties = normalize_properties(item.get("properties"))
            provenance = dict(item.get("provenance") or {})
            snapshot = snapshot_from_crystal(crystal, ref=ref, properties=properties, provenance=provenance)
            stored = snapshot.fingerprint
            if payload["schema"] == PREVIOUS_SCHEMA:
                stored = snapshot_from_crystal(crystal, ref=ref, properties=properties,
                                               provenance=provenance, _legacy_bonds=True).fingerprint
                migrated[(ref, stored)] = snapshot.fingerprint
            if stored != item["fingerprint"]:
                raise PersistenceError(
                    f"revision {structure_id}@{item['revision']} does not reload to its stored fingerprint"
                )
            from .session import _Revision

            built.append(
                _Revision(
                    ref=ref,
                    crystal=crystal,
                    properties=properties,
                    provenance=provenance,
                    fingerprint=snapshot.fingerprint,
                    snapshot=snapshot,
                )
            )
        key = (structure_id, frame_ref)
        session._frames[key] = built
        session._cursor[key] = int(frame["cursor"])
        derived = max(item.ref.revision for item in built) + 1
        session._next_revision[key] = max(int(frame.get("next_revision") or derived), derived)
        # Older session files carried only the allocation clock. Seed their
        # generation once, then count every history move independently.
        session._history_generation[key] = int(frame.get("history_generation", session._next_revision[key] - 1))
        for item, revision in zip(frame["revisions"], built):
            session._viewer_names[(revision.ref.id, revision.ref.frame_ref, revision.ref.revision)] = str(
                item.get("viewer_name") or f"{structure_id}@{revision.ref.revision}"
            )
    from .session import CommitResult

    for key, body in (payload.get("requests") or {}).items():
        if not isinstance(body, dict) or "output" not in body or "input" not in body:
            continue
        result = CommitResult(
            input_ref=StructureRef(body["input"]["id"], int(body["input"]["revision"]), body["input"].get("frame_ref", "0")),
            output_ref=StructureRef(body["output"]["id"], int(body["output"]["revision"]), body["output"].get("frame_ref", "0")),
            command=str(body.get("command") or ""),
            request_id=body.get("request_id"),
            candidate_id=str(body.get("candidate_id") or ""),
            mappings=list(body.get("mappings") or []),
            lineage=tuple(SiteLineage.from_dict(edge) for edge in body["lineage"]) if "lineage" in body else None,
            diagnostics=list(body.get("diagnostics") or []),
            warnings=list(body.get("property_warnings") or []),
            fingerprint=str(body.get("fingerprint") or ""),
            request_fingerprint=str(body.get("request_fingerprint") or ""),
            viewer_name=body.get("viewer_name"),
        )
        stored = session._frames.get((result.output_ref.id, result.output_ref.frame_ref), [])
        result.fingerprint = migrated.get((result.output_ref, result.fingerprint), result.fingerprint)
        match = next((item for item in stored if item.ref.revision == result.output_ref.revision), None)
        if match is None or match.fingerprint != result.fingerprint:
            continue
        session._requests[str(key)] = result
    return session


def migrate_legacy_session(
    path: str,
    *,
    known_structures: set[str] | None = None,
    output_path: str | None = None,
) -> dict[str, Any]:
    """Migrate a legacy scene file into view configuration.

    The original file is copied to ``path + '.bak'`` once. A second call
    on the migrated output is a no-op and does not commit structures.
    """

    try:
        with open(path, "r", encoding="utf-8") as handle:
            payload = json.load(handle)
    except json.JSONDecodeError as exc:
        raise MigrationError(f"corrupt session file: {path}") from exc
    if not isinstance(payload, dict):
        raise MigrationError("session file must be a JSON object")
    schema = payload.get("schema")
    if schema in {SCHEMA, "mattervis.session-migration/v1"}:
        return {"status": "already-migrated", "structural_commits": 0, "path": path}
    if schema not in (None,):
        raise MigrationError(f"unknown schema: {schema}")
    if payload.get("version") not in (None, LEGACY_SCENE_VERSION) or "scenes" not in payload:
        raise MigrationError("unrecognized legacy session shape")
    scenes = payload.get("scenes")
    if not isinstance(scenes, list):
        raise MigrationError("legacy scenes must be a list")
    migrated_scenes = []
    for scene in scenes:
        if not isinstance(scene, dict):
            raise MigrationError("legacy scene entry is not an object")
        structure_name = str(scene.get("structure_name") or "")
        if not structure_name:
            raise MigrationError(f"scene {scene.get('id')!r} has no structure reference")
        if known_structures is not None and structure_name not in known_structures:
            raise MigrationError(f"unresolved structure reference: {structure_name}")
        state = dict(scene.get("state_patch") or {})
        migrated_scenes.append(
            {
                "id": scene.get("id"),
                "label": scene.get("label"),
                "structure_name": structure_name,
                "view": {
                    "transforms": state.get("transforms") or [],
                    "display_mode": state.get("display_mode"),
                    "display_options": state.get("display_options") or [],
                    "polyhedron_specs": state.get("polyhedron_specs") or [],
                    "disorder_resolve": state.get("disorder_resolve"),
                    "disorder_replicas": state.get("disorder_replicas") or [],
                    "camera": scene.get("camera"),
                    "atom_groups": state.get("atom_groups") or [],
                    "bond_groups": state.get("bond_groups") or [],
                },
            }
        )
    backup = path + ".bak"
    if not os.path.exists(backup):
        shutil.copy2(path, backup)
    destination = output_path or path
    document = {
        "schema": "mattervis.session-migration/v1",
        "structural_commits": 0,
        "source_backup": os.path.basename(backup),
        "scenes": migrated_scenes,
    }
    temporary = destination + ".tmp"
    with open(temporary, "w", encoding="utf-8") as handle:
        json.dump(document, handle, indent=2, sort_keys=True)
        handle.write("\n")
    os.replace(temporary, destination)
    return {"status": "migrated", "structural_commits": 0, "path": destination, "backup": backup, "scenes": len(migrated_scenes)}


def export_structure(
    snapshot: Mapping[str, Any] | Any, crystal, *, fmt: str, representation: str | None = None,
) -> dict[str, Any]:
    """Export one explicit structure revision.

    ``internal`` is lossless. CIF warns when site properties or a
    non-periodic cluster cannot be fully represented.
    """

    from ..loader.cif_export import crystal_to_cif

    kind = str(fmt or "internal").lower()
    if kind == "internal":
        payload = snapshot.to_dict() if hasattr(snapshot, "to_dict") else dict(snapshot)
        return {"format": "internal", "text": json.dumps(payload, indent=2), "warnings": []}
    if kind != "cif":
        raise PersistenceError(f"unsupported structure export format: {fmt}")
    warnings = []
    properties = snapshot.properties if hasattr(snapshot, "properties") else ()
    if properties and any(properties):
        warnings.append("CIF export omits MatterVis site and structure property arrays; the internal snapshot keeps them")
    pbc = tuple(snapshot.pbc) if hasattr(snapshot, "pbc") else tuple(bool(value) for value in crystal.pbc)
    if pbc != (True, True, True):
        warnings.append(f"CIF export may not preserve PBC {list(pbc)}; the internal snapshot keeps the flags")
    text = crystal_to_cif(crystal, representation=representation)
    return {"format": "cif", "text": text, "warnings": warnings}


def _revision_payload(revision, viewer_name: str | None = None) -> dict[str, Any]:
    payload = {
        "revision": revision.ref.revision,
        "fingerprint": revision.fingerprint,
        "properties": revision.properties,
        "provenance": revision.provenance,
        "crystal": _crystal_payload(revision.crystal),
    }
    if viewer_name:
        payload["viewer_name"] = viewer_name
    return payload


def _crystal_payload(crystal) -> dict[str, Any]:
    """Versioned crystal envelope. Session files and scientific members share it."""
    return CrystalCodec().dump(crystal)


def _crystal_from_payload(payload: Mapping[str, Any]):
    return CrystalCodec().load(payload)



__all__ = [
    "SCHEMA",
    "adopt_committed",
    "export_structure",
    "load_session",
    "migrate_legacy_session",
    "save_session",
    "session_file_lock",
    "session_to_payload",
]
