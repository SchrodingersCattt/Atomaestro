"""Self-contained WebGL viewport for loaded structures and offline embedding."""

import json
from pathlib import Path

import numpy as np

from .. import disorder
from ..ortep.core import _atom_color
from ..ortep.flat_render import _orbit_payload
from ..style.atom_groups import tag_atoms_with_groups
from ..style.bond_groups import tag_bonds_with_groups
from .radius import DEFAULT_BOND_RADIUS_A, display_sphere_radius
from .ortep_policy import (
    OrtepPolicy,
    outline_projects_ellipsoid,
)
from .style.resolver import apply_scene_style_overrides

# World-space radii (Å) of the viewer's line-like tubes.
CELL_EDGE_RADIUS_A = 0.025
HULL_EDGE_RADIUS_A = 0.042


def _styled_records(scene, atoms, bonds, style):
    """Copies of ``atoms`` and ``bonds`` carrying their size overrides.

    Atom groups, bond groups and style overrides apply in the order the
    Plotly figure applies them. Only radii are read from the result.
    """
    if style.get("atom_groups"):
        atoms = tag_atoms_with_groups(
            atoms,
            list(style["atom_groups"]),
            fragment_labels=list(scene.get("atom_fragment_labels") or []),
        )
    if style.get("bond_groups"):
        bonds = tag_bonds_with_groups(bonds, list(style["bond_groups"]), atoms=atoms)
    styled = apply_scene_style_overrides(
        {**scene, "draw_atoms": atoms, "bonds": bonds}, style
    )
    return styled["draw_atoms"], styled["bonds"]


def viewport_model(backend, scene_id):
    state = backend.get_state(scene_id)
    scene = backend.scene_for_state(state)
    style = dict(backend.style_for_state(state, scene=scene))
    atoms = scene["draw_atoms"]
    bonds = [
        b
        for b in scene.get("bonds", [])
        if 0 <= b["i"] < len(atoms) and 0 <= b["j"] < len(atoms)
    ]
    style["show_hydrogen"] = True
    ellipsoids = state["style"] == "ortep"
    if ellipsoids:
        try:
            data = _orbit_payload(
                atoms,
                bonds,
                style,
                OrtepPolicy.from_style(style),
                outline_projects_ellipsoid(style),
            )
        except ValueError:
            # A site without ADPs refuses ORTEP. Draw this scene as balls
            # instead of failing the page that holds every open scene.
            ellipsoids = False
    if ellipsoids:
        links = data["links"]
    else:
        links = [
            [*map(float, b["start"]), *map(float, b["end"]), int(b["i"]), int(b["j"])]
            for b in bonds
        ]
    sized_atoms, sized_bonds = _styled_records(scene, atoms, bonds, style)
    bond_radius = float(style.get("bond_radius") or DEFAULT_BOND_RADIUS_A)
    # One link per kept bond, in order, in both branches above.
    links = [
        [
            *link[:8],
            disorder.bond_opacity(atoms[int(link[6])], atoms[int(link[7])], style),
            bond_radius * float(bond.get("_render_radius_scale", 1.0)),
        ]
        for link, bond in zip(links, sized_bonds, strict=True)
    ]
    sites = []
    for i, atom in enumerate(atoms):
        matrix = None
        if ellipsoids:
            a, b, c, d, e, f = data["sites"][i][3:9]
            values, vectors = np.linalg.eigh([[a, b, c], [b, d, e], [c, e, f]])
            matrix = (vectors * np.sqrt(values.clip(min=0))).T.flatten().tolist()
        sites.append(
            [
                *map(float, atom["cart"]),
                _atom_color(atom, style),
                str(atom.get("elem", "")),
                str(atom.get("label", "")),
                matrix,
                # Drawn sphere radius, from the rule every Python renderer uses.
                display_sphere_radius(sized_atoms[i], style),
                disorder.atom_opacity(atom, style),
            ]
        )
    opts = state.get("display_options", [])
    # Never run a cold shell analysis on a viewport request.
    edges = []
    if state.get("topology_enabled"):
        from .topology import _hull_edges

        topology = backend.topology_for_state_sync(state) or {}
        disabled = {
            spec["id"]
            for spec in state.get("polyhedron_specs", [])
            if not spec.get("enabled", True)
        }
        for result in topology.get("spec_results", []):
            if result.get("spec_id") in disabled:
                continue
            for overlay in result.get("overlays", []):
                if not overlay.get("visible", True):
                    continue
                coords = np.asarray(overlay.get("shell_coords", []), dtype=float)
                if len(coords) >= 4:
                    for i, j in _hull_edges(coords, overlay.get("hull") or {}):
                        edges.append([coords[i].tolist(), coords[j].tolist()])
    return dict(
        edges=edges,
        name=state.get("scene_label") or state["structure"],
        id=scene_id,
        atoms=sites,
        bonds=links,
        cell=np.asarray(scene["M"]).tolist() if scene.get("M") is not None else None,
        camera=backend.get_camera(scene_id),
        box="unit_cell_box" in opts,
        hydrogen="hydrogens" in opts,
        ellipsoids=ellipsoids,
        bond_radius=bond_radius,
        cell_radius=CELL_EDGE_RADIUS_A,
        edge_radius=HULL_EDGE_RADIUS_A,
    )


def webgl_html(models, active=None, *, full_html=True, workbench=False):
    """Return one offline document or an embeddable custom element with its runtime."""
    data = json.dumps(
        dict(scenes=models, active=active), allow_nan=False, separators=(",", ":")
    ).replace("<", "\\u003c")
    script = (
        Path(__file__)
        .with_name("assets")
        .joinpath("crystal_gl.js")
        .read_text(encoding="utf8")
    )
    flag = " workbench" if workbench else ""
    fragment = (
        f'<crystal-gl{flag}><script type="application/json">{data}</script></crystal-gl>'
        f"<script>{script}</script>"
    )
    if not full_html:
        return fragment
    return (
        '<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
        "<title>Atomaestro · Crystal viewer</title><style>body{margin:0}crystal-gl{height:100dvh}</style>"
        + fragment
    )


def install_viewport(app, backend):
    """Serve a lightweight entry page. The full Dash workbench remains addressable."""
    from flask import Response, request

    @app.server.before_request
    def viewport():
        if (
            request.path not in ("/", "/viewer.html")
            or "workbench" in request.args
            or request.method != "GET"
        ):
            return None
        models = [
            viewport_model(backend, item["id"]) for item in backend.scene_options()
        ]
        return Response(
            webgl_html(
                models, backend.active_scene_id(), workbench=request.path == "/"
            ),
            headers={"Cache-Control": "no-store"},
        )
