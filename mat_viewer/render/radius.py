"""Shared visual-radius policy for atom and bond renderers.

One element table and one rule. The reference radius of an element is
MolCrysKit's van der Waals radius (``mat_viewer.config.atom_radius``; a
user-config ``colors.atom_radius`` entry or a per-atom ``radius`` override
replaces it for the elements or atoms it names). Each sphere representation
draws a fixed multiple of that reference radius, multiplied by
``atom_scale``. The only floor is element-agnostic: no atom is drawn thinner
than the bond cylinder (``bond_radius``), unless ``min_atom_radius`` sets an
explicit floor in Å instead. ``stick`` draws every atom at the bond radius.
The drawn radius is therefore monotone in the reference radius within a
representation, for every element, hydrogen included.
"""

from __future__ import annotations

from collections.abc import Mapping
from functools import lru_cache
from types import MappingProxyType
from typing import Any

import numpy as np

# Multiples of the reference (van der Waals) radius, one per representation.
# Ball-and-stick: 20 % of the van der Waals radius, the long-standing
# molecular-graphics convention (Jmol's default ``spacefill 20%``). Hydrogen
# (1.20 Å) is then 0.24 Å, still 1.6 times the default 0.15 Å bond.
BALL_STICK_REFERENCE_SCALE = 0.20
# Ball (spheres without sticks): the largest round fraction at which bonded
# spheres of common covalent bonds do not intersect (O-H 0.97 Å:
# 0.35 x (1.52 + 1.20) = 0.95 Å; C-H 1.09 Å: 1.02 Å; C-C 1.54 Å: 1.19 Å).
BALL_REFERENCE_SCALE = 0.35
# Space filling and ``vdw``: the full van der Waals sphere.
SPACE_FILLING_REFERENCE_SCALE = 1.0
REFERENCE_RADIUS_SCALES = MappingProxyType(
    {
        "ball_stick": BALL_STICK_REFERENCE_SCALE,
        "flat_illustration": BALL_STICK_REFERENCE_SCALE,
        # The ORTEP missing-ADP placeholder is the ball-and-stick sphere.
        "ortep": BALL_STICK_REFERENCE_SCALE,
        "ball": BALL_REFERENCE_SCALE,
        "space_filling": SPACE_FILLING_REFERENCE_SCALE,
        "vdw": SPACE_FILLING_REFERENCE_SCALE,
    }
)
# Representations whose atoms are drawn at the bond radius.
BOND_RADIUS_REPRESENTATIONS = frozenset({"stick", "wireframe"})
DEFAULT_BOND_RADIUS_A = 0.15


def _mode(representation: str | None) -> str:
    return str(representation or "ball_stick").lower().replace("-", "_")


def reference_radius(element: str) -> float:
    """The element's reference radius in Å (user override or MolCrysKit vdW)."""
    from ..config import atom_radius

    return float(atom_radius(element))


def atom_radius_floor(
    style: Mapping[str, Any] | None = None,
    *,
    bond_radius: float | None = None,
    min_atom_radius: float | None = None,
) -> float:
    """Return the element-agnostic radius floor in Å.

    ``min_atom_radius`` is an explicit floor that replaces the default.
    Otherwise the floor is the bond radius, so no atom is thinner than the
    cylinders attached to it.
    """
    values = style or {}
    if min_atom_radius is None:
        min_atom_radius = values.get("min_atom_radius")
    if min_atom_radius is not None:
        value = float(min_atom_radius)
        if value < 0.0 or not np.isfinite(value):
            raise ValueError("min_atom_radius must be non-negative")
        return value
    if bond_radius is None:
        bond_radius = values.get("bond_radius", DEFAULT_BOND_RADIUS_A)
    value = float(DEFAULT_BOND_RADIUS_A if bond_radius is None else bond_radius)
    if value <= 0.0 or not np.isfinite(value):
        raise ValueError("bond_radius must be positive")
    return value


