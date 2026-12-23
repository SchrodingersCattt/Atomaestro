"""Independent projection oracle for the physical-scale conformance suite.

This module does not import any Atomaestro camera or projection code. It
states the rendering contract (docs/architecture/rendering-contract.md) as
plain numpy so a renderer bug cannot also move the expectation:

* Orthographic: a point ``p`` maps to ``(W/2 + s*(p-T).right, H/2 - s*(p-T).up)``
  where ``s`` is logical pixels per angstrom and ``T`` the camera target.
* Perspective: the eye sits at ``T + D*view``; a point at depth ``z`` maps
  with focal length ``f = s*D``, so ``s`` is the scale on the plane through
  the target. Silhouettes of spheres and cylinders are computed from their
  tangent geometry, not from a linearised radius.

Image coordinates are pixel units with the origin at the top-left corner
and y pointing down, the same convention the measurements use.
"""

from __future__ import annotations

from dataclasses import dataclass
import math

import numpy as np


# Number of points used to sample a projected silhouette. 1440 samples put
# the polygon within 2.4e-6 of the true extent (1 - cos(pi/1440)), far below
# any rasterization tolerance in this suite.
SILHOUETTE_SAMPLES = 1440
# Relative offset of the eye from a cylinder's cross-section plane that is
# still treated as "in the plane" (see cylinder_width_at).
EYE_PLANE_TOLERANCE = 1.0e-5


def _unit(vector) -> np.ndarray:
    array = np.asarray(vector, dtype=float)
    norm = float(np.linalg.norm(array))
    if norm <= 0.0:
        raise ValueError("zero vector")
    return array / norm


@dataclass(frozen=True)
class OracleCamera:
    """A camera described only by the quantities the contract names."""

    target: tuple[float, float, float]
    view: tuple[float, float, float]
    up: tuple[float, float, float]
    px_per_angstrom: float
    width: int
    height: int
    projection: str = "orthographic"
    distance: float = 12.0

    def basis(self) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        back = _unit(self.view)
        right = _unit(np.cross(self.up, back))
        screen_up = np.cross(back, right)
        return right, screen_up, back

    @property
    def eye(self) -> np.ndarray:
        return np.asarray(self.target, dtype=float) + self.distance * _unit(self.view)

    @property
    def focal_px(self) -> float:
        return self.px_per_angstrom * self.distance

    @property
    def fov_y_deg(self) -> float:
        return math.degrees(2.0 * math.atan(0.5 * self.height / self.focal_px))

    @property
    def ortho_half_height(self) -> float:
        return 0.5 * self.height / self.px_per_angstrom

    def project(self, points) -> np.ndarray:
        pts = np.atleast_2d(np.asarray(points, dtype=float))
        right, screen_up, back = self.basis()
        centre = np.array([0.5 * self.width, 0.5 * self.height])
        if self.projection == "orthographic":
            rel = pts - np.asarray(self.target, dtype=float)
            return centre + self.px_per_angstrom * np.stack(
                (rel @ right, -(rel @ screen_up)), axis=1
            )
        if self.projection != "perspective":
            raise ValueError(f"unknown projection {self.projection!r}")
        rel = pts - self.eye
        depth = -(rel @ back)
        if np.any(depth <= 0.0):
            raise ValueError("point behind the eye")
        scale = self.focal_px / depth
        return centre + np.stack((scale * (rel @ right), -scale * (rel @ screen_up)), axis=1)


