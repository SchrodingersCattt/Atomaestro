"""Content-keyed cache for occlusion view searches.

A key changes whenever an input that reaches the search changes. It holds:

* Every field of every source atom, in atom order. When no analysis is
  supplied, :func:`mat_viewer.viewpoint.core.search_view_direction` runs
  MolCrysKit on these dicts, and the MolCrysKit adapter reads far more than
  positions and labels (occupancy, disorder group and assembly, loader
  minor/major flags, symmetry provenance, displacement parameters and
  more). The formula-unit filter reads the disorder fields again. Hashing
  every field keeps the key complete without copying the adapter's field
  list here; a field that does not change the search can only cost a miss.
* The lattice matrix and cell, the resolved weights, the selector name and
  the size policy.
* For a supplied MolCrysKit analysis, a fingerprint of the parts the search
  reads from it: SiteRecord ``global_index`` and ``molecule_index`` (the
  molecule grouping), the formula-unit members with the molecule index and
  position tables used to place them, and the bonded endpoint pairs used for
  pair exclusions. Two valid analyses of the same coordinates with
  different bonds or molecule assignment get different keys.

An analysis computed inside the search is a function of the atoms and the
lattice, so those keys carry a marker instead of a fingerprint and never
collide with the key of a supplied analysis.
"""

from __future__ import annotations

import hashlib
import threading
from collections import OrderedDict
from collections.abc import Mapping
from typing import Any

import numpy as np

from . import scale as _scale

_CACHE: "OrderedDict[tuple, Any]" = OrderedDict()
_CACHE_MAX = 64
_CACHE_LOCK = threading.Lock()
_COMPUTED_ANALYSIS = "computed-in-search"
_PLAIN = (str, int, float, bool, type(None))


def cache_get(key):
    """Return the cached search for ``key`` and mark it recently used."""
    with _CACHE_LOCK:
        hit = _CACHE.get(key)
        if hit is not None:
            _CACHE.move_to_end(key)
        return hit


def cache_put(key, value) -> None:
    """Store a search, evicting the least recently used beyond the bound."""
    with _CACHE_LOCK:
        _CACHE[key] = value
        _CACHE.move_to_end(key)
        while len(_CACHE) > _CACHE_MAX:
            _CACHE.popitem(last=False)


def clear_view_cache() -> None:
    """Drop every cached search result."""
    with _CACHE_LOCK:
        _CACHE.clear()


def _canonical(value: Any) -> Any:
    """A deterministic, ``repr``-stable form of ``value``.

    Floats are kept exactly. Numeric arrays contribute dtype, shape and raw
    bytes. An object whose ``repr`` is not stable only makes keys miss.
    """
    if isinstance(value, _PLAIN):
        return value
    if isinstance(value, np.generic):
        return value.item()
    if isinstance(value, np.ndarray):
        if value.dtype.hasobject:
            return ("ndarray", value.shape, _canonical(value.tolist()))
        return ("ndarray", value.dtype.str, value.shape, value.tobytes())
    if isinstance(value, Mapping):
        items = [(_canonical(key), _canonical(item)) for key, item in value.items()]
        return ("mapping", tuple(sorted(items, key=repr)))
    if isinstance(value, (list, tuple)):
        return tuple(_canonical(item) for item in value)
    if isinstance(value, (set, frozenset)):
        return ("set", tuple(sorted((_canonical(item) for item in value), key=repr)))
    return (type(value).__qualname__, repr(value))


def _feed(digest, label: str, value: Any) -> None:
    digest.update(label.encode("utf-8"))
    digest.update(b"\x00")
    digest.update(repr(_canonical(value)).encode("utf-8"))
    digest.update(b"\x00")


def atoms_fingerprint(atoms) -> str:
    """Digest of every field of every atom dict, in atom order."""
    digest = hashlib.sha256()
    for atom in atoms:
        _feed(digest, "atom", dict(atom))
    return digest.hexdigest()


def analysis_fingerprint(analysis) -> str:
    """Digest of the MolCrysKit analysis fields the occlusion search reads.

    The caller has already checked the structure contract, so the site,
    bond and formula-unit records exist. Species ids, ring and chemistry
    records are not read by the search and are left out.
    """
    if analysis is None:
        return _COMPUTED_ANALYSIS
    digest = hashlib.sha256()
    _feed(
        digest,
        "sites",
        sorted(
            (int(record.global_index), int(record.molecule_index))
            for record in analysis.site_records
        ),
    )
    _feed(
        digest,
        "bonded_pairs",
        sorted(
            {
                tuple(sorted((int(record["left"]), int(record["right"]))))
                for record in analysis.bond_records
            }
        ),
    )
    _feed(
        digest,
        "formula_unit_members",
        [
            (int(member.molecule_index), tuple(int(v) for v in member.image_shift))
            for member in analysis.formula_unit_selection.members
        ],
    )
    _feed(digest, "mol_indices", getattr(analysis, "mol_indices", None))
    _feed(digest, "mol_cart_positions", getattr(analysis, "mol_cart_positions", None))
    return digest.hexdigest()


def _cell_key(cell):
    if cell is None:
        return None
    try:
        return tuple(
            float(getattr(cell, name))
            for name in ("a", "b", "c", "alpha", "beta", "gamma")
        )
    except AttributeError:
        return _canonical(np.asarray(cell, dtype=float))


def search_key(atoms, M, cell, weights, selector_name, *, analysis=None) -> tuple:
    """Cache key for one search; see the module docstring for its parts.

    ``weights`` are the resolved weights, not the overrides, so updating a
    registered profile changes the key.
    """
    weights_key = tuple(
        sorted((str(key), float(value)) for key, value in (weights or {}).items())
    )
    return (
        _scale.policy_key(),
        len(atoms),
        atoms_fingerprint(atoms),
        _canonical(np.asarray(M, dtype=float)),
        _cell_key(cell),
        weights_key,
        str(selector_name),
        analysis_fingerprint(analysis),
    )


__all__ = [
    "analysis_fingerprint",
    "atoms_fingerprint",
    "cache_get",
    "cache_put",
    "clear_view_cache",
    "search_key",
]
