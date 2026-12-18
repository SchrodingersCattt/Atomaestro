"""Backend-neutral ORTEP displacement selection policies."""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
import warnings

import numpy as np

from .radius import atom_radius_floor, clamp_displacement_radius

# Display defaults in Å². A ceiling conveys no judgment about ADP quality.
# These are visual caps, not measured ADPs.
MAX_ORTEP_UISO_BY_ELEMENT = {"H": 0.025, "D": 0.025}
DEFAULT_MAX_ORTEP_UISO = 0.08
ADP_MODES = ("visual_clamped", "crystallographic", "fixed_hydrogen_radius")
# Historical flat-publication H/D circle. A display radius, not a measured ADP
# and not the 0.025 Å² visual eigenvalue ceiling.
FLAT_DISPLAY_HYDROGEN_RADIUS_A = 0.15
# Used when the caller does not choose a size policy. Most H/D sites in X-ray
# structures ride on their parent atom, so their displacement parameters are
# not measured; drawing an ellipsoid symbol on them would imply otherwise.
DEFAULT_ADP_MODE = "fixed_hydrogen_radius"
HYDROGEN_ELEMENTS = frozenset({"H", "D"})
# Emitted once per plan when the size policy is the unset default and a visible
# H/D site declares an anisotropic displacement tensor in the input.
MEASURED_HYDROGEN_ADP_NOTICE = (
    "The input declares anisotropic displacement parameters for H/D sites. "
    "By default ORTEP draws H/D as fixed-radius spheres. To draw the measured "
    "H/D ellipsoids select --ortep-adp-mode crystallographic "
    "(ortep_adp_mode='crystallographic')."
)
OUTLINE_MARGINAL_2D = "marginal_2d"
OUTLINE_ELLIPSOID_SILHOUETTE = "ellipsoid_silhouette"
OUTLINE_CONTOURS = (OUTLINE_MARGINAL_2D, OUTLINE_ELLIPSOID_SILHOUETTE)
_IGNORED_RADIUS_WARNINGS: set[tuple[str, float]] = set()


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
    The ceiling is a visual cap, not a measured ADP. Repeated builders share
    one decomposition of the same matrix.
    """
    matrix = np.asarray(displacement, dtype=np.float64)
    if matrix.shape != (3, 3) or not np.all(np.isfinite(matrix)):
        raise ValueError("displacement must be a finite 3x3 matrix")
    raw = np.ascontiguousarray(matrix).tobytes()
    cached = _capped_displacement_bytes(raw, _element_symbol(element))
    return np.frombuffer(cached, dtype=np.float64).reshape(3, 3).copy()


@lru_cache(maxsize=4096)
def _capped_displacement_bytes(raw: bytes, element: str) -> bytes:
    matrix = np.frombuffer(raw, dtype=np.float64).reshape(3, 3).copy()
    matrix = 0.5 * (matrix + matrix.T)
    eigenvalues = np.linalg.eigvalsh(matrix)
    if float(eigenvalues.min()) < -1e-10:
        raise ValueError("displacement matrix must be positive semidefinite")
    ceiling = visual_uiso_ceiling(element)
    maximum = float(eigenvalues.max())
    if maximum > ceiling and maximum > 0.0:
        matrix = matrix * (ceiling / maximum)
    return np.ascontiguousarray(matrix, dtype=np.float64).tobytes()


def coerce_hydrogen_radius(value) -> float | None:
    """Return a positive radius in angstroms, or None when the value is absent."""
    if value is None:
        return None
    try:
        radius = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(
            "Hydrogen display radius must be a positive number of angstroms "
            "(ortep_hydrogen_radius)."
        ) from exc
    if not np.isfinite(radius) or radius <= 0.0:
        raise ValueError(
            "Hydrogen display radius must be a positive number of angstroms "
            "(ortep_hydrogen_radius)."
        )
    return radius


def adp_mode_is_default(mode, hydrogen_radius) -> bool:
    """True when the caller chose neither a size mode nor a hydrogen radius."""
    return mode is None and coerce_hydrogen_radius(hydrogen_radius) is None


def resolve_adp_mode(mode: str | None, hydrogen_radius) -> str:
    """Return the size policy that is drawn.

    This is the one place that resolves an unset mode. With no mode, H/D are
    drawn at a fixed display radius (``DEFAULT_ADP_MODE``) and other atoms
    keep the visual eigenvalue ceiling. An explicit mode is kept as given, so
    saved states that name ``visual_clamped`` or ``crystallographic`` keep
    their meaning. A non-fixed mode does not reject a stored radius here; the
    policy drops that radius when the figure is built. ``fixed_hydrogen_radius``
    without a number uses ``FLAT_DISPLAY_HYDROGEN_RADIUS_A``.
    """
    coerce_hydrogen_radius(hydrogen_radius)
    if mode is None:
        return DEFAULT_ADP_MODE
    if mode not in ADP_MODES:
        raise ValueError(
            "ORTEP displacement size must be visual_clamped, crystallographic, "
            "or fixed_hydrogen_radius."
        )
    return mode


def normalize_adp_selection(mode, hydrogen_radius, *, warn: bool = False):
    """Return the mode that is drawn and the H/D radius that applies to it."""
    resolved = resolve_adp_mode(mode, hydrogen_radius)
    radius = coerce_hydrogen_radius(hydrogen_radius)
    if resolved != "fixed_hydrogen_radius":
        if radius is not None and warn:
            _warn_ignored_radius(resolved, radius)
        return resolved, None
    if radius is None:
        radius = FLAT_DISPLAY_HYDROGEN_RADIUS_A
    return resolved, radius


def effective_adp_cache_fields(mode, hydrogen_radius):
    """Cache identity of a size policy.

    An unset mode and ``fixed_hydrogen_radius`` at the default radius match.
    """
    return normalize_adp_selection(mode, hydrogen_radius, warn=False)


def _warn_ignored_radius(mode: str, radius: float) -> None:
    key = (mode, float(radius))
    if key in _IGNORED_RADIUS_WARNINGS:
        return
    _IGNORED_RADIUS_WARNINGS.add(key)
    warnings.warn(
        "The hydrogen display radius is ignored because the ORTEP size mode "
        f"is {mode}. That radius applies only to fixed_hydrogen_radius. "
        "Other modes use the displacement tensor.",
        UserWarning,
        stacklevel=4,
    )


def outline_projects_ellipsoid(style) -> bool:
    """True when the flat outline is the 3D ellipsoid silhouette.

    The default ``marginal_2d`` contour uses the two-dimensional probability
    factor. ``ellipsoid_silhouette`` uses the three-dimensional factor. Both
    are probability definitions, not visual caps.
    """
    value = None if style is None else style.get("ortep_outline_contour", OUTLINE_MARGINAL_2D)
    if value in (None, OUTLINE_MARGINAL_2D):
        return False
    if value == OUTLINE_ELLIPSOID_SILHOUETTE:
        return True
    raise ValueError(
        "ORTEP outline must be marginal_2d or ellipsoid_silhouette."
    )


@dataclass(frozen=True)
class OrtepPolicy:
    """Resolve the tensor used by the mesh, its projection, and its decorations."""

    mode: str
    probability: float
    hydrogen_radius: float | None
    radius_floor: float

    def __post_init__(self):
        mode, radius = normalize_adp_selection(
            self.mode, self.hydrogen_radius, warn=True
        )
        object.__setattr__(self, "mode", mode)
        object.__setattr__(self, "hydrogen_radius", radius)

    @classmethod
    def from_style(cls, style):
        radius = style.get("ortep_hydrogen_radius")
        return cls(
            style.get("ortep_adp_mode"),
            float(style.get("ortep_probability", 0.5)),
            radius,
            atom_radius_floor(style),
        )

    def plain_sphere(self, element: str) -> bool:
        """True when ``element`` is drawn as a fixed-radius sphere.

        Such a site has no measured tensor in the drawing, so it gets no
        principal axes, sections, octant shading, or hatching.
        """
        return (
            self.mode == "fixed_hydrogen_radius"
            and _element_symbol(element) in HYDROGEN_ELEMENTS
        )

    def displacement(self, matrix, element: str) -> np.ndarray | None:
        if self.plain_sphere(element):
            from .geometry import fixed_isotropic_displacement

            return fixed_isotropic_displacement(self.hydrogen_radius, probability=self.probability)
        if matrix is None:
            return None
        if self.mode == "crystallographic":
            return np.asarray(matrix, dtype=float)
        matrix = cap_visual_displacement(matrix, element)
        if self.mode == "visual_clamped":
            # The element-agnostic sphere floor: no ellipsoid thinner than a bond.
            matrix = clamp_displacement_radius(matrix, self.radius_floor, probability=self.probability)
        return matrix

    def metadata(self) -> dict:
        record = {"mode": self.mode, "probability": self.probability}
        if self.mode == "crystallographic":
            record["visual_cap"] = False
            return record
        # Ceilings below are visual caps. They are not measured ADPs.
        record["visual_cap"] = True
        record["largest_eigenvalue_ceiling_A2"] = {
            "default": DEFAULT_MAX_ORTEP_UISO,
            **(MAX_ORTEP_UISO_BY_ELEMENT if self.mode == "visual_clamped" else {}),
        }
        record["heavy_atom_ceiling_A2"] = DEFAULT_MAX_ORTEP_UISO
        record["ceiling_kind"] = "visual display cap, not a measured ADP"
        if self.mode == "fixed_hydrogen_radius":
            record["fixed_hydrogen_radius_A"] = self.hydrogen_radius
            record["fixed_hydrogen_radius_kind"] = (
                "display radius, not a measured ADP"
            )
            record["heavy_atoms"] = "visual eigenvalue ceiling"
        elif self.mode == "visual_clamped":
            record["minimum_radius_A"] = self.radius_floor
            record["minimum_radius_kind"] = "visual floor: bond radius unless min_atom_radius is set"
        return record
