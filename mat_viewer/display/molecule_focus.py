"""Draw whole source molecules against their unit-cell environment with the CPU renderer."""

from __future__ import annotations

from dataclasses import asdict, dataclass, replace
from math import dist, isfinite

import mat_viewer.render as rendering
from mat_viewer.effects.refs import StructureRef
from mat_viewer.effects.snapshot import snapshot_from_crystal
from mat_viewer.loader import build_bundle_scene
from mat_viewer.render.camera import CameraTransform
from mat_viewer.render.picking import atom_instance_id, disorder_part_label
from mat_viewer.scene.drawing_identity import drawing_identity
from mat_viewer.scene.periodic import source_image_identity

DEFAULT_DIRECTION = (0, 8, 3)
DEFAULT_OPACITY = 0.45


@dataclass(frozen=True)
class ContextFade:
    """Smoothstep between endpoint multipliers at two distances in Å."""

    near_A: float
    far_A: float
    near_alpha: float
    far_alpha: float

    def __post_init__(self):
        if not 0 <= self.near_A < self.far_A or not isfinite(self.far_A):
            raise ValueError("require finite 0 <= near_A < far_A")
        if not 0 <= self.far_alpha <= self.near_alpha <= 1:
            raise ValueError("require 0 <= far_alpha <= near_alpha <= 1")

    def alpha(self, distance):
        t = min(1, max(0, (distance - self.near_A) / (self.far_A - self.near_A)))
        return self.near_alpha + (self.far_alpha - self.near_alpha) * t * t * (
            3 - 2 * t
        )


def _selector(scene, molecule_indices):
    selected = tuple(molecule_indices)
    if not selected or any(type(i) is not int or i < 0 for i in selected):
        raise ValueError("select one or more nonnegative integer molecule indices")
    atoms = scene["draw_atoms"]
    if any(
        a.get("_periodic_component_rank") != 0
        or a.get("_source_molecule_index") is None
        for a in atoms
    ):
        raise ValueError(
            "molecular focus requires finite molecules with known rank zero"
        )
    focus = set(selected)
    missing = focus - {a["_source_molecule_index"] for a in atoms}
    if missing:
        raise ValueError(f"unknown source molecule indices {sorted(missing)}")
    endpoints = {b[key] for b in scene["bonds"] for key in ("i", "j")}
    for i, atom in enumerate(atoms):
        if i not in endpoints and atom["_source_molecule_index"] not in focus:
            raise ValueError("wireframe would omit an isolated context atom")
    return {"molecule_indices": sorted(focus)}


def _anchors(scene, plan):
    atoms = scene["draw_atoms"]
    camera = CameraTransform(plan.camera, plan.width, plan.height)
    projected = camera.project_world([a["cart"] for a in atoms])
    anchors = {}
    for i, atom in enumerate(atoms):
        instance = atom_instance_id(atom)
        identity = source_image_identity(atom, scene["_canonical_source_atoms"], i)
        if identity is None or instance in anchors:
            raise ValueError("missing or ambiguous periodic site identity")
        anchors[instance] = {
            "element": atom["elem"],
            "site_id": atom["_mck_atom_id"],
            "molecule_index": atom["_source_molecule_index"],
            "image": identity[1],
            # Like the finite fragment keys in scene.periodic, this shift
            # is relative to the unwrapped molecule, not the wrapped site.
            "copy_shift": drawing_identity(atom)[1],
            "assembly": atom.get("da"),
            "part": disorder_part_label(atom),
            "occupancy": atom["occ"],
            "world_A": atom["cart"].tolist(),
            "xy_px": projected.xy[i].tolist(),
        }
    return anchors


