"""Generic, annotation-free render assets and exact projection sidecars.

The helpers in this module accept geometry and render intent only. They do not
infer chemical networks, labels or journal-specific colours. Callers construct
atoms, topology edges, polyhedra and scalar fields explicitly; the existing
backend-neutral planner and CPU depth compositor consume those records.
"""
from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

import numpy as np

from .camera import CameraTransform
from .contracts import CameraSpec, ViewSpec
from .geometry import bond_primitives
from .isosurface_framing import DEFAULT_FRAMING_MARGIN
from .planning import _coerce_dataclass, _normalise_source, prepare_render
from .representations import SPHERE_ONLY_REPRESENTATIONS


_PROJECTION_SCHEMA = "atomaestro.projection/v1"
_DEFAULT_DASH = (3.0, 2.0)
_COMPLETE_FRAGMENT_MAX_HOPS = 64
# Smallest automatic half-extent (Å) on any camera axis, so a point-like or
# flat visible set still yields a non-degenerate window and clip range.
_MIN_FRAME_HALF_EXTENT = 0.5
# Orthographic eye distance and near/far half-range, in units of the radius
# of the fitted support box. 3 and 2 put the near plane one radius in front
# of the box and the far plane one radius behind it.
_EYE_DISTANCE_IN_RADII = 3.0
_CLIP_HALF_RANGE_IN_RADII = 2.0
# Above this |cos| between the hkl normal and +x, +y seeds the screen-up vector.
_HKL_UP_HINT_PARALLEL_COSINE = 0.98


def semantic_style_groups(groups: Any) -> list[dict[str, Any]]:
    """Convert small selector records to the existing atom-group contract.

    ``atom_indices`` and ``molecule_indices`` may be given directly at the top
    level. Colour and alpha aliases are deliberately converted *before* plan
    compilation; the immutable RenderPlan contains resolved primitives only.
    """
    output = []
    for item in groups or ():
        if not isinstance(item, Mapping):
            raise TypeError("each semantic style group must be a mapping")
        rule = dict(item)
        selector = dict(rule.pop("selector", {}) or {})
        for key in ("atom_indices", "molecule_indices", "labels", "elements"):
            if key in rule:
                selector[key] = tuple(int(v) if "indices" in key else str(v)
                                      for v in rule.pop(key))
        colour = rule.pop("color_override", rule.pop("color", None))
        if colour is not None:
            rule["color"] = colour
        alpha = rule.pop("alpha", rule.pop("opacity", None))
        if alpha is not None:
            if not np.isfinite(alpha) or not 0.0 <= float(alpha) <= 1.0:
                raise ValueError("semantic alpha must lie in [0, 1]")
            rule["opacity"] = float(alpha)
        rule["selector"] = selector
        output.append(rule)
    return output


def _load_source(source: Any) -> Any:
    if isinstance(source, (str, Path)):
        from ..agent import load_structure

        return load_structure(Path(source), frame=0)
    return source


def _scene_for_asset(source: Any, view: ViewSpec, representation: str) -> tuple[dict[str, Any], Any]:
    loaded = _load_source(source)
    bundle = getattr(loaded, "bundle", None)
    if bundle is None and hasattr(loaded, "frames") and loaded.frames:
        frame = loaded.frames[0]
        bundle = getattr(frame, "bundle", None)
    scene = _normalise_source(
        loaded,
        display_mode=view.display,
        show_hydrogen=True,
        include_boundary_replicas=view.include_boundary_replicas,
        include_cross_boundary_bond_endpoints=representation not in SPHERE_ONLY_REPRESENTATIONS,
    )
    # A live analysis object's repr contains its process address. Keep
    # asset receipts reproducible across fresh reads of the same source.
    from ..structure.molcrys_bridge import CrystalAnalysis

    analysis = scene.get("molcrys_provenance")
    if isinstance(analysis, CrystalAnalysis):
        scene["molcrys_provenance"] = {
            "source": "MolCrysKit",
            "source_sha256": getattr(bundle, "source_sha256", None),
            "site_count": len(analysis.site_records),
            "bond_count": len(analysis.bond_records),
        }
    return scene, bundle


def _lattice_matrix(scene: Mapping[str, Any]) -> np.ndarray:
    matrix = scene.get("M")
    if matrix is None:
        matrix = scene.get("matrix")
    return np.asarray(matrix, dtype=float)


def _fractions(atoms: Sequence[Mapping[str, Any]], matrix: np.ndarray) -> np.ndarray:
    positions = np.asarray([a.get("frac") if a.get("frac") is not None
                            else np.asarray(a["cart"], dtype=float) @ np.linalg.inv(matrix)
                            for a in atoms], dtype=float)
    return positions


