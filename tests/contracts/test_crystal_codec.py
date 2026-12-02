"""One versioned crystal codec for sessions, native members, and structure records."""

from __future__ import annotations

import ast
from pathlib import Path

import numpy as np
import pytest
from ase import Atoms
from molcrys_kit.structures.crystal import MolecularCrystal

from mat_viewer.effects import EffectSession
from mat_viewer.effects.crystal_codec import CRYSTAL_SCHEMA, CRYSTAL_VERSION, CrystalCodec, encode_structure_record
from mat_viewer.effects.errors import ValidationError
from mat_viewer.effects.native_io import native_bytes, read_native, read_structure_member


def _crystal():
    lattice = np.eye(3) * 8.0
    atoms = Atoms("OH", positions=[[0.0, 0.0, 0.0], [0.9, 0.0, 0.0]], cell=lattice, pbc=True)
    crystal = MolecularCrystal(lattice, [atoms], pbc=(True, True, True))
    session = EffectSession()
    ref = session.register(crystal, structure_id="codec")
    return session, ref, session.checkout(ref)


def test_codec_version_round_trip_accepts_legacy_body_and_rejects_unknown_version():
    _session, ref, crystal = _crystal()
    codec = CrystalCodec()
    payload = codec.dump(crystal)
    assert payload["schema"] == CRYSTAL_SCHEMA
    assert payload["version"] == CRYSTAL_VERSION
    restored = codec.load(payload)
    assert [str(site.site_id) for site in restored.get_site_records()] == [
        str(site.site_id) for site in crystal.get_site_records()
    ]
    legacy = codec.load(payload["crystal"])
    assert len(list(legacy.get_site_records())) == len(list(crystal.get_site_records()))
    with pytest.raises(ValidationError, match="unsupported crystal codec"):
        codec.load({"schema": "atomaestro.crystal/v2", "version": 2, "crystal": payload["crystal"]})
    assert ref.revision == 1


def test_native_member_and_structure_record_share_the_codec_read_path():
    session, ref, crystal = _crystal()
    snapshot = session.snapshot(ref)
    native = native_bytes(crystal, snapshot)
    restored, properties, evidence = read_native(native, expected_fingerprint=snapshot.fingerprint)
    assert evidence["fingerprint"] == snapshot.fingerprint
    assert properties == {} or isinstance(properties, dict)
    assert [str(site.site_id) for site in restored.get_site_records()] == [
        str(site.site_id) for site in crystal.get_site_records()
    ]
    member = encode_structure_record({
        "crystal": CrystalCodec().dump(crystal),
        "index_map": [0, 1],
        "lineage": [],
    })
    loaded, record = read_structure_member(member)
    assert record["index_map"] == [0, 1]
    assert record["lineage"] == []
    assert [str(site.site_id) for site in loaded.get_site_records()] == [
        str(site.site_id) for site in restored.get_site_records()
    ]


def test_loader_sources_do_not_import_workbench():
    root = Path(__file__).resolve().parents[2] / "mat_viewer" / "loader"
    offenders = []
    for path in root.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module and "workbench" in node.module:
                offenders.append(f"{path.name}:{node.lineno} imports {node.module}")
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if "workbench" in alias.name:
                        offenders.append(f"{path.name}:{node.lineno} imports {alias.name}")
    assert offenders == []