def rendered_atom_radius(
    *,
    element: str,
    representation: str,
    stored_radius: float | None = None,
    atom_scale: float = 1.0,
    bond_radius: float | None = None,
    min_atom_radius: float | None = None,
) -> float:
    """Return the drawn sphere radius of one atom.

    ``stored_radius`` is the atom's reference radius (the scene stamps
    ``atom["atom_radius"]`` from :func:`reference_radius`); when omitted the
    element table is read. ``stick`` and ``wireframe`` return the bond
    radius. Every other representation returns
    ``max(floor, scale x reference x atom_scale)`` with the scale from
    ``REFERENCE_RADIUS_SCALES`` and the floor from :func:`atom_radius_floor`.
    """
    mode = _mode(representation)
    bond = float(DEFAULT_BOND_RADIUS_A if bond_radius is None else bond_radius)
    if mode in BOND_RADIUS_REPRESENTATIONS:
        return bond
    if mode not in REFERENCE_RADIUS_SCALES:
        raise ValueError(f"unsupported representation for an atom radius: {representation!r}")
    reference = reference_radius(element) if stored_radius is None else float(stored_radius)
    scale = float(atom_scale)
    if reference < 0.0 or scale <= 0.0 or not np.isfinite(reference * scale):
        raise ValueError("atom_radius and atom_scale must be positive")
    floor = atom_radius_floor(bond_radius=bond, min_atom_radius=min_atom_radius)
    return max(floor, REFERENCE_RADIUS_SCALES[mode] * reference * scale)


def atom_visual_radius(
    atom_radius: float,
    *,
    element: str,
    representation: str,
    atom_scale: float = 1.0,
    style: Mapping[str, Any] | None = None,
    bond_radius: float | None = None,
    min_atom_radius: float | None = None,
) -> float:
    """:func:`rendered_atom_radius` for a stored reference radius and a style."""
    values = style or {}
    if bond_radius is None:
        bond_radius = values.get("bond_radius")
    if min_atom_radius is None:
        min_atom_radius = values.get("min_atom_radius")
    return rendered_atom_radius(
        element=element,
        representation=representation,
        stored_radius=atom_radius,
        atom_scale=atom_scale,
        bond_radius=None if bond_radius is None else float(bond_radius),
        min_atom_radius=None if min_atom_radius is None else float(min_atom_radius),
    )


def clamp_displacement_radius(
    displacement: Any,
    minimum_radius: float,
    *,
    probability: float = 0.5,
) -> np.ndarray:
    """Scale an ADP matrix only when its displayed ellipsoid is too small.

    The floor is a visual size, not a measured ADP. Repeated builders share
    one decomposition of the same matrix.
    """
    matrix = np.asarray(displacement, dtype=np.float64)
    if matrix.shape != (3, 3) or not np.all(np.isfinite(matrix)):
        raise ValueError("displacement must be a finite 3x3 matrix")
    minimum = float(minimum_radius)
    if minimum <= 0.0:
        return 0.5 * (matrix + matrix.T)
    raw = np.ascontiguousarray(matrix).tobytes()
    cached = _clamped_displacement_bytes(raw, minimum, float(probability))
    return np.frombuffer(cached, dtype=np.float64).reshape(3, 3).copy()


@lru_cache(maxsize=4096)
def _clamped_displacement_bytes(raw: bytes, minimum: float, probability: float) -> bytes:
    matrix = np.frombuffer(raw, dtype=np.float64).reshape(3, 3).copy()
    matrix = 0.5 * (matrix + matrix.T)
    eigenvalues = np.linalg.eigvalsh(matrix)
    if float(eigenvalues.min()) < -1e-10:
        raise ValueError("displacement matrix must be positive semidefinite")
    from .geometry import chi_square_radius

    displayed_max = chi_square_radius(probability) * float(
        np.sqrt(max(0.0, float(eigenvalues.max())))
    )
    if displayed_max < minimum and displayed_max > 0.0:
        factor = minimum / displayed_max
        matrix *= factor * factor
    elif displayed_max <= 0.0:
        matrix = np.eye(3) * (minimum / chi_square_radius(probability)) ** 2
    return np.ascontiguousarray(matrix, dtype=np.float64).tobytes()


def atom_element(atom: Mapping[str, Any]) -> str:
    return str(atom.get("elem") or atom.get("symbol") or atom.get("element") or "C")


def stored_reference_radius(atom: Mapping[str, Any]) -> float:
    """The atom's stored reference radius, or its element's table value."""
    stored = atom.get("atom_radius", atom.get("radius"))
    if stored is None:
        return reference_radius(atom_element(atom))
    return float(stored)