def _crop_scene(
    scene: dict[str, Any],
    *,
    fractional_bounds: tuple[Iterable[float], Iterable[float]] | None,
    plane_bounds: Mapping[str, Any] | None,
    complete_molecules: bool,
) -> dict[str, Any]:
    """Apply explicit index-free fractional selection and optional graph completion."""
    if fractional_bounds is None and plane_bounds is None:
        return scene
    from ..transforms.core import rebuild_scene_with_atoms

    atoms = list(scene.get("draw_atoms") or scene.get("atoms") or [])
    if not atoms:
        raise ValueError("cannot crop an empty structure")
    matrix = _lattice_matrix(scene)
    scene.setdefault("M", matrix)
    frac = _fractions(atoms, matrix)
    selected = np.ones(len(atoms), dtype=bool)
    if fractional_bounds is not None:
        lower = np.broadcast_to(np.asarray(fractional_bounds[0], dtype=float), (3,))
        upper = np.broadcast_to(np.asarray(fractional_bounds[1], dtype=float), (3,))
        if np.any(upper < lower):
            raise ValueError("fractional upper bounds must not be below lower bounds")
        selected &= np.all((frac >= lower) & (frac <= upper), axis=1)
    if plane_bounds is not None:
        hkl = np.asarray(plane_bounds["hkl"], dtype=float)
        if hkl.shape != (3,) or not np.any(hkl):
            raise ValueError("plane_bounds.hkl must contain a non-zero three-vector")
        lo, hi = (float(v) for v in plane_bounds.get("range", (0.0, 1.0)))
        coordinate = frac @ hkl
        selected &= (coordinate >= lo) & (coordinate <= hi)
    if not selected.any():
        raise ValueError("the requested fractional selection contains no atoms")
    scene = rebuild_scene_with_atoms(scene, [a for a, keep in zip(atoms, selected) if keep])
    if complete_molecules:
        from ..transforms.core import atoms_completing_fragment

        remaining = list(scene.get("draw_atoms") or [])
        finite_seeds = [
            index for index, atom in enumerate(remaining)
            if atom.get("_periodic_component_rank") == 0
        ]
        if not finite_seeds:
            scene["asset_warnings"] = [
                "the selected geometry intersects extended topology or lacks "
                "finite-component rank metadata; no unbounded fragment expansion was attempted"
            ]
            return scene
        extras = atoms_completing_fragment(
            remaining,
            _lattice_matrix(scene),
            seed_indices=finite_seeds,
            source_atoms=scene.get("_canonical_source_atoms"),
            site_records=scene.get("_canonical_site_records"),
            bond_records=scene.get("_canonical_bond_records"),
            max_hops=_COMPLETE_FRAGMENT_MAX_HOPS,
            require_convergence=True,
        )
        identities = {
            (str(atom.get("_raw_instance_id") or atom.get("label")), tuple(atom.get("_image_shift", (0, 0, 0))))
            for atom in remaining
        }
        merged = remaining + [
            atom for atom in extras
            if (str(atom.get("_raw_instance_id") or atom.get("label")),
                tuple(atom.get("_image_shift", (0, 0, 0)))) not in identities
        ]
        scene = rebuild_scene_with_atoms(scene, merged)
    return scene


def materialise_asset_scene(
    source: Any,
    *,
    view: ViewSpec | Mapping[str, Any] | None = None,
    supercell: Iterable[int] = (1, 1, 1),
    slab: Mapping[str, Any] | None = None,
    fractional_bounds: tuple[Iterable[float], Iterable[float]] | None = None,
    plane_bounds: Mapping[str, Any] | None = None,
    complete_molecules: bool = True,
    representation: str = "ball_stick",
) -> dict[str, Any]:
    """Reuse the established repeat/slab/scene pipeline for publication inputs."""
    view_spec = _coerce_dataclass(ViewSpec, view)
    if not isinstance(complete_molecules, bool):
        raise TypeError("complete_molecules must be a bool")
    if not complete_molecules:
        view_spec = replace(view_spec, include_boundary_replicas=False)
    scene, bundle = _scene_for_asset(source, view_spec, representation)
    from ..transforms.pipeline import apply_one_transform

    counts = tuple(int(v) for v in supercell)
    if len(counts) != 3 or any(v < 1 for v in counts):
        raise ValueError("supercell must contain three positive integers")
    if counts != (1, 1, 1):
        if slab is not None:
            raise ValueError("slab rebuilds the source cell and cannot be combined with supercell")
        scene = apply_one_transform(
            scene,
            {"kind": "repeat", "params": dict(zip("abc", counts))},
            bundle=bundle,
        )
    if slab is not None:
        if bundle is None:
            raise ValueError("slab requires a source with a crystal bundle")
        scene = apply_one_transform(
            scene,
            {"kind": "slab", "params": dict(slab)},
            bundle=bundle,
        )
        # The transform replaces M. Keep both scene spellings aligned for
        # fractional crops, reciprocal normals and downstream consumers.
        scene["matrix"] = scene["M"]
    result = _crop_scene(
        scene,
        fractional_bounds=fractional_bounds,
        plane_bounds=plane_bounds,
        complete_molecules=complete_molecules,
    )
    result["atoms"] = list(result.get("draw_atoms") or result.get("atoms") or [])
    return result


