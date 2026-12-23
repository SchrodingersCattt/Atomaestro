"""Occlusion geometry shared by every atom-label consumer.

An atom label annotates its atom.  The label is shown if and only if its atom
is visible in the final image, and "visible" is decided here, once, from the
render plan and the camera:

* Every atom is sampled at ``N_DISC_SAMPLES`` equal-area points of its
  projected disc.  For each sample the nearest surface of the atom itself
  along the view ray is compared with the nearest surface of every *other*
  opaque atom or bond cylinder.  The sample is visible when nothing else is
  nearer and it lies inside the canvas.
* The atom is visible when at least ``VISIBLE_DISC_FRACTION`` of the samples
  that land on its surface are visible.

An atom's own sphere and its own bonds never hide it.  Translucent atoms are
visible; translucent geometry (periodic-fade stubs, translucent atoms and
meshes) never hides another atom.  Opaque meshes that are neither atom
spheres/ellipsoids nor bond cylinders are not modelled; they are counted in
``SceneGeometry.unmodelled`` and reported by the layout.

The module reads no chemistry: only positions, radii, colours and opacity.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from ..atom_marks import MARK_KIND
from ..camera import CameraTransform
from ..contracts import CameraSpec, LinePrimitive, TriangleMeshPrimitive, ViewportPlan
from ..periodic_fade import PERIODIC_FADE_RAMP

N_DISC_SAMPLES = 32
VISIBLE_DISC_FRACTION = 0.25
DEPTH_TOLERANCE = 1.0e-6
CELL_LINE_KINDS = frozenset({"unit_cell", "cell_overlay"})
_OPAQUE = 1.0 - 1.0e-12


def disc_samples(count: int = N_DISC_SAMPLES) -> np.ndarray:
    """Return ``count`` equal-area sample offsets in the unit disc."""

    k = np.arange(count, dtype=float) + 0.5
    radius = np.sqrt(k / count)
    angle = k * np.pi * (3.0 - np.sqrt(5.0))
    return np.column_stack((radius * np.cos(angle), radius * np.sin(angle)))


@dataclass(frozen=True)
class SceneGeometry:
    """Occluding geometry of one viewport, in world coordinates (Angstrom)."""

    atom_index: np.ndarray
    centre: np.ndarray
    axes: np.ndarray
    lengths: np.ndarray
    rgb: np.ndarray
    opaque: np.ndarray
    bond_start: np.ndarray
    bond_end: np.ndarray
    bond_radius: np.ndarray
    bond_atoms: np.ndarray
    drawn_bond_start: np.ndarray
    drawn_bond_end: np.ndarray
    drawn_bond_radius: np.ndarray
    edges: np.ndarray
    edge_width_px: np.ndarray
    unmodelled: int

    @property
    def n_atoms(self) -> int:
        return len(self.atom_index)


def collect_scene(viewport: ViewportPlan) -> SceneGeometry:
    """Extract atom, bond and cell-edge geometry from a viewport."""

    index, centre, axes, lengths, rgb, opaque = [], [], [], [], [], []
    b_start, b_end, b_radius, b_atoms = [], [], [], []
    d_start, d_end, d_radius = [], [], []
    edges, widths = [], []
    unmodelled = 0
    for primitive in viewport.primitives:
        meta = primitive.metadata
        kind = meta.get("kind")
        if isinstance(primitive, TriangleMeshPrimitive):
            shape = meta.get("_raster_shape")
            is_opaque = float(primitive.rgba[3]) >= _OPAQUE
            if kind == "atom":
                if shape == "ellipsoid":
                    c = np.asarray(meta["_raster_center"], dtype=float)
                    a = np.asarray(meta["_raster_axes"], dtype=float).reshape(3, 3)
                    ln = np.asarray(meta["_raster_lengths"], dtype=float)
                elif shape == "sphere":
                    c = np.asarray(meta["_raster_center"], dtype=float)
                    a = np.eye(3)
                    ln = np.full(3, float(meta["_raster_radius"]))
                else:  # unknown atom mesh: bounding sphere of its vertices
                    low, high = primitive.vertices.min(axis=0), primitive.vertices.max(axis=0)
                    c = 0.5 * (low + high)
                    a = np.eye(3)
                    ln = np.full(3, 0.5 * float(np.max(high - low)))
                index.append(int(meta.get("atom_index", len(index))))
                centre.append(c)
                axes.append(a)
                lengths.append(np.maximum(ln, 1e-9))
                rgb.append(np.asarray(primitive.rgba[:3], dtype=float))
                opaque.append(is_opaque)
            elif kind == "bond" and shape == "cylinder":
                # every drawn bond (translucent and fade stubs included) is
                # an obstacle for label placement, though not an occluder
                d_start.append(np.asarray(meta["_raster_start"], dtype=float))
                d_end.append(np.asarray(meta["_raster_end"], dtype=float))
                d_radius.append(float(meta["_raster_radius"]))
                if is_opaque and PERIODIC_FADE_RAMP not in meta:
                    ids = [int(v) for v in (meta.get("atom_indices") or ())][:2]
                    ids += [-1] * (2 - len(ids))
                    b_start.append(np.asarray(meta["_raster_start"], dtype=float))
                    b_end.append(np.asarray(meta["_raster_end"], dtype=float))
                    b_radius.append(float(meta["_raster_radius"]))
                    b_atoms.append(ids)
            elif is_opaque and kind not in {"atom_label", MARK_KIND}:
                unmodelled += 1
        elif isinstance(primitive, LinePrimitive) and kind in CELL_LINE_KINDS:
            for segment in primitive.segments:
                edges.append(np.asarray(segment, dtype=float))
                widths.append(float(primitive.width_px))
    return SceneGeometry(
        atom_index=np.asarray(index, dtype=np.int64),
        centre=np.asarray(centre, dtype=float).reshape(-1, 3),
        axes=np.asarray(axes, dtype=float).reshape(-1, 3, 3),
        lengths=np.asarray(lengths, dtype=float).reshape(-1, 3),
        rgb=np.asarray(rgb, dtype=float).reshape(-1, 3),
        opaque=np.asarray(opaque, dtype=bool),
        bond_start=np.asarray(b_start, dtype=float).reshape(-1, 3),
        bond_end=np.asarray(b_end, dtype=float).reshape(-1, 3),
        bond_radius=np.asarray(b_radius, dtype=float),
        bond_atoms=np.asarray(b_atoms, dtype=np.int64).reshape(-1, 2),
        drawn_bond_start=np.asarray(d_start, dtype=float).reshape(-1, 3),
        drawn_bond_end=np.asarray(d_end, dtype=float).reshape(-1, 3),
        drawn_bond_radius=np.asarray(d_radius, dtype=float),
        edges=np.asarray(edges, dtype=float).reshape(-1, 2, 3),
        edge_width_px=np.asarray(widths, dtype=float),
        unmodelled=unmodelled,
    )


@dataclass(frozen=True)
class ProjectedAtoms:
    """Screen-space disc of every atom for one camera and canvas."""

    xy: np.ndarray  # (N, 2) pixels, y downward
    depth: np.ndarray  # (N,) camera depth of the centre
    radius_px: np.ndarray  # (N,) radius of the bounding disc
    in_canvas: np.ndarray  # (N,) centre inside the canvas and in the depth range


def pixels_per_unit(camera: CameraSpec, height: int, depth: np.ndarray) -> np.ndarray:
    """Pixels per Angstrom at ``depth`` (orthographic ignores ``depth``)."""

    if camera.projection == "perspective":
        focal = 1.0 / np.tan(np.radians(float(camera.fov_y_deg)) * 0.5)
        return 0.5 * height * focal / np.maximum(depth, 1e-12)
    return np.full_like(depth, 0.5 * height / float(camera.ortho_scale), dtype=float)


def project_atoms(
    scene: SceneGeometry, transform: CameraTransform, canvas: tuple[int, int]
) -> ProjectedAtoms:
    width, height = canvas
    if scene.n_atoms == 0:
        empty = np.zeros(0)
        return ProjectedAtoms(np.zeros((0, 2)), empty, empty, empty.astype(bool))
    projected = transform.project_world(scene.centre)
    radius_world = scene.lengths.max(axis=1)
    radius_px = radius_world * pixels_per_unit(transform.spec, height, projected.depth)
    xy = projected.xy
    in_canvas = (
        (projected.depth >= transform.spec.near)
        & (projected.depth <= transform.spec.far)
        & (xy[:, 0] >= 0.0)
        & (xy[:, 0] < width)
        & (xy[:, 1] >= 0.0)
        & (xy[:, 1] < height)
    )
    return ProjectedAtoms(xy, projected.depth, radius_px, in_canvas)


def _rays(transform: CameraTransform, xy: np.ndarray, canvas: tuple[int, int]):
    """Camera-space rays through pixel positions ``xy`` (``(..., 2)``).

    The direction has z = -1 so the ray parameter equals camera depth.
    """

    width, height = canvas
    spec = transform.spec
    aspect = width / height
    ndc_x = 2.0 * xy[..., 0] / width - 1.0
    ndc_y = 1.0 - 2.0 * xy[..., 1] / height
    zeros = np.zeros_like(ndc_x)
    if spec.projection == "perspective":
        tan = np.tan(np.radians(float(spec.fov_y_deg)) * 0.5)
        origin = np.stack((zeros, zeros, zeros), axis=-1)
        direction = np.stack((ndc_x * aspect * tan, ndc_y * tan, -np.ones_like(ndc_x)), axis=-1)
    else:
        half = float(spec.ortho_scale)
        origin = np.stack((ndc_x * half * aspect, ndc_y * half, zeros), axis=-1)
        direction = np.stack((zeros, zeros, -np.ones_like(ndc_x)), axis=-1)
    return origin, direction


def _ellipsoid_hit(origin, direction, centre, axes, lengths) -> np.ndarray:
    """Nearest ray parameter on ellipsoids; ``inf`` where the ray misses.

    ``origin``/``direction`` are ``(P, n, 3)``; ellipsoid arrays have a leading
    ``P`` axis (centre ``(P,3)``, axes ``(P,3,3)`` with principal axes as
    columns, lengths ``(P,3)``).
    """

    q = np.einsum("pnk,pkm->pnm", origin - centre[:, None, :], axes) / lengths[:, None, :]
    v = np.einsum("pnk,pkm->pnm", direction, axes) / lengths[:, None, :]
    a = np.einsum("pnm,pnm->pn", v, v)
    b = np.einsum("pnm,pnm->pn", q, v)
    c = np.einsum("pnm,pnm->pn", q, q) - 1.0
    disc = b * b - a * c
    ok = (disc >= 0.0) & (a > 0.0)
    root = np.sqrt(np.where(ok, disc, 0.0))
    t = (-b - root) / np.where(a > 0.0, a, 1.0)
    return np.where(ok & (t > 0.0), t, np.inf)


def _cylinder_hit(origin, direction, start, end, radius) -> np.ndarray:
    """Nearest ray parameter on finite cylinder sides; ``inf`` on a miss."""

    axis = end - start
    length = np.linalg.norm(axis, axis=1)
    u = (axis / np.maximum(length, 1e-12)[:, None])[:, None, :]
    w = origin - start[:, None, :]
    dp = direction - np.einsum("pnk,pnk->pn", direction, np.broadcast_to(u, direction.shape))[..., None] * u
    wp = w - np.einsum("pnk,pnk->pn", w, np.broadcast_to(u, w.shape))[..., None] * u
    a = np.einsum("pnk,pnk->pn", dp, dp)
    b = np.einsum("pnk,pnk->pn", dp, wp)
    c = np.einsum("pnk,pnk->pn", wp, wp) - (radius * radius)[:, None]
    disc = b * b - a * c
    ok = (disc >= 0.0) & (a > 1e-12)
    root = np.sqrt(np.where(ok, disc, 0.0))
    safe_a = np.where(a > 1e-12, a, 1.0)
    result = np.full(a.shape, np.inf)
    for sign in (+1.0, -1.0):  # far root first so the near root overrides it
        t = (-b + sign * root) / safe_a
        along = np.einsum("pnk,pnk->pn", w + t[..., None] * direction, np.broadcast_to(u, w.shape))
        valid = ok & (t > 0.0) & (along >= 0.0) & (along <= length[:, None])
        result = np.where(valid, np.minimum(result, t), result)
    return result


def _segment_distance(points: np.ndarray, a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """Distance from ``points`` ``(N,2)`` to segments ``a``-``b`` ``(B,2)`` -> ``(N,B)``."""

    ab = b - a
    denom = np.maximum(np.einsum("bk,bk->b", ab, ab), 1e-12)
    ap = points[:, None, :] - a[None, :, :]
    t = np.clip(np.einsum("nbk,bk->nb", ap, ab) / denom, 0.0, 1.0)
    nearest = a[None, :, :] + t[..., None] * ab[None, :, :]
    return np.linalg.norm(points[:, None, :] - nearest, axis=2)


def visible_fractions(
    scene: SceneGeometry,
    transform: CameraTransform,
    projected: ProjectedAtoms,
    canvas: tuple[int, int],
) -> np.ndarray:
    """Fraction of every atom's disc that is visible, in ``[0, 1]``."""

    count = scene.n_atoms
    if count == 0:
        return np.zeros(0)
    width, height = canvas
    unit = disc_samples()
    n = len(unit)
    samples = projected.xy[:, None, :] + projected.radius_px[:, None, None] * unit[None, :, :]
    origin, direction = _rays(transform, samples, canvas)
    rotation = transform.view_matrix[:3, :3]
    centre_cam = transform.world_to_camera(scene.centre)
    axes_cam = np.einsum("ij,njk->nik", rotation, scene.axes)
    own = _ellipsoid_hit(origin, direction, centre_cam, axes_cam, scene.lengths)
    nearest_other = np.full((count, n), np.inf)

    radius_world = scene.lengths.max(axis=1)
    candidates = np.nonzero(scene.opaque)[0]
    for start in range(0, count, 256):
        rows = np.arange(start, min(start + 256, count))
        gap = np.linalg.norm(
            projected.xy[rows, None, :] - projected.xy[None, candidates, :], axis=2
        )
        near = (
            (gap < projected.radius_px[rows, None] + projected.radius_px[None, candidates])
            & (projected.depth[None, candidates] - radius_world[None, candidates]
               < projected.depth[rows, None] + 1e-9)
            & (rows[:, None] != candidates[None, :])
        )
        ii, jj = np.nonzero(near)
        if len(ii) == 0:
            continue
        i, j = rows[ii], candidates[jj]
        hit = _ellipsoid_hit(origin[i], direction[i], centre_cam[j], axes_cam[j], scene.lengths[j])
        _reduce_min(nearest_other, i, hit)

    if len(scene.bond_radius):
        s_cam = transform.world_to_camera(scene.bond_start)
        e_cam = transform.world_to_camera(scene.bond_end)
        s_proj = transform.project_camera(s_cam)
        e_proj = transform.project_camera(e_cam)
        usable = np.minimum(s_proj.depth, e_proj.depth) > transform.spec.near
        bond_ids = np.nonzero(usable)[0]
        if len(bond_ids):
            bond_px = scene.bond_radius[bond_ids] * pixels_per_unit(
                transform.spec, height, 0.5 * (s_proj.depth + e_proj.depth)[bond_ids]
            )
            for start in range(0, count, 256):
                rows = np.arange(start, min(start + 256, count))
                gap = _segment_distance(projected.xy[rows], s_proj.xy[bond_ids], e_proj.xy[bond_ids])
                own_bond = (scene.bond_atoms[None, bond_ids, :] == scene.atom_index[rows, None, None]).any(axis=2)
                near = (
                    (gap < projected.radius_px[rows, None] + bond_px[None, :])
                    & ~own_bond
                    & (
                        np.minimum(s_proj.depth, e_proj.depth)[None, bond_ids]
                        - scene.bond_radius[None, bond_ids]
                        < projected.depth[rows, None]
                    )
                )
                ii, jj = np.nonzero(near)
                if len(ii) == 0:
                    continue
                i, j = rows[ii], bond_ids[jj]
                hit = _cylinder_hit(origin[i], direction[i], s_cam[j], e_cam[j], scene.bond_radius[j])
                _reduce_min(nearest_other, i, hit)

    on_surface = np.isfinite(own)
    inside = (
        (samples[..., 0] >= 0.0) & (samples[..., 0] < width)
        & (samples[..., 1] >= 0.0) & (samples[..., 1] < height)
    )
    clear = nearest_other >= own - DEPTH_TOLERANCE
    seen = (on_surface & inside & clear).sum(axis=1)
    total = on_surface.sum(axis=1)
    return np.where(total > 0, seen / np.maximum(total, 1), 0.0)


def _reduce_min(target: np.ndarray, rows: np.ndarray, values: np.ndarray) -> None:
    """``target[rows] = minimum(target[rows], values)`` with repeated rows."""

    np.minimum.at(target, rows, values)