def focus_plan(
    bundle,
    targets,
    *,
    scope,
    fade: ContextFade | None = None,
    context_opacity=DEFAULT_OPACITY,
    width=720,
    height=720,
    direction=DEFAULT_DIRECTION,
):
    """Return a single-view plan and a source-to-pixel map for a loaded molecular crystal."""
    if not 0 <= context_opacity <= 1:
        raise ValueError("context_opacity must be in [0, 1]")
    scene = build_bundle_scene(
        bundle,
        display_mode="unit_cell",
        include_boundary_replicas=True,
        include_minor=True,
    )
    atoms = scene["draw_atoms"]
    if scope in ("molecule", "source_site"):
        by_id = {}
        for atom in atoms:
            key = (
                atom_instance_id(atom) if scope == "molecule" else atom["_mck_atom_id"]
            )
            previous = by_id.setdefault(key, atom)
            if previous is not atom and (
                scope == "molecule"
                or previous["_source_index"] != atom["_source_index"]
            ):
                raise ValueError("ambiguous focus identity")
        ids = tuple(targets)
        if (
            not ids
            or len(set(ids)) != len(ids)
            or any(not isinstance(i, str) or not i or i not in by_id for i in ids)
        ):
            raise ValueError(
                "missing, stale or ambiguous focus instance IDs or source sites"
            )
        targets = [by_id[i]["_source_molecule_index"] for i in ids]
    elif scope != "molecule_indices":
        raise ValueError("scope must be molecule, source_site or molecule_indices")
    focus = _selector(scene, targets)
    plan = rendering.prepare_render(
        scene,
        render=rendering.RenderSpec(
            width=width,
            height=height,
            show_cell=False,
            disorder="opacity",
            atom_scale=3.4,
            bond_radius=0.09,
        ),
        atom_groups=[
            {"selector": {"all": True}, "style": "wireframe"},
            {"selector": focus, "style": "ball_stick"},
        ],
        bond_groups=[
            {"selector": {"all": True}, "style": "wireframe", "radius_scale": 5.0},
            {"selector": focus, "style": "stick", "radius_scale": 1.0},
        ],
    )
    # Group opacity replaces the disorder weight. Multiplying the resolved
    # wireframe alpha keeps both endpoint colours and every occupancy factor.
    selected = set(focus["molecule_indices"])
    points = [a["cart"] for a in atoms if a["_source_molecule_index"] in selected]
    weights = [
        fade.alpha(min(dist(a["cart"], point) for point in points))
        if fade
        else context_opacity
        for a in atoms
    ]

    def multiplier(p):
        i, j = p.metadata["atom_indices"]
        return (weights[i] + weights[j]) / 2

    primitives = tuple(
        replace(p, rgba=(*p.rgba[:3], p.rgba[3] * multiplier(p)))
        if isinstance(p, rendering.LinePrimitive) and p.metadata.get("kind") == "bond"
        else p
        for p in plan.primitives
    )
    # Structure-only plans use a bounding sphere that holds for any direction.
    fitted = plan.camera
    view = rendering.CameraSpec.looking_along(
        direction,
        target=fitted.target,
        distance=dist(fitted.position, fitted.target),
        near=fitted.near,
        far=fitted.far,
        ortho_scale=fitted.ortho_scale,
    )
    viewport = replace(plan.viewports[0], primitives=primitives, camera=view)
    plan = replace(plan, viewports=(viewport,))
    snapshot = snapshot_from_crystal(bundle.crystal, ref=StructureRef("source", 1))
    return plan, {
        "structure_fingerprint": snapshot.fingerprint,
        "focus": focus,
        "scope": scope,
        "context_opacity": None if fade else context_opacity,
        "fade": asdict(fade) if fade else None,
        "image_size_px": [width, height],
        "camera": asdict(plan.camera),
        "px_per_angstrom": height / (2 * plan.camera.ortho_scale),
        "anchors": _anchors(scene, plan),
    }