def hkl_direction(matrix: Any, hkl: Iterable[float]) -> np.ndarray:
    """Return the physical normal of the indexed plane for a row-vector lattice."""
    matrix = np.asarray(matrix, dtype=float)
    indices = np.asarray(tuple(hkl), dtype=float)
    if matrix.shape != (3, 3) or indices.shape != (3,) or not np.any(indices):
        raise ValueError("hkl requires a non-zero three-vector and a 3x3 lattice")
    result = np.linalg.inv(matrix) @ indices
    return result / np.linalg.norm(result)


def require_orthographic_projection(projection: Any) -> None:
    """Reject perspective publication output instead of silently replacing it.

    The publication path frames, scales and documents orthographic images
    only; a perspective request is an explicit error until it gets its own
    distance/field-of-view fit.
    """
    if projection != "orthographic":
        raise ValueError(
            f"perspective publication output is not supported yet (got projection="
            f"{projection!r}); use projection='orthographic'"
        )


def _ortho_scale_for_px(height: int, px_per_angstrom: float) -> float:
    if not np.isfinite(px_per_angstrom) or float(px_per_angstrom) <= 0:
        raise ValueError("px_per_angstrom must be finite and greater than zero")
    return float(height) / (2.0 * float(px_per_angstrom))


def publication_orientation(
    scene: Mapping[str, Any],
    *,
    view_axis: str | None = None,
    hkl: Iterable[float] | None = None,
) -> tuple[np.ndarray, np.ndarray]:
    """Return ``(toward_camera, up)`` for a lattice axis or an hkl plane normal."""
    matrix = _lattice_matrix(scene)
    from ..math.rotation import axis_camera_basis, normalize_vector

    if hkl is None:
        _right, up, direction = axis_camera_basis(matrix, view_axis or "c")
        return np.asarray(direction, dtype=float), np.asarray(up, dtype=float)
    direction = hkl_direction(matrix, hkl)
    hint = np.asarray([1.0, 0.0, 0.0])
    if abs(float(np.dot(hint, direction))) > _HKL_UP_HINT_PARALLEL_COSINE:
        hint = np.asarray([0.0, 1.0, 0.0])
    right = normalize_vector(np.cross(hint, direction), name="camera right")
    up = normalize_vector(np.cross(direction, right), name="camera up")
    return direction, up


def fit_camera_to_primitives(
    camera: CameraSpec | Mapping[str, Any],
    primitives: Iterable[Any],
    *,
    width: int,
    height: int,
    px_per_angstrom: float | None = None,
    framing_margin: float = DEFAULT_FRAMING_MARGIN,
) -> CameraSpec:
    """Frame drawn primitives in an orthographic camera, keeping its orientation.

    The camera's view direction and up vector are kept. Its target is moved
    to the centre of the primitives' support box in the camera basis (screen
    right, screen up, view depth), measured with
    :func:`mat_viewer.render.primitive_extent.primitives_axis_bounds`, so
    sphere radii, per-atom radius overrides, ORTEP ellipsoids, cylinder
    radii, polyhedra, lines and any drawn cell box are all inside the box.
    ``ortho_scale`` is the larger of the half-height and the aspect-corrected
    half-width times ``framing_margin``; a given ``px_per_angstrom`` fixes it
    to ``height / (2 * px_per_angstrom)`` instead, and content outside that
    fixed window is clipped. Near/far planes enclose the whole support box.
    """
    spec = _coerce_dataclass(CameraSpec, camera)
    require_orthographic_projection(spec.projection)
    if not np.isfinite(framing_margin) or float(framing_margin) <= 0.0:
        raise ValueError("framing_margin must be finite and greater than zero")
    from .primitive_extent import primitives_axis_bounds

    transform = CameraTransform(spec, width, height)
    axes = np.vstack((transform.right, transform.up, transform.forward))
    bounds = primitives_axis_bounds(primitives, axes)
    if bounds is None:
        raise ValueError("cannot fit a camera to an empty visible geometry set")
    lower, upper = bounds
    centre = 0.5 * (lower + upper)
    half = np.maximum(0.5 * (upper - lower), _MIN_FRAME_HALF_EXTENT)
    if px_per_angstrom is None:
        ortho_scale = max(half[1], half[0] * height / width) * float(framing_margin)
    else:
        ortho_scale = _ortho_scale_for_px(height, px_per_angstrom)
    radius = float(np.linalg.norm(half))
    distance = radius * _EYE_DISTANCE_IN_RADII
    fitted = spec.with_fit(
        target=centre @ axes, distance=distance, ortho_scale=ortho_scale,
    )
    return replace(
        fitted,
        near=distance - radius * _CLIP_HALF_RANGE_IN_RADII,
        far=distance + radius * _CLIP_HALF_RANGE_IN_RADII,
    )


