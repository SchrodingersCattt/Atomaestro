"""Portable scientific operands, independent of a Scene or a workbench package.

Loader, session restore, and artifact preview all read crystals through
``CrystalCodec``. This module must not import ``mat_viewer.workbench``.
"""

from __future__ import annotations

import json

from .crystal_codec import (
    MAX_MEMBER_BYTES,
    CrystalCodec,
    content_digest,
    decode_structure_record,
    encode_structure_record,
)
from .errors import ValidationError
from .refs import StructureRef
from .snapshot import properties_from_fingerprint, snapshot_from_crystal


def native_file(path, *, required):
    """Recognize a native member without taking over other ASE JSON formats."""
    if not required and path.stat().st_size > MAX_MEMBER_BYTES:
        return None
    with path.open("rb") as handle:
        content = handle.read(MAX_MEMBER_BYTES + 1)
    if not required:
        try:
            data = json.loads(content)
        except (ValueError, UnicodeError):
            return None
        if not isinstance(data, dict) or not str(data.get("schema", "")).startswith(
            "atomaestro.structure-member/"
        ):
            return None
    return content


def native_bytes(crystal, snapshot):
    # A source path or local Scene name can differ between GUI and CLI.
    # These belong in the surrounding manifest, outside the scientific member.
    record = {
        "crystal": CrystalCodec().dump(crystal),
        "fingerprint": snapshot.fingerprint,
        "frame_ref": snapshot.ref.frame_ref,
        "properties": properties_from_fingerprint(snapshot.properties),
    }
    record["native_sha256"] = content_digest(encode_structure_record(record))
    return encode_structure_record(record)


def read_structure_member(content: bytes):
    """Decode one structure-member envelope and load its crystal with the codec.

    Native operands and artifact structure records share this read. Callers
    that require a sealed fingerprint use ``read_native``.
    """

    if len(content) > MAX_MEMBER_BYTES:
        raise ValidationError("native scientific member exceeds the 64 MiB archive limit")
    record = decode_structure_record(content)
    if "crystal" not in record:
        raise ValidationError("structure member has no crystal")
    crystal = CrystalCodec().load(record.pop("crystal"))
    return crystal, record


def read_native(content: bytes, *, expected_fingerprint=None, ref=None):
    """Restore and verify a scientific member, including v1 candidate operands."""
    if len(content) > MAX_MEMBER_BYTES:
        raise ValidationError("native scientific member exceeds the 64 MiB archive limit")
    record = decode_structure_record(content)
    fingerprint = record.get("fingerprint")
    if not fingerprint or (expected_fingerprint is not None and fingerprint != expected_fingerprint):
        raise ValidationError("native scientific member has a missing or unexpected fingerprint")
    checksum = record.pop("native_sha256", None)
    if checksum is not None and checksum != content_digest(encode_structure_record(record)):
        raise ValidationError("native scientific content does not match its sealed fingerprint")
    if "crystal" not in record:
        raise ValidationError("structure member has no crystal")
    frame_ref = record.get("frame_ref", ref.frame_ref if ref else "0")
    crystal = CrystalCodec().load(record["crystal"])
    properties = record.get("properties") or {}
    check = snapshot_from_crystal(
        crystal, ref=StructureRef("native", 1, frame_ref), properties=properties
    )
    if check.fingerprint != fingerprint:
        raise ValidationError("native scientific content does not match its sealed fingerprint")
    return crystal, properties, {"frame_ref": frame_ref, "fingerprint": fingerprint}


def native_bundle(path, *, name, title=None, source="native"):
    from pathlib import Path

    from .materialize import loaded_crystal_from_crystal

    path = Path(path)
    content = native_file(path, required=True)
    crystal, properties, evidence = read_native(content)
    bundle = loaded_crystal_from_crystal(crystal, name=name, title=title or name, source=source)
    bundle.cif_path = str(path)
    bundle.source_sha256 = content_digest(content)
    bundle.scientific_frame = evidence["frame_ref"]
    bundle.frame_info["scientific_properties"] = properties
    bundle.scene.update(cif_path=str(path), input_format="native")
    return bundle


__all__ = [
    "native_bundle",
    "native_bytes",
    "native_file",
    "read_native",
    "read_structure_member",
]
