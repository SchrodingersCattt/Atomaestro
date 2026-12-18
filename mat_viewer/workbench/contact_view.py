"""Fit a source-linked contact in its reported lattice images, independent of packing display."""

from dataclasses import replace

import numpy as np

from ..agent import prepare_render
from ..config import element_color
from ..render.radius import rendered_atom_radius
from ..effects.errors import ValidationError
from ..render import RenderSpec, ViewSpec
from ..render.camera import CameraTransform
from ..render.contracts import CameraSpec, LinePrimitive, RenderPlan, TextPrimitive, ViewportPlan
from ..render.geometry import color_to_rgba, sphere_primitive
from ..render.isosurface_framing import fit_primitives


CONTACT_COLOR = "#007f78"
CONTACT_WIDTH_PX = 4.0
_PARTICIPANT_ROLES = {
    "hydrogen_bond": ("hydrogen", "acceptor"), "halogen_bond": ("halogen", "acceptor"),
    "pi_stacking": ("ring1", "ring2"),
}


def _interaction(crystal, contact, width, height):
    from ..operations.disorder import confirmed_disorder_sites

    sites = tuple(crystal.get_site_records())
    disordered = confirmed_disorder_sites(crystal)
    records = tuple(crystal.get_bond_records())
    by_id = {str(site.site_id): site for site in sites}
    by_molecule = {}
    for site in sites:
        by_molecule.setdefault(site.molecule_index, []).append(site)
    roles = contact["participants"]
    instances = {(p["molecule_index"], tuple(p["image"])) for p in roles.values()}
    atoms, bonds = [], []
    for molecule, image in sorted(instances):
        index = {}
        translation = np.asarray(image) @ crystal.lattice
        for site in by_molecule[molecule]:
            index[site.global_index] = len(atoms)
            atoms.append({"elem": site.symbol, "label": site.label, "_mck_atom_id": str(site.site_id),
                          "_source_index": site.global_index, "_image_shift": list(image),
                          "cart": np.asarray(site.cartesian_position_A) + translation,
                          "occ": site.occupancy, "is_disordered": str(site.site_id) in disordered})
        for bond in records:
            if bond.molecule_index != molecule:
                continue
            i, j = index[bond.left_global_index], index[bond.right_global_index]
            if np.allclose(atoms[j]["cart"] - atoms[i]["cart"], bond.vector_A, rtol=0, atol=1e-6):
                bonds.append({"i": i, "j": j, "role": str(bond.role), "distance": bond.distance_A})
    plan = prepare_render({"draw_atoms": atoms, "bonds": bonds}, view=ViewSpec(display="cluster"),
                          render_spec=RenderSpec(width=width, height=height, scale=1, show_cell=False,
                                                 sphere_detail=(8, 12)))
    endpoints = []
    for key in _PARTICIPANT_ROLES[contact["kind"]]:
        role = roles[key]
        labels = [str(by_id[i].label) for i in role["site_ids"]]
        label = labels[0] if len(labels) == 1 else "Ring " + ", ".join(labels)
        endpoints.append({"role": key, "label": label, "site_ids": role["site_ids"],
                          "image": role["image"], "position_A": role["position_A"]})
    return list(plan.primitives), endpoints, []


def _network(crystal, data, contact):
    network = data["networks"][contact["network_index"]]
    shells = {(s["molecule_index"], s["realization_index"]): s for s in network["shells"]}
    sites = {}
    for site in crystal.get_site_records():
        sites.setdefault(site.molecule_index, []).append(site)
    primitives, endpoints, shared = [], [], []
    for label, image in (("left", [0, 0, 0]), ("right", contact["right_image_shift"])):
        side = contact[label]
        shell = shells[side["molecule_index"], side["realization_index"]]
        pos = np.asarray(shell["center_position_A"]) + np.asarray(image) @ network["lattice_A"]
        members = sites[shell["molecule_index"]]
        endpoints.append({"role": label + " centre", "label": shell["species_id"], "image": image,
                          "site_ids": [str(s.site_id) for s in members], "position_A": pos.tolist()})
        elem = str(members[0].symbol) if len(members) == 1 else None
        primitives.append(sphere_primitive(label, pos, rendered_atom_radius(element=elem, representation="ball_stick") if elem else 0.46,
                                           element_color(elem) if elem else "#536882"))
    left = contact["left"]
    shell = shells[left["molecule_index"], left["realization_index"]]
    vertex_by_ref = {(v["molecule_index"], v["realization_index"], tuple(v["image_shift"])): v for v in shell["vertices"]}
    for i, ref in enumerate(contact["shared_vertices"]):
        vertex = vertex_by_ref[(ref["molecule_index"], ref["realization_index"], tuple(ref["image_shift"]))]
        pos = vertex["position_A"]
        members = sites[ref["molecule_index"]]
        elem = str(members[0].symbol) if len(members) == 1 else None
        primitives.append(sphere_primitive(f"vertex-{i}", pos, rendered_atom_radius(element=elem, representation="ball_stick") if elem else 0.39,
                                           element_color(elem) if elem else "#778696"))
        shared.append({"role": "shared vertex", "label": vertex["species_id"], "image": ref["image_shift"],
                       "site_ids": [str(s.site_id) for s in members], "position_A": pos})
        for j, side in enumerate(endpoints):
            primitives.append(LinePrimitive(f"shell-{i}-{j}", [[side["position_A"], pos]],
                                            rgba=color_to_rgba("#99a7af"), width_px=1.5))
    return primitives, endpoints, shared


