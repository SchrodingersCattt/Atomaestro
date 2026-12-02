"""Backend-neutral ORTEP displacement selection policies."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .radius import clamp_displacement_radius, hydrogen_radius_floor

# Display defaults in Å². A ceiling conveys no judgment about ADP quality.
MAX_ORTEP_UISO_BY_ELEMENT = {"H": 0.025, "D": 0.025}
DEFAULT_MAX_ORTEP_UISO = 0.08
ADP_MODES = ("visual_clamped", "crystallographic", "fixed_hydrogen_radius")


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


def resolve_adp_mode(mode: str | None, hydrogen_radius: float | None) -> str:
    """A radius alone retains the historical fixed-H convention."""
    if hydrogen_radius is not None and (
        not np.isfinite(hydrogen_radius) or hydrogen_radius <= 0
    ):
        raise ValueError("ortep_hydrogen_radius must be finite and positive")
    if mode is None:
        return "fixed_hydrogen_radius" if hydrogen_radius is not None else "visual_clamped"
    if mode not in ADP_MODES:
        raise ValueError(f"unknown ortep_adp_mode: {mode!r}")
    if (mode == "fixed_hydrogen_radius") != (hydrogen_radius is not None):
        raise ValueError("ortep_hydrogen_radius is required only in fixed_hydrogen_radius mode")
    return mode


@dataclass(frozen=True)
class OrtepPolicy:
    """Resolve the tensor used by the mesh, its projection, and its decorations."""

    mode: str
    probability: float
    hydrogen_radius: float | None
    hydrogen_floor: float

    @classmethod
    def from_style(cls, style):
        radius = style.get("ortep_hydrogen_radius")
        return cls(
            resolve_adp_mode(style.get("ortep_adp_mode"), radius),
            float(style.get("ortep_probability", 0.5)),
            radius,
            hydrogen_radius_floor(style),
        )

    def displacement(self, matrix, element: str) -> np.ndarray | None:
        hydrogen = _element_symbol(element) in {"H", "D"}
        if self.mode == "fixed_hydrogen_radius" and hydrogen:
            from .geometry import fixed_isotropic_displacement

            return fixed_isotropic_displacement(self.hydrogen_radius, probability=self.probability)
        if matrix is None:
            return None
        if self.mode == "crystallographic":
            return np.asarray(matrix, dtype=float)
        matrix = cap_visual_displacement(matrix, element)
        if hydrogen:
            matrix = clamp_displacement_radius(matrix, self.hydrogen_floor, probability=self.probability)
        return matrix

    def metadata(self) -> dict:
        record = {"mode": self.mode, "probability": self.probability}
        if self.mode != "crystallographic":
            record["largest_eigenvalue_ceiling_A2"] = {
                "default": DEFAULT_MAX_ORTEP_UISO,
                **(MAX_ORTEP_UISO_BY_ELEMENT if self.mode == "visual_clamped" else {}),
            }
        if self.mode == "fixed_hydrogen_radius":
            record["fixed_hydrogen_radius_A"] = self.hydrogen_radius
        elif self.mode == "visual_clamped":
            record["minimum_hydrogen_radius_A"] = self.hydrogen_floor
        return record
