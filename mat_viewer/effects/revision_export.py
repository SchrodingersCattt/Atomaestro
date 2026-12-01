"""CIF and machine-readable evidence for the same scientific revision."""

from copy import deepcopy
from hashlib import sha256
from importlib.metadata import version

from .persistence import export_structure
from .refs import StructureRef
from .snapshot import to_jsonable


def export_scientific_revision(session, ref: StructureRef) -> dict:
    # Undo plus a new commit can retire a redo revision. Acquire both the
    # snapshot and detached crystal from the same immutable history entry.
    with session._lock:
        snapshot = session.snapshot(ref)
        crystal = session.checkout(ref)
        imported = session.snapshot(StructureRef(ref.id, 1, ref.frame_ref))
    exported = export_structure(snapshot, crystal, fmt="cif", representation="p1")
    cif = exported["text"]
    provenance = deepcopy(dict(snapshot.provenance))
    provenance.update(
        schema="atomaestro.revision-provenance/v1",
        output=ref.to_dict(),
        source_sha256=dict(imported.provenance).get("source_sha256"),
        source_fingerprint=imported.fingerprint,
        fingerprint=snapshot.fingerprint,
        cif_sha256=sha256(cif.encode("utf-8")).hexdigest(),
        representation="p1",
        writer={"name": "molcrys-kit", "version": version("molcrys-kit")},
        export_warnings=exported["warnings"],
        scientific_snapshot=snapshot.to_dict(),
    )
    # Persistence rehydrates this dataclass as its lossless JSON projection.
    audit = getattr(crystal, "_persisted_disorder_provenance_json", None)
    if audit is None:
        audit = getattr(crystal, "disorder_provenance", None)
    if audit is not None:
        provenance["disorder_provenance"] = to_jsonable(audit)
    return {"schema": "atomaestro.scientific-export/v1", "cif": cif, "provenance": provenance}
