"""Backend-neutral ORTEP displacement selection policies."""

from __future__ import annotations

from collections.abc import Callable

import numpy as np

# Visualization-only Uiso ceilings. Some CIFs approximate disordered or
# split-site atoms by inflating Uiso to 0.20-0.25 instead of writing
# PART/disorder records. Rendering those values as probability ellipsoids
# produces spheres and discs that swallow neighbouring atoms. The ceiling
# affects only the tensor passed to the renderer. Stored ADP data is left
# unchanged, and eigenvalues already within the ceiling keep the caller's
# probability scale.
MAX_ORTEP_UISO_BY_ELEMENT = {
    # A refined X-ray hydrogen is typically near 0.02-0.03 Å². Larger
    # isotropic values are usually riding-model or disorder placeholders,
    # and drawing them at face value makes H larger than the C/N ellipsoids
    # in the same figure. 0.025 Å² keeps those sites the size of an ordered
    # hydrogen. The disorder cue belongs on opacity or outline rings.
    "H": 0.025,
    "D": 0.025,
}
DEFAULT_MAX_ORTEP_UISO = 0.08


def _element_symbol(element: str) -> str:
    return str(element).strip().capitalize()


def visual_uiso_ceiling(element: str) -> float:
    """Return the display-only largest-eigenvalue ceiling for ``element``."""
    return MAX_ORTEP_UISO_BY_ELEMENT.get(
        _element_symbol(element), DEFAULT_MAX_ORTEP_UISO
    )


def cap_visual_displacement(displacement, element: str) -> np.ndarray:
    """Scale ``displacement`` down when its largest eigenvalue exceeds the ceiling.

    The scale multiplies the whole tensor, so principal directions and axis
    ratios stay put. A matrix already inside the ceiling is only symmetrized.
    """
    matrix = np.asarray(displacement, dtype=float)
    if matrix.shape != (3, 3) or not np.all(np.isfinite(matrix)):
        raise ValueError("displacement must be a finite 3x3 matrix")
    matrix = 0.5 * (matrix + matrix.T)
    eigenvalues = np.linalg.eigvalsh(matrix)
    if float(eigenvalues.min()) < -1e-10:
        raise ValueError("displacement matrix must be positive semidefinite")
    ceiling = visual_uiso_ceiling(element)
    maximum = float(eigenvalues.max())
    if maximum > ceiling and maximum > 0.0:
        matrix = matrix * (ceiling / maximum)
    return matrix


def displacement_for_atom(
    atom,
    *,
    element: str,
    hydrogen_radius: float | None,
    probability: float,
    crystallographic_displacement: Callable[[object], np.ndarray | None],
) -> np.ndarray | None:
    """Select the ADP drawn for one atom.

    An explicit hydrogen radius replaces the crystallographic ADP for H/D
    and is not passed through the visual ceiling. Every other site uses the
    measured tensor, shrunk only when an eigenvalue exceeds that ceiling.
    """
    symbol = _element_symbol(element)
    if symbol in {"H", "D"} and hydrogen_radius is not None:
        # Imported lazily. ``geometry`` reaches this module through the
        # ORTEP math facade, so a module-level import is circular.
        from .geometry import fixed_isotropic_displacement

        return fixed_isotropic_displacement(
            hydrogen_radius,
            probability=probability,
        )
    displacement = crystallographic_displacement(atom)
    if displacement is None:
        return None
    return cap_visual_displacement(displacement, symbol)