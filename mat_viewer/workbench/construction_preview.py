"""Project archived native construction models using the display worker's style and camera."""

from collections import defaultdict
from colorsys import hsv_to_rgb
from dataclasses import asdict, replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from ..agent import prepare_render
from ..effects.errors import ValidationError
from ..effects.native_io import read_structure_member
from ..render import RenderSpec, ViewSpec


MAX_NATIVE_PREVIEW_SITES = 384
MAX_PREVIEW_EDGES = 256


def _check_native_size(count):
    if not 1 <= count <= MAX_NATIVE_PREVIEW_SITES:
        raise ValidationError(f"native previews require 1 to {MAX_NATIVE_PREVIEW_SITES} sites")


def plan_from_archive(artifacts, manifest):
    """Build the preview from immutable, checksum-verified companions."""
    data = manifest["data"]
    if manifest["status"] not in {"reported", "constructed"}:
        raise ValidationError("this construction has no native result")
    if manifest["kind"] == "PeriodicBundle":
        from molcrys_kit.io import read_periodic_bundle

        _check_native_size(data["atom_count"])
        with TemporaryDirectory() as directory:
            # Preserve the format suffix without resolving paths from the archive.
            structure = Path(directory) / ("structure" + Path(data["projection_member"]).suffix)
            sidecar = Path(directory) / "structure.json"
            structure.write_bytes(artifacts.member(manifest, data["projection_member"]))
            sidecar.write_bytes(artifacts.member(manifest, data["sidecar_member"]))
            atoms, metadata = read_periodic_bundle(structure, sidecar)
        return graph_plan(atoms, metadata), "Fragment graph in its construction cell"
    if manifest["kind"] == "StatisticalDisorderModel":
        from molcrys_kit.operations import read_statistical_disorder_companion

        _check_native_size(len(data["average_sites"]))
        cif = artifacts.member(manifest, data["projection_member"]).decode("utf-8")
        companion = json.loads(artifacts.member(manifest, data["sidecar_member"]))
        model = read_statistical_disorder_companion(companion, cif_text=cif)
        return average_plan(model), "Marginal atomic occupancies"
    if manifest["capability"] in {"construct_molecular_crystal", "select_ordered_realization"}:
        _check_native_size(data["site_count"])
        crystal, _ = read_structure_member(artifacts.member(manifest, manifest["structures"][0]["member"]))
        return ordered_plan(crystal, data["members"]), "Symmetry-related molecules by operation"
    raise ValidationError("this artifact has no native construction view")


def ordered_plan(crystal, members):
    operations = {}
    for index, member in enumerate(members):
        operations.setdefault(member["operation_index"], []).append(index)
    layers, groups = [], []
    for i, (operation, molecules) in enumerate(sorted(operations.items())):
        rgb = hsv_to_rgb((0.52 + i * .61803398875) % 1, .73, .74)
        color = "#" + "".join(f"{round(255 * channel):02x}" for channel in rgb)
        layers.append({"operation_index": operation, "molecules": molecules, "color": color})
        groups.append({"id": f"symmetry-{operation}", "name": f"Operation {operation}", "color": color,
                       "selector": {"molecule_indices": molecules}})
    return _native_plan(crystal, atom_groups=groups, symmetry_layers=layers)


def average_plan(model):
    from ase.geometry import find_mic

    cell = model.context.lattice
    centers = {alt.orbit_id: alt.center_fractional for alt in (*model.alternatives, *model.vacancies)}
    anchors = np.asarray([centers[site.orbit_id] for site in model.average_sites])
    positions = np.asarray([site.fractional for site in model.average_sites])
    relative, _ = find_mic((positions - anchors) @ cell, cell, pbc=True)
    atoms = [{"elem": site.symbol, "cart": (anchors[index] @ cell) + relative[index], "occ": site.occupancy,
              "is_disordered": True, "_source_index": index}
             for index, site in enumerate(model.average_sites)]
    return _native_plan({"M": cell, "pbc": [True] * 3, "draw_atoms": atoms, "bonds": []}, show_cell=False)


def _native_plan(source, *, show_cell=True, include_boundary_replicas=False, atom_groups=None, vector_overlays=None, **evidence):
    view = ViewSpec(display="unit_cell", include_boundary_replicas=include_boundary_replicas)
    style = RenderSpec(width=440, height=360, scale=1, show_cell=show_cell)
    plan = prepare_render(source, view=view, render_spec=style, atom_groups=atom_groups, vector_overlays=vector_overlays)
    recipe = {"view_spec": asdict(view), "render_spec": asdict(style), **evidence}
    return replace(plan, metadata={**plan.metadata, "view_recipe": recipe})


def graph_plan(atoms, metadata):
    xyz = np.asarray(atoms.positions)
    cell = atoms.cell.array
    parts = defaultdict(list)
    for point, chain, repeat in zip(xyz, atoms.arrays["chain_id"], atoms.arrays["repeat_id"]):
        parts[(int(chain), int(repeat))].append(point)
    centers = {item["instance_id"]: np.mean(parts[(item["chain_id"], item["repeat_id"])], axis=0)
               for item in metadata["instances"]}
    edges = metadata["periodic_graph"]["edges"]
    arrows = []
    for index, edge in enumerate(edges[:MAX_PREVIEW_EDGES]):
        start = centers[edge["left_node"]]
        end = centers[edge["right_node"]] + np.asarray(edge["right_image_shift"]) @ cell
        if not np.allclose(start, end):
            arrows.append({"id": f"edge:{index}", "origin": start.tolist(), "end": end.tolist(),
                           "color": "#c26228" if edge["closure"] else "#187577"})
    scene = {
        "M": cell, "pbc": list(atoms.pbc), "has_lattice": True, "bonds": [],
        "draw_atoms": [{"elem": atom.symbol, "cart": atom.position, "_source_index": atom.index,
                        "_mck_atom_id": str(atoms.arrays["atom_id"][atom.index])} for atom in atoms],
    }
    layers = [{"id": "fragment-graph", "magnitude_mode": "absolute", "viewport_policy": "include",
               "arrows": arrows}] if arrows else []
    return _native_plan(scene, include_boundary_replicas=True, vector_overlays=layers, shown_edges=len(arrows),
                        total_edges=len(edges), endpoints="fragment centroids")