def display_sphere_radius(
    atom: Mapping[str, Any],
    style: Mapping[str, Any] | None = None,
    *,
    minimum_stored_radius: float | None = None,
) -> float:
    """Radius of the sphere drawn for ``atom`` under ``style``.

    The representation is the atom's own ``_render_style`` when an atom group
    set one, else ``style["style"]``. The same function sizes RenderPlan
    spheres, so both paths read the stored radius one way.
    """
    values = style or {}
    representation = atom.get("_render_style") or values.get("style", "ball_stick")
    value = stored_reference_radius(atom)
    if minimum_stored_radius is not None:
        value = max(value, float(minimum_stored_radius))
    return atom_visual_radius(
        value,
        element=atom_element(atom),
        representation=_drawable(representation),
        atom_scale=float(values.get("atom_scale", 1.0)),
        style=values,
    )


def _drawable(representation) -> str:
    mode = _mode(representation)
    if mode in REFERENCE_RADIUS_SCALES or mode in BOND_RADIUS_REPRESENTATIONS:
        return mode
    return "ball_stick"


def display_atom_radii(
    atoms,
    style: Mapping[str, Any] | None = None,
    *,
    minimum_stored_radius: float | None = 0.05,
) -> np.ndarray:
    """Radii used by traces' callers and by viewport fitting."""
    return np.asarray(
        [
            display_sphere_radius(
                atom,
                style,
                minimum_stored_radius=minimum_stored_radius,
            )
            for atom in atoms
        ],
        dtype=float,
    )


def union_representation_bounds(
    mins,
    maxs,
    atoms,
    *,
    representation: str = "ball_stick",
    atom_scale: float = 1.0,
    bond_radius: float = DEFAULT_BOND_RADIUS_A,
    min_atom_radius: float | None = None,
):
    """Grow an axis-aligned box so each drawn sphere lies inside it."""
    low = np.asarray(mins, dtype=float).copy()
    high = np.asarray(maxs, dtype=float).copy()
    if low.shape != (3,) or high.shape != (3,):
        return low, high
    for atom in atoms or ():
        if not isinstance(atom, dict) or atom.get("_render_visible", True) is False:
            continue
        cart_value = atom.get("cart", atom.get("cartesian_position_A"))
        if cart_value is None:
            continue
        try:
            cart = np.asarray(cart_value, dtype=float)
            stored = stored_reference_radius(atom)
        except (TypeError, ValueError):
            continue
        if cart.shape != (3,) or not np.all(np.isfinite(cart)):
            continue
        chosen = _drawable(atom.get("_render_style") or representation)
        radius = rendered_atom_radius(
            element=atom_element(atom),
            stored_radius=stored,
            representation=chosen,
            atom_scale=float(atom_scale),
            bond_radius=float(bond_radius),
            min_atom_radius=min_atom_radius,
        )
        low = np.minimum(low, cart - radius)
        high = np.maximum(high, cart + radius)
    return low, high


def cover_axis_ranges(
    ranges,
    atoms,
    *,
    representation: str = "ball_stick",
    atom_scale: float = 1.0,
    bond_radius: float = 0.15,
    min_atom_radius: float | None = None,
) -> list[list[float]]:
    """Return axis ranges that contain the representation's spheres."""
    mins = [float(axis[0]) for axis in ranges]
    maxs = [float(axis[1]) for axis in ranges]
    low, high = union_representation_bounds(
        mins,
        maxs,
        atoms,
        representation=representation,
        atom_scale=atom_scale,
        bond_radius=bond_radius,
        min_atom_radius=min_atom_radius,
    )
    return [[float(low[index]), float(high[index])] for index in range(3)]


__all__ = [
    "BALL_REFERENCE_SCALE",
    "BALL_STICK_REFERENCE_SCALE",
    "BOND_RADIUS_REPRESENTATIONS",
    "DEFAULT_BOND_RADIUS_A",
    "REFERENCE_RADIUS_SCALES",
    "SPACE_FILLING_REFERENCE_SCALE",
    "atom_element",
    "atom_radius_floor",
    "atom_visual_radius",
    "clamp_displacement_radius",
    "cover_axis_ranges",
    "display_atom_radii",
    "display_sphere_radius",
    "reference_radius",
    "rendered_atom_radius",
    "stored_reference_radius",
    "union_representation_bounds",
]