def _validate_pairs(details, pairs, pair_scope):
    maps = {"molecule_index": ({}, {}), "site_id": ({}, {})}
    if pair_scope == "instance":
        maps["molecule copy"] = ({}, {})
    lookups = []
    for side, info in enumerate(details):
        selected = info["focus"]["molecule_indices"]
        lookup = {
            (key if pair_scope == "instance" else a["site_id"]): a
            for key, a in info["anchors"].items()
            if a["molecule_index"] in selected
        }
        if {pair[side] for pair in pairs} != lookup.keys():
            raise ValueError(
                f"incomplete {pair_scope} correspondence for expanded focus"
            )
        lookups.append(lookup)
    for a, b in pairs:
        left, right = lookups[0][a], lookups[1][b]
        if any(left[key] != right[key] for key in ("element", "assembly", "part")):
            raise ValueError("incompatible element or disorder identity")
        for key, (forward, reverse) in maps.items():
            if key == "molecule copy":
                i = (left["molecule_index"], left["copy_shift"])
                j = (right["molecule_index"], right["copy_shift"])
            else:
                i, j = left[key], right[key]
            if forward.setdefault(i, j) != j or reverse.setdefault(j, i) != i:
                raise ValueError(f"ambiguous {key} correspondence")


def paired_focus_plan(
    left, right, *, revisions, pairs, pair_scope="instance", **options
):
    """Fit two whole-cell views together using caller-supplied pairs.

    pair_scope="instance" requires whole copies to correspond bijectively.
    "source" maps each source site once and leaves copies unpaired.

    revisions is the ordered pair of structure fingerprints from focus_plan.
    Width and height in options are per panel. Both inputs use the same world
    axes. No alignment, chemistry inference or source transform is performed.
    """
    from mat_viewer.render.publication_assets import fit_camera_to_primitives

    if pair_scope not in ("instance", "source"):
        raise ValueError("pair_scope must be instance or source")
    if (
        not isinstance(pairs, (list, tuple))
        or not pairs
        or any(
            not isinstance(row, (list, tuple))
            or len(row) != 2
            or not all(isinstance(key, str) and key for key in row)
            for row in pairs
        )
    ):
        raise ValueError("expected nonempty pairs of semantic IDs")
    if not isinstance(revisions, (list, tuple)) or len(revisions) != 2:
        raise ValueError("expected two structure revisions")
    pairs = tuple(tuple(row) for row in pairs)
    plans, details = [], []
    for side, bundle in enumerate((left, right)):
        plan, info = focus_plan(
            bundle,
            [row[side] for row in pairs],
            scope="molecule" if pair_scope == "instance" else "source_site",
            **options,
        )
        if revisions[side] != info["structure_fingerprint"]:
            raise ValueError("stale structure revision")
        plans.append(plan)
        details.append(info)
    _validate_pairs(details, pairs, pair_scope)
    first, second = plans
    camera = fit_camera_to_primitives(
        first.camera,
        first.primitives + second.primitives,
        width=first.width,
        height=first.height,
    )
    panels = tuple(
        replace(
            p.viewports[0], semantic_id=name, camera=camera, rect=(i / 2, 0, 0.5, 1)
        )
        for i, (name, p) in enumerate(zip(("left", "right"), plans))
    )
    shared = {
        k: v
        for k, v in first.metadata.items()
        if k in ("scale", "shading", "requested_backend", "lighting", "representation")
    }
    shared.update(
        panels=[dict(p.metadata) for p in plans],
        revisions=list(revisions),
        pairs=pairs,
        pair_scope=pair_scope,
    )
    plan = replace(
        first,
        width=first.width * 2,
        viewports=panels,
        metadata=shared,
        warnings=first.warnings + second.warnings,
    )
    digest = plan.fingerprint()
    for panel, info in zip(panels, details):
        projection = rendering.projection_payload(replace(plan, viewports=(panel,)))
        projection["plan_sha256"] = digest
        anchors = info["anchors"]
        transform = CameraTransform(camera, *projection["viewport_size_px"])
        pixels = transform.project_world([a["world_A"] for a in anchors.values()])
        if not pixels.visible.all():
            raise ValueError("paired bounds exclude an atom centre")
        for anchor, xy in zip(anchors.values(), pixels.xy):
            anchor["xy_px"] = (xy + projection["viewport_offset_px"]).tolist()
        for key in ("camera", "px_per_angstrom", "image_size_px"):
            del info[key]
        info["projection"] = projection
    return plan, {
        "plan_sha256": digest,
        "pairs": pairs,
        "pair_scope": pair_scope,
        "panels": details,
    }