def contact_plan(crystal, manifest, contact_id, width, height):
    data = manifest["data"]
    contact = next((row for row in data.get("contacts", []) if row["id"] == contact_id), None)
    segment = next((row for row in data.get("segments", []) if row["id"] == contact_id), None)
    if contact is None or segment is None:
        raise ValidationError("the requested contact is absent from this artifact")
    if contact.get("kind") in _PARTICIPANT_ROLES:
        primitives, endpoints, shared = _interaction(crystal, contact, width, height)
    elif manifest["capability"] == "polyhedron_network":
        primitives, endpoints, shared = _network(crystal, data, contact)
    else:
        raise ValidationError("the artifact does not describe a contact view")
    positions = np.asarray([segment["start_A"], segment["end_A"]], dtype=float)
    if not np.allclose(positions, [e["position_A"] for e in endpoints], atol=1e-6, rtol=0):
        raise ValidationError("the source images do not match the endpoints in the saved contact")
    primitives.append(LinePrimitive("scientific-contact", [positions], rgba=color_to_rgba(CONTACT_COLOR),
                                    width_px=CONTACT_WIDTH_PX, dash=(7, 4), depth_test=True))
    fit = fit_primitives(primitives, width=width, height=height)
    vector = positions[1] - positions[0]
    distance = float(np.linalg.norm(vector))
    if distance < 1e-8:
        raise ValidationError("a zero-length contact has no resolvable viewing direction")
    # Project the contact at full length and retain enough depth to show its
    # local molecular environment. End-on views otherwise conceal the link.
    axis = vector / distance
    direction = np.asarray(fit.position) - fit.target
    direction = direction - np.dot(direction, axis) * axis
    if np.linalg.norm(direction) < 1e-8:
        direction = np.cross(axis, np.eye(3)[np.argmin(np.abs(axis))])
    camera = CameraSpec.looking_along(direction, target=fit.target, up=axis,
                                      distance=float(np.linalg.norm(np.subtract(fit.position, fit.target))),
                                      ortho_scale=fit.ortho_scale * 1.16, near=fit.near, far=fit.far)
    # Put the endpoint axis horizontally across the image and keep labels
    # clear of the spheres. The recipe retains the unrounded world geometry.
    camera = replace(camera, up=tuple(np.cross(direction, axis)))
    # The panel is wider than it is tall. Fit the projected geometry in this
    # orientation so a boundary contact fills the panel instead of occupying
    # a small fraction of a cell-sized square.
    provisional = CameraTransform(camera, width, height)
    all_points = np.vstack([p.vertices if hasattr(p, "vertices") else p.segments.reshape(-1, 3)
                            for p in primitives])
    centered = all_points - camera.target
    horizontal = float(np.max(np.abs(centered @ provisional.right)))
    vertical = float(np.max(np.abs(centered @ provisional.up)))
    available_width = 0.88  # leave room for both endpoint labels
    available_height = 0.74
    scale = max(horizontal * height / (width * available_width), vertical / available_height, .1)
    camera = replace(camera, ortho_scale=scale)
    projection = CameraTransform(camera, width, height).project_world(positions)
    for i, item in enumerate(endpoints):
        label = item["label"].split(",")[0] if not item["role"].startswith("ring") else item["role"]
        primitives.append(TextPrimitive(f"role-{i}", tuple(item["position_A"]), label,
                                        size_pt=11., offset_px=(-3., -21.), depth_test=False))
    recipe = {"contact_id": contact_id, "kind": contact["kind"], "endpoints": endpoints, "shared": shared,
              "distance_A": distance, "endpoint_pixels": projection.xy.tolist(), "segment_color": CONTACT_COLOR,
              "viewport_pixels": [width, height], "input_fingerprint": manifest["inputs"][0]["fingerprint"]}
    plan = RenderPlan(width, height, (1., 1., 1., 1.), (ViewportPlan("contact", camera, tuple(primitives)),),
                      metadata={"scientific_contact": contact_id, "view_recipe": {
                          "display": "reported_molecular_images", "show_cell": False, "show_hydrogen": True,
                          "background": "#ffffff", "segment_color": CONTACT_COLOR, "segment_width_px": CONTACT_WIDTH_PX,
                          "dash_px": [7, 4], "local_geometry": recipe,
                      }})
    return plan, recipe