def fit_plan_camera(
    plan: Any,
    *,
    px_per_angstrom: float | None = None,
    framing_margin: float = DEFAULT_FRAMING_MARGIN,
) -> Any:
    """Refit every viewport camera of a plan to that viewport's drawn primitives."""
    from .cpu.raster import _viewport_bounds

    viewports = []
    for vp in plan.viewports:
        left, top, right, bottom = _viewport_bounds(vp, plan.width, plan.height)
        camera = fit_camera_to_primitives(
            vp.camera, vp.primitives,
            width=max(1, right - left), height=max(1, bottom - top),
            px_per_angstrom=px_per_angstrom, framing_margin=framing_margin,
        )
        viewports.append(replace(vp, camera=camera))
    return replace(plan, viewports=tuple(viewports))


def publication_camera(
    camera: CameraSpec | Mapping[str, Any],
    *,
    px_per_angstrom: float | None = None,
    height: int = 720,
) -> CameraSpec:
    """Validate a caller-fixed camera and optionally lock its physical scale.

    The camera's target and orientation are kept; only ``ortho_scale``
    changes when ``px_per_angstrom`` is given.
    """
    result = _coerce_dataclass(CameraSpec, camera)
    require_orthographic_projection(result.projection)
    if px_per_angstrom is not None:
        result = replace(result, ortho_scale=_ortho_scale_for_px(height, px_per_angstrom))
    return result


def projection_payload(plan: Any) -> dict[str, Any]:
    """Serialize final-PNG camera and projection matrices, without sampling scale."""
    viewports = list(plan.viewports)
    if len(viewports) != 1:
        raise ValueError("a publication sidecar requires exactly one viewport")
    vp = viewports[0]
    from .cpu.raster import _viewport_bounds

    left, top, right, bottom = _viewport_bounds(vp, plan.width, plan.height)
    width, height = right - left, bottom - top
    transform = CameraTransform(vp.camera, width, height)
    px_clip = np.array([
        [width / 2, 0.0, 0.0, width / 2 + left],
        [0.0, -height / 2, 0.0, height / 2 + top],
        [0.0, 0.0, 1.0, 0.0],
        [0.0, 0.0, 0.0, 1.0],
    ])
    world_clip = transform.view_projection_matrix
    ortho = vp.camera.projection == "orthographic"
    ppa = float(height / (2.0 * vp.camera.ortho_scale)) if ortho else None
    return {
        "schema": _PROJECTION_SCHEMA,
        "units": "angstrom",
        "coordinate_convention": "multiply homogeneous column vectors on the left by the matrix, then divide by w",
        "pixel_centres": "top-left edge origin, pixel (i, j) centred at (i + 0.5, j + 0.5), y down",
        "image_size_px": [int(plan.width), int(plan.height)],
        "viewport_rect": list(vp.rect),
        "viewport_size_px": [width, height],
        "viewport_offset_px": [left, top],
        "world_to_camera": transform.view_matrix.tolist(),
        "world_to_clip": world_clip.tolist(),
        "world_to_pixel": (px_clip @ world_clip).tolist(),
        "pixel_from_ndc": px_clip.tolist(),
        "projection": vp.camera.projection,
        "px_per_angstrom": ppa,
        "angstrom_per_pixel": None if ppa is None else 1.0 / ppa,
        "camera_basis": {
            "right": transform.right.tolist(),
            "up": transform.up.tolist(),
            "forward": transform.forward.tolist(),
            "toward_camera": (-transform.forward).tolist(),
        },
        "camera": {
            "position": list(vp.camera.position),
            "target": list(vp.camera.target),
            "up": list(vp.camera.up),
            "ortho_scale": float(vp.camera.ortho_scale),
            "near": float(vp.camera.near),
            "far": float(vp.camera.far),
        },
        "plan_sha256": plan.fingerprint(),
    }


