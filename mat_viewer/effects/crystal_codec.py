"""Versioned crystal serialization shared by sessions, native members, and artifacts.

Session files, native scientific members, and artifact structure records all
store one crystal body. ``CrystalCodec`` is that body. Existing files that
predate the envelope still load: a bare lattice/molecule mapping is version 1.
"""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Mapping
from typing import Any

import numpy as np
from ase import Atoms
from molcrys_kit.constants.config import (
    KEY_ASSEMBLY,
    KEY_ATOM_ID,
    KEY_DISORDER_GROUP,
    KEY_LABEL,
    KEY_OCCUPANCY,
)
from molcrys_kit.structures.molecule import CrystalMolecule

from .errors import PersistenceError, ValidationError
from ..structure.snapshot import crystal_from_molecules
from .snapshot import _stored_or_live, canonical_metadata, to_jsonable


CRYSTAL_SCHEMA = "atomaestro.crystal/v1"
CRYSTAL_VERSION = 1
MEMBER_SCHEMA = "atomaestro.structure-member/v1"
MAX_MEMBER_BYTES = 64 * 1024 * 1024


def content_digest(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def encode_json(value) -> bytes:
    return json.dumps(
        value, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")


def encode_structure_record(record: dict) -> bytes:
    """Keep MCK's missing-ADP NaNs and infinities in standards-compliant JSON."""
    special = []

    def walk(value, path):
        if isinstance(value, dict):
            return {key: walk(value[key], [*path, key]) for key in sorted(value, key=str)}
        if isinstance(value, (tuple, list)):
            return [walk(item, [*path, index]) for index, item in enumerate(value)]
        if isinstance(value, float) and not math.isfinite(value):
            special.append([path, str(value)])
            return None
        return value

    content = walk(record, [])
    return encode_json({"schema": MEMBER_SCHEMA, "record": content, "nonfinite": special})


def decode_structure_record(content: bytes) -> dict:
    native = json.loads(content)
    if native.get("schema") != MEMBER_SCHEMA:
        raise ValidationError("unsupported native structure member schema")
    record = native["record"]
    for path, token in native["nonfinite"]:
        if not path or token not in {"inf", "-inf", "nan"}:
            raise ValidationError("invalid nonfinite value in scientific structure")
        owner = record
        for key in path[:-1]:
            owner = owner[key]
        owner[path[-1]] = float(token)
    return record


class CrystalCodec:
    """Dump and load one MolecularCrystal at ``atomaestro.crystal/v1``."""

    schema = CRYSTAL_SCHEMA
    version = CRYSTAL_VERSION

    def dump(self, crystal) -> dict[str, Any]:
        return {"schema": self.schema, "version": self.version, "crystal": self.dump_body(crystal)}

    def dump_body(self, crystal) -> dict[str, Any]:
        try:
            if getattr(crystal, "extra_arrays", None):
                to_jsonable(crystal.extra_arrays)
            chemistry = _stored_or_live(crystal, "chemistry")
            disorder = _stored_or_live(crystal, "disorder_provenance")
            metadata = canonical_metadata(getattr(crystal, "metadata", None))
        except ValidationError as exc:
            raise PersistenceError(str(exc)) from exc
        moiety = getattr(crystal, "formula_moiety", None)
        if moiety is not None and not isinstance(moiety, str):
            raise PersistenceError("crystal.formula_moiety is not representable")
        molecules = []
        for molecule in crystal.molecules:
            try:
                info = to_jsonable(dict(getattr(molecule, "info", None) or {}))
                arrays = {
                    str(name): to_jsonable(np.asarray(values).tolist())
                    for name, values in molecule.arrays.items()
                    if name not in {"positions", "numbers"}
                }
            except ValidationError as exc:
                raise PersistenceError(str(exc)) from exc
            molecules.append(
                {
                    "symbols": list(molecule.get_chemical_symbols()),
                    "positions": np.asarray(molecule.positions, dtype=float).tolist(),
                    "info": info,
                    "arrays": arrays,
                    "graph_edges": _graph_edges_payload(molecule),
                }
            )
        body = {
            "lattice": np.asarray(crystal.lattice, dtype=float).tolist(),
            "pbc": [bool(value) for value in crystal.pbc],
            "molecules": molecules,
            "metadata": metadata,
            "chemistry": chemistry,
            "disorder_provenance": disorder,
        }
        if moiety is not None:
            body["formula_moiety"] = moiety
        if getattr(crystal, "extra_arrays", None):
            body["extra_arrays"] = to_jsonable(crystal.extra_arrays)
        if getattr(crystal, "_calc_results", None):
            body["calculator_results"] = to_jsonable(crystal._calc_results)
        return body

    def load(self, payload: Mapping[str, Any]):
        return self.load_body(self._unwrap(payload))

    def _unwrap(self, payload: Mapping[str, Any]) -> Mapping[str, Any]:
        if not isinstance(payload, Mapping):
            raise ValidationError("crystal codec payload must be an object")
        schema = payload.get("schema")
        if schema is None and "lattice" in payload and "molecules" in payload:
            return payload
        if schema != self.schema or payload.get("version") != self.version or "crystal" not in payload:
            raise ValidationError(
                f"unsupported crystal codec {schema!r} version {payload.get('version')!r}"
            )
        crystal = payload["crystal"]
        if not isinstance(crystal, Mapping):
            raise ValidationError("crystal codec body must be an object")
        return crystal

    def load_body(self, payload: Mapping[str, Any]):
        lattice = np.asarray(payload["lattice"], dtype=float)
        pbc = tuple(bool(value) for value in payload["pbc"])
        molecules = []
        for molecule in payload["molecules"]:
            atoms = Atoms(
                symbols=list(molecule["symbols"]),
                positions=np.asarray(molecule["positions"], dtype=float),
                cell=lattice,
                pbc=list(pbc),
            )
            count = len(atoms)
            arrays = molecule.get("arrays")
            if arrays is None:
                arrays = {
                    KEY_OCCUPANCY: molecule["occupancy"],
                    KEY_DISORDER_GROUP: molecule["disorder_group"],
                    KEY_ASSEMBLY: molecule["assembly"],
                    KEY_LABEL: molecule["label"],
                    KEY_ATOM_ID: molecule["site_id"],
                }
                if "image_shift" in molecule:
                    arrays["image_shift"] = molecule["image_shift"]
            for name, values in arrays.items():
                atoms.set_array(str(name), _array_from_json(values))
            if KEY_ATOM_ID not in atoms.arrays or len(atoms.arrays[KEY_ATOM_ID]) != count:
                raise PersistenceError("persisted site ids do not match atom count")
            wrapped = CrystalMolecule(atoms, check_pbc=False)
            wrapped.info.update(dict(molecule.get("info") or {}))
            if "graph_edges" in molecule:
                _restore_graph_edges(wrapped, molecule.get("graph_edges") or [])
            molecules.append(wrapped)
        crystal = crystal_from_molecules(
            lattice,
            molecules,
            pbc=pbc,
            metadata=_restore_symmetry_records(canonical_metadata(payload.get("metadata"))),
            calc_results=payload.get("calculator_results"),
        )
        if payload.get("formula_moiety") is not None:
            crystal.formula_moiety = str(payload["formula_moiety"])
        _restore_json_field(crystal, "chemistry", payload.get("chemistry"))
        _restore_json_field(crystal, "disorder_provenance", payload.get("disorder_provenance"))
        if payload.get("extra_arrays"):
            _restore_json_field(crystal, "extra_arrays", payload.get("extra_arrays"))
        return crystal


def _restore_symmetry_records(value):
    """Rebuild known MCK symmetry evidence using a fixed set of value types."""
    from molcrys_kit.operations.forward import ForwardConstructionContext
    from molcrys_kit.structures.symmetry import CrystalSymmetry, FractionalAffineOperation

    types = {
        f"{kind.__module__}.{kind.__qualname__}": kind
        for kind in (FractionalAffineOperation, CrystalSymmetry, ForwardConstructionContext)
    }

    def restore(item):
        if isinstance(item, list):
            return [restore(member) for member in item]
        if not isinstance(item, dict):
            return item
        fields = {key: restore(member) for key, member in item.items()}
        kind = types.get(fields.get("__type__"))
        if kind is not None:
            fields.pop("__type__")
            return kind(**fields)
        return fields

    return restore(value)


def _restore_json_field(crystal, name: str, value) -> None:
    if value is None:
        return
    if name == "chemistry" and isinstance(value, dict):
        from molcrys_kit.chemistry.models import CrystalChemistry
        from pydantic import TypeAdapter

        if value.get("__type__") == f"{CrystalChemistry.__module__}.{CrystalChemistry.__qualname__}":
            crystal._set_chemistry(TypeAdapter(CrystalChemistry).validate_python(value))
            return
    try:
        setattr(crystal, name, value)
    except AttributeError:
        setattr(crystal, f"_persisted_{name}_json", value)


def _graph_edges_payload(molecule) -> list[dict[str, Any]]:
    """Neighbor-list edges that a position rebuild does not reproduce.

    A periodic network can keep an edge whose finite embedding is longer
    than the contact perceived from the saved coordinates. The edge list
    is that graph, not a second bond heuristic.
    """

    graph = getattr(molecule, "graph", None)
    if graph is None:
        return []
    edges = []
    for left, right, data in graph.edges(data=True):
        item: dict[str, Any] = {"left": int(left), "right": int(right)}
        annotation = {key: value for key, value in data.items() if key not in {"vector", "image_shift", "distance"}}
        if annotation:
            item["attributes"] = to_jsonable(annotation)
        if data and "vector" in data:
            item["vector"] = [float(value) for value in np.asarray(data["vector"], dtype=float).tolist()]
        if data and "image_shift" in data:
            item["image_shift"] = [int(value) for value in np.asarray(data["image_shift"], dtype=int).tolist()]
        if data and "distance" in data:
            item["distance"] = float(data["distance"])
        edges.append(item)
    edges.sort(key=lambda item: (item["left"], item["right"], tuple(item.get("image_shift") or ())))
    return edges


def _restore_graph_edges(molecule, edges) -> None:
    graph = molecule.graph
    graph.remove_edges_from(list(graph.edges()))
    for item in edges:
        attrs = dict(item.get("attributes") or {})
        if "vector" in item:
            attrs["vector"] = np.asarray(item["vector"], dtype=float)
        if "image_shift" in item:
            attrs["image_shift"] = np.asarray(item["image_shift"], dtype=int)
        if "distance" in item:
            attrs["distance"] = float(item["distance"])
        graph.add_edge(int(item["left"]), int(item["right"]), **attrs)


def _array_from_json(values):
    array = np.asarray(values)
    if array.dtype.kind in {"U", "O"}:
        return np.array(values)
    return array


__all__ = [
    "CRYSTAL_SCHEMA",
    "CRYSTAL_VERSION",
    "MAX_MEMBER_BYTES",
    "MEMBER_SCHEMA",
    "CrystalCodec",
    "content_digest",
    "decode_structure_record",
    "encode_structure_record",
]