def sphere_silhouette(camera: OracleCamera, centre, radius: float) -> np.ndarray:
    """Projected outline of a sphere, sampled at ``SILHOUETTE_SAMPLES`` points."""
    c = np.asarray(centre, dtype=float)
    angles = np.linspace(0.0, 2.0 * math.pi, SILHOUETTE_SAMPLES, endpoint=False)
    if camera.projection == "orthographic":
        right, screen_up, _ = camera.basis()
        ring = c + radius * (np.cos(angles)[:, None] * right + np.sin(angles)[:, None] * screen_up)
        return camera.project(ring)
    to_eye = camera.eye - c
    distance = float(np.linalg.norm(to_eye))
    if distance <= radius:
        raise ValueError("eye inside sphere")
    axis = to_eye / distance
    # Tangent circle seen from the eye: offset r^2/D toward the eye, radius r*sqrt(D^2-r^2)/D.
    ring_centre = c + axis * (radius * radius / distance)
    ring_radius = radius * math.sqrt(distance * distance - radius * radius) / distance
    helper = np.array([1.0, 0.0, 0.0]) if abs(axis[0]) < 0.9 else np.array([0.0, 1.0, 0.0])
    u = _unit(np.cross(axis, helper))
    v = np.cross(axis, u)
    ring = ring_centre + ring_radius * (np.cos(angles)[:, None] * u + np.sin(angles)[:, None] * v)
    return camera.project(ring)


def cylinder_width_at(camera: OracleCamera, point, axis, radius: float) -> float:
    """Projected silhouette width of a cylinder at ``point`` on its axis.

    Orthographic: always ``2*radius*s``. Perspective: the eye must lie in the
    cross-section plane through ``point``; the width is the distance between
    the projections of the two tangent points from the eye.
    """
    if camera.projection == "orthographic":
        return 2.0 * radius * camera.px_per_angstrom
    p = np.asarray(point, dtype=float)
    a = _unit(axis)
    to_eye = camera.eye - p
    # float32 vertex storage puts a measured axis about 1e-7 A off; a
    # larger offset means the fixture no longer has the eye in that plane.
    if abs(float(to_eye @ a)) > EYE_PLANE_TOLERANCE * max(1.0, float(np.linalg.norm(to_eye))):
        raise ValueError("eye is not in the cross-section plane; width is not a single number")
    distance = float(np.linalg.norm(to_eye))
    e = to_eye / distance
    n = np.cross(a, e)
    cos_t = radius / distance
    sin_t = math.sqrt(1.0 - cos_t * cos_t)
    tangent = [p + radius * (cos_t * e + sign * sin_t * n) for sign in (1.0, -1.0)]
    projected = camera.project(tangent)
    return float(np.linalg.norm(projected[0] - projected[1]))


@dataclass(frozen=True)
class Expected:
    """Expected logical-pixel measurements for one fixture under one camera."""

    separation_px: float
    atom_diameter_px: tuple[float, float]
    bond_width_px: float
    cell_edge_px: float | None


def silhouette_box(outline: np.ndarray) -> tuple[float, float, float, float]:
    """``(x_centre, y_centre, width, height)`` of a projected outline."""
    lo = outline.min(axis=0)
    hi = outline.max(axis=0)
    centre = 0.5 * (lo + hi)
    size = hi - lo
    return float(centre[0]), float(centre[1]), float(size[0]), float(size[1])


def expected_for(camera: OracleCamera, fixture) -> Expected:
    """Expected separation, atom diameters, bond width and cell edge."""
    boxes = [
        silhouette_box(sphere_silhouette(camera, site, fixture.atom_radius))
        for site in fixture.sites
    ]
    separation = math.hypot(boxes[1][0] - boxes[0][0], boxes[1][1] - boxes[0][1])
    first, second = (np.asarray(site, dtype=float) for site in fixture.sites)
    bond = cylinder_width_at(camera, 0.5 * (first + second), second - first, fixture.bond_radius)
    cell_edge = None
    if camera.projection == "orthographic":
        start, end = camera.project(fixture.cell_vertical_edge())
        cell_edge = float(np.linalg.norm(end - start))
    return Expected(
        separation_px=separation,
        atom_diameter_px=(boxes[0][3], boxes[1][3]),
        bond_width_px=bond,
        cell_edge_px=cell_edge,
    )