def bare_asset_plan(plan: Any) -> Any:
    """Keep only geometry and remove every label/decoration from a plan."""
    metadata = dict(plan.metadata)
    metadata.pop("atom_property_color", None)
    for key in list(metadata):
        if any(token in key for token in ("label", "compass", "colorbar", "title", "legend")):
            metadata.pop(key, None)
    metadata["bare_asset"] = True
    metadata["scale"] = 1
    viewports = []
    for vp in plan.viewports:
        primitives = tuple(
            primitive for primitive in vp.primitives
            if primitive.__class__.__name__ not in {"TextPrimitive"}
            and primitive.semantic_id != "unit-cell"
        )
        viewports.append(replace(vp, primitives=primitives, rect=(0.0, 0.0, 1.0, 1.0)))
    return replace(plan, background=(0.0, 0.0, 0.0, 0.0),
                   viewports=tuple(viewports), metadata=metadata)


def _contact_annotation(entry: Mapping[str, Any], index: int) -> dict[str, Any]:
    style = dict(entry.get("style", {}) or {})
    style.setdefault("dash", tuple(entry.get("dash", _DEFAULT_DASH)))
    line_width = entry.get("line_width", entry.get("width", style.get("width_px", 1.5)))
    color = entry.get("color", style.get("color", "#4A4A4A"))
    alpha = float(entry.get("alpha", style.get("opacity", 1.0)))
    depth_test = entry.get("depth_test", style.get("depth_test", True))
    def half_style(end_color):
        return {
            "color": end_color,
            "width_px": float(line_width),
            "opacity": alpha,
            "dash": tuple(style["dash"]),
            "depth_test": depth_test,
        }
    start = entry["start"]
    end = entry["end"]
    end_color = entry.get("end_color")
    if end_color is None or end_color == color:
        return {"id": f"contact:{entry.get('id', index)}",
                "start": start, "end": end, "style": half_style(color)}
    raise ValueError("two-colour dashed contacts require separate continuous-colour entries")


def _edge_layer(net_edges: Any):
    """Return display-only annotations and optional physical-radius cylinders."""
    entries = net_edges.get("edges", net_edges) if isinstance(net_edges, Mapping) else net_edges
    annotations, cylinders = [], []
    nodes = np.asarray(net_edges["nodes"], dtype=float) if isinstance(net_edges, Mapping) and "nodes" in net_edges else None
    for index, edge in enumerate(entries):
        record = {} if nodes is not None else dict(edge)
        if nodes is not None:
            first, second = edge
            record = dict(net_edges)
            record.pop("nodes", None)
            record.pop("edges", None)
            record["start"] = nodes[int(first)]
            record["end"] = nodes[int(second)]
        # Keep custom network guides distinct from ordinary covalent/contact
        # annotations, whose identifiers also default to ``contact:<index>``.
        if not record.get("id"):
            record["id"] = f"net-edge:{index}"
        radius = record.get("radius")
        if radius is None:
            annotations.append(_contact_annotation(record, index))
            continue
        if not np.isfinite(radius) or float(radius) <= 0:
            raise ValueError("net-edge radius must be positive and finite")
        cylinders.extend(bond_primitives(
            f"net-edge:{record.get('id', index)}",
            record["start"], record["end"], float(radius),
            record.get("color", "#777777"),
            alpha=float(record.get("alpha", 1.0)),
            metadata={"kind": "net_edge", "display_only": True},
        ))
    return annotations, cylinders


