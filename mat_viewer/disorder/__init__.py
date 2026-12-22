"""The one disorder model: who may bond, and how faded it is drawn.

The loader calls :func:`resolve` once. Every other module asks
:func:`may_bond`, :func:`atom_opacity` and :func:`bond_opacity`, or reads the
resolved record through the accessors here. PART tags (``dg``/``da``) and the
private loader flags are not read anywhere else outside the loaders and the
perf oracle (``tests/test_disorder_boundary.py``). ``occ`` is also read as data
(tables, status text, formula counting), never to decide bonds or opacity.
"""

from .model import (
    DisorderRecord,
    atom_opacity,
    bond_opacity,
    bond_state,
    explicit_opacity,
    inference_state,
    is_classified,
    is_disordered,
    is_minor,
    is_resolved,
    may_bond,
    occupancy,
    part_token,
    record,
    site_tags,
    tag_values,
)
from .resolve import resolve

__all__ = [
    "DisorderRecord",
    "atom_opacity",
    "bond_opacity",
    "bond_state",
    "explicit_opacity",
    "inference_state",
    "is_classified",
    "is_disordered",
    "is_minor",
    "is_resolved",
    "may_bond",
    "occupancy",
    "part_token",
    "record",
    "resolve",
    "site_tags",
    "tag_values",
]