def build_publication_plan(
    source: Any,
    *,
    render: Any = None,
    view: ViewSpec | Mapping[str, Any] | None = None,
    camera: Any = None,
    projection: str = "orthographic",
    view_axis: str | None = None,
    hkl: Iterable[float] | None = None,
    px_per_angstrom: float | None = None,
    supercell: Iterable[int] = (1, 1, 1),
    slab: Mapping[str, Any] | None = None,
    fractional_bounds: tuple[Iterable[float], Iterable[float]] | None = None,
    plane_bounds: Mapping[str, Any] | None = None,
    complete_molecules: bool = True,
    polyhedra: Any = None,
    atom_groups: Any = None,
    net_edges: Any = None,
    dashed_contacts: Any = None,
    scalar_values: Any = None,
    cmap: str = "viridis",
    topology_data: Mapping[str, Any] | None = None,
    bond_groups: Any = None,
    framing_margin: float = DEFAULT_FRAMING_MARGIN,
    bare_asset: bool = False,
) -> Any:
    """Compile geometry-only publication intent into a backend-neutral plan.

    Without ``camera`` the view is oriented by ``view_axis``/``hkl`` and then
    framed by :func:`fit_plan_camera` against the primitives of the final
    plan (after ``bare_asset`` stripping), so everything drawn is in frame
    unless ``px_per_angstrom`` fixes the scale. A given ``camera`` is used
    unchanged apart from that scale lock. Only orthographic output is
    supported; a perspective request raises ``ValueError``.
    """
    require_orthographic_projection(projection)
    render_spec = _coerce_render_spec(render)
    view_spec = _coerce_dataclass(ViewSpec, view)
    scene = materialise_asset_scene(
        source, view=view_spec, supercell=supercell, slab=slab,
        fractional_bounds=fractional_bounds, plane_bounds=plane_bounds,
        complete_molecules=complete_molecules, representation=render_spec.representation,
    )
    if polyhedra is not None:
        scene["polyhedra"] = list(polyhedra)
    groups = list(scene.get("atom_groups") or []) + semantic_style_groups(atom_groups)
    if camera is None:
        # Orientation only: ORTEP hatching reads the view direction while the
        # plan is compiled. Target and scale are fitted to the final plan below.
        direction, up = publication_orientation(scene, view_axis=view_axis, hkl=hkl)
        camera_spec = CameraSpec.looking_along(direction, up=up)
    else:
        camera_spec = publication_camera(
            camera, px_per_angstrom=px_per_angstrom, height=render_spec.height,
        )
    # ``bond_annotations`` is display-only geometry, never a chemical graph edit.
    if net_edges is not None or dashed_contacts is not None:
        # Mapping inputs keep nested lists owned by the caller.
        scene["bond_annotations"] = list(scene.get("bond_annotations") or ())
    edge_cylinders = ()
    if net_edges is not None:
        annotation, edge_cylinders = _edge_layer(net_edges)
        scene["bond_annotations"].extend(annotation)
    if dashed_contacts is not None:
        scene["bond_annotations"].extend(
            _contact_annotation(dict(item), index)
            for index, item in enumerate(dashed_contacts)
        )
    kwargs = {}
    if scalar_values is not None:
        raw = np.asarray(list(scene.get("atoms") or scene.get("draw_atoms") or []), dtype=object)
        count = len(raw)
        values = np.asarray(scalar_values, dtype=float)
        if values.ndim == 1 and len(values) != count:
            labels = [a.get("_source_molecule_index", a.get("_molecule_index")) for a in raw]
            unique = list(dict.fromkeys(labels))
            if all(label is not None for label in labels) and len(values) == len(unique):
                values = np.asarray([values[unique.index(label)] for label in labels])
        if values.ndim != 1 or len(values) != count:
            raise ValueError("scalar_values needs one value per atom or per connected molecule")
        from ..properties import (
            AtomPropertyColorSpec, DisplayPropertyContext, ReducedProperty,
            resolve_property_scale,
        )
        reduced = ReducedProperty(values=values, reduction="scalar", fields=("asset_scalar",))
        spec = AtomPropertyColorSpec(fields=("asset_scalar",), colormap=cmap, show_colorbar=False)
        kwargs["display_property_color"] = DisplayPropertyContext(
            spec=spec, frames=(reduced,), source_frame_indices=(int(scene.get("frame_index", 0)),),
            scale=resolve_property_scale([reduced.values], spec),
        )
    plan = prepare_render(
        scene,
        view=ViewSpec(display=scene.get("display_mode", view_spec.display),
                      include_boundary_replicas=view_spec.include_boundary_replicas and complete_molecules),
        camera=camera_spec,
        render=render_spec,
        topology_data=topology_data,
        atom_groups=groups,
        bond_groups=bond_groups,
        **kwargs,
    )
    if edge_cylinders:
        from .surface_material import attach_surface_material

        edge_cylinders = attach_surface_material(
            tuple(edge_cylinders), render_spec.surface_material,
        )
        if render_spec.shading == "flat":
            edge_cylinders = tuple(
                replace(primitive, vertex_normals=None) for primitive in edge_cylinders
            )
        vp = plan.viewports[0]
        primitives = tuple(sorted(
            tuple(vp.primitives) + tuple(edge_cylinders),
            key=lambda primitive: primitive.semantic_id,
        ))
        plan = replace(plan, viewports=(replace(vp, primitives=primitives), *plan.viewports[1:]))
    if bare_asset:
        plan = bare_asset_plan(plan)
    if camera is None:
        plan = fit_plan_camera(
            plan, px_per_angstrom=px_per_angstrom, framing_margin=framing_margin,
        )
    return replace(plan, warnings=tuple(plan.warnings) + tuple(scene.get("asset_warnings", [])))


def _coerce_render_spec(render: Any):
    from .contracts import RenderSpec

    if render is None:
        return RenderSpec(show_axes=False, show_labels=False, show_cell=False)
    if isinstance(render, RenderSpec):
        return render
    allowed = {field.name for field in __import__("dataclasses").fields(RenderSpec)}
    values = dict(render.get("render_spec", render)) if isinstance(render, Mapping) else render
    unknown = sorted(set(values) - allowed)
    if unknown:
        raise ValueError(f"unknown RenderSpec fields: {', '.join(unknown)}")
    return RenderSpec(**values)


def write_projection_sidecar(plan: Any, output: str | Path) -> Path:
    """Write exact final-image camera math as UTF-8 JSON beside one asset."""
    path = Path(output)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(projection_payload(plan), ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8")
    return path


def render_publication_asset(
    source: Any,
    output: str | Path,
    *,
    output_format: str | None = None,
    bare_asset: bool = True,
    projection_sidecar: bool = True,
    **kwargs: Any,
) -> dict[str, Any]:
    """Render a transparent, optionally labelled-free asset and its projection."""
    output = Path(output)
    sidecar = output.with_suffix(".projection.json") if projection_sidecar else None
    _check_asset_paths(output, sidecar, source)
    if "render_spec" in kwargs:
        kwargs["render"] = kwargs.pop("render_spec")
    plan = build_publication_plan(source, bare_asset=bare_asset, **kwargs)
    return _write_asset(plan, output, sidecar, output_format=output_format)


def _check_asset_paths(output, sidecar, *sources):
    """Check both destinations before writing either file."""
    inputs = [Path(path) for item in sources
              if (path := getattr(item, "path", item)) is not None and isinstance(path, (str, Path))]
    for destination in (output, sidecar):
        if destination is None:
            continue
        for other in inputs:
            if (destination.resolve() == other.resolve() or
                    (destination.exists() and other.exists() and destination.samefile(other))):
                raise ValueError("asset input, output and projection paths must be distinct")
        inputs.append(destination)


def _write_asset(plan, output, sidecar, *, output_format=None):
    fmt = str(output_format or output.suffix.lstrip(".")).lower()
    from .cpu.raster import render_png
    from .cpu.vector import render_vector

    if fmt == "png":
        result = render_png(plan, output)
    elif fmt in {"svg", "pdf"}:
        result = render_vector(plan, output, format=fmt)
    else:
        raise ValueError("publication asset output must be PNG, SVG or PDF")
    if sidecar is not None:
        write_projection_sidecar(plan, sidecar)
    return {
        "ok": True,
        "backend": "cpu",
        "format": fmt,
        "width": result.width,
        "height": result.height,
        "plan_sha256": plan.fingerprint(),
        "output_sha256": result.output_sha256,
        "output": str(output.resolve()),
        "projection": str(sidecar.resolve()) if sidecar is not None else None,
        "warnings": list(plan.warnings),
    }


def render_asset_from_cli(
    args: Any,
    *,
    source: Any = None,
    render_spec: Any = None,
    view: Any = None,
    camera: Any = None,
    topology_data: Any = None,
    atom_groups: Any = None,
    bond_groups: Any = None,
) -> dict[str, Any]:
    """Adapt shared CLI parsing/loading to the asset builder without duplicating it."""
    if getattr(args, "backend", "cpu") != "cpu":
        raise ValueError("asset rendering requires the CPU backend")
    for name in ("vector_overlays", "cell_overlays"):
        if getattr(args, name, None) is not None:
            raise ValueError(f"--{name.replace('_', '-')} is not supported by asset rendering")
    config: dict[str, Any] = {}
    path = getattr(args, "asset_config", None)
    if path is not None:
        config = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(config, dict):
        raise ValueError("--asset-config must be a JSON object")
    if view is None:
        view = ViewSpec(display="cluster" if args.view == "cluster" else "unit_cell")
    # JSON can supply just one view field. Preserve the shared defaults
    # for the other field and respect explicit CLI selections.
    view = _coerce_dataclass(ViewSpec, view)
    view = replace(view, **config.pop("view", {}))
    if getattr(args, "view", "auto") != "auto":
        view = replace(view, display=args.view)
    if getattr(args, "include_boundary_replicas", None) is not None:
        view = replace(view, include_boundary_replicas=args.include_boundary_replicas)
    config["view"] = view
    if topology_data is not None:
        config["topology_data"] = topology_data
    for key, rules in (("atom_groups", atom_groups), ("bond_groups", bond_groups)):
        config[key] = list(rules or ()) + list(config.get(key) or ())
    repeat = getattr(args, "repeat", None)
    if repeat is not None and tuple(repeat) != (1, 1, 1):
        config["supercell"] = tuple(repeat)
    if getattr(args, "px_per_angstrom", None) is not None:
        config["px_per_angstrom"] = float(args.px_per_angstrom)
    if getattr(args, "projection", None) not in (None, "orthographic"):
        config["projection"] = args.projection
    bare = bool(config.pop("bare_asset", False) or getattr(args, "bare_asset", False))
    supplied = dict(config.pop("render_spec", config.pop("render", {})) or {})
    if render_spec is None:
        from .contracts import RenderSpec
        from .geometry import color_to_rgba

        render_spec = RenderSpec(
            representation=args.style, width=args.width, height=args.height,
            show_hydrogen=args.show_hydrogen, show_cell=bool(args.show_unit_cell),
            show_axes=bool(args.show_axes), show_labels=args.show_labels,
            background=color_to_rgba(args.background),
        )
    if bare:
        supplied.update(scale=1, show_axes=False, show_labels=False, show_cell=False,
                        background=(0.0, 0.0, 0.0, 0.0))
    spec = replace(render_spec, **supplied)
    if spec.backend != "cpu":
        raise ValueError("asset rendering requires the CPU backend")
    config["render"] = spec

    # Decide the camera after reading the asset, never shadow its orientation
    # with a default camera computed from the untransformed input.
    if getattr(args, "hkl", None) is not None:
        config["hkl"] = args.hkl
    if camera is not None:
        config["camera"] = camera
    slab_axis = config.get("slab") is not None and getattr(args, "camera_axis", None) is not None
    if slab_axis:
        # Only the transformed scene has the slab's real and reciprocal axes.
        config["view_axis"] = args.camera_axis
    orientations = [k for k in ("camera", "view_axis", "hkl") if config.get(k) is not None]
    if len(orientations) > 1:
        raise ValueError("choose only one of camera, view_axis and hkl")
    from .isosurface_framing import zoom_and_margin

    zoom, margin = zoom_and_margin(args)
    config.setdefault("framing_margin", margin / zoom)
    refit = False
    viewpoint = None
    if orientations:
        for name in ("camera_axis", "camera_position", "view_direction", "camera_target",
                     "camera_up", "camera_clip", "ortho_scale", "view_strategy"):
            if name == "camera_axis" and slab_axis:
                continue
            if getattr(args, name, None) is not None:
                raise ValueError(f"--{name.replace('_', '-')} conflicts with {orientations[0]}")
    elif source is not None:
        from argparse import Namespace
        from .cli_camera import _camera_spec

        effective = Namespace(**vars(args))
        effective.width, effective.height = spec.width, spec.height
        effective.style, effective.show_hydrogen = spec.representation, spec.show_hydrogen
        effective.show_unit_cell = spec.show_cell
        effective.atom_scale, effective.bond_radius = spec.atom_scale, spec.bond_radius
        effective.min_atom_radius = spec.min_atom_radius
        effective.include_boundary_replicas = view.include_boundary_replicas
        config["camera"] = _camera_spec(
            source, effective, display=view.display, topology_data=config.get("topology_data"),
        )
        viewpoint = getattr(effective, "view_recommendation", None)
        # The general camera orients the structure before repeat, crop and
        # decoration. Automatic framing must measure the final primitives.
        refit = all(getattr(args, key, None) is None for key in (
            "camera_position", "camera_target", "camera_clip", "ortho_scale",
        ))
    elif getattr(args, "camera_axis", None) is not None:
        config["view_axis"] = args.camera_axis
    output = Path(args.output)
    sidecar = None
    if config.pop("projection_sidecar", False) or bare:
        sidecar = output.with_suffix(".projection.json")
    if getattr(args, "projection_json", None):
        sidecar = Path(args.projection_json)
    _check_asset_paths(output, sidecar, args.input, path, getattr(args, "property_data", None))
    plan = build_publication_plan(
        args.input if source is None else source, bare_asset=bare, **config,
    )
    if refit:
        plan = fit_plan_camera(
            plan, px_per_angstrom=config.get("px_per_angstrom"), framing_margin=config["framing_margin"],
        )
    receipt = _write_asset(plan, output, sidecar)
    if viewpoint is not None:
        receipt["camera_fit"] = {"viewpoint": viewpoint, "target": list(plan.viewports[0].camera.target)}
    return receipt


__all__ = [
    "bare_asset_plan", "build_publication_plan", "fit_camera_to_primitives",
    "fit_plan_camera", "hkl_direction", "materialise_asset_scene",
    "projection_payload", "publication_camera", "publication_orientation",
    "render_asset_from_cli", "render_publication_asset",
    "require_orthographic_projection", "semantic_style_groups",
    "write_projection_sidecar",
]
