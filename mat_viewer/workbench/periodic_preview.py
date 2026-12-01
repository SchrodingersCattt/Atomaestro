"""Display a native fragment graph at its signed lattice images without bond perception."""

from __future__ import annotations

from collections import defaultdict

import numpy as np

from .periodic_bundles import MAX_PREVIEW_ATOMS, MAX_PREVIEW_EDGES


def graph_projection(atoms, metadata):
    from ..agent import prepare_render
    from ..render import RenderSpec
    from ..render.preview import encode_preview_raster

    xyz = np.asarray(atoms.positions)
    cell = atoms.cell.array
    parts = defaultdict(list)
    for point, chain, repeat in zip(xyz, atoms.arrays["chain_id"], atoms.arrays["repeat_id"]):
        parts[(int(chain), int(repeat))].append(point)
    centers, chains = {}, {}
    for item in metadata["instances"]:
        node = item["instance_id"]
        centers[node] = np.mean(parts[(item["chain_id"], item["repeat_id"])], axis=0)
        chains[node] = item["chain_id"]
    segments = []
    for index, edge in enumerate(metadata["periodic_graph"]["edges"][:MAX_PREVIEW_EDGES]):
        left, right = edge["left_node"], edge["right_node"]
        end = centers[right] + np.asarray(edge["right_image_shift"]) @ cell
        segments.append({"id": f"edge:{index}", "kind": "closure" if edge["closure"] else "periodic_edge",
                         "chain_id": chains[left], "left_node": left, "right_node": right,
                         "right_image_shift": edge["right_image_shift"], "start_A": centers[left].tolist(),
                         "end_A": end.tolist()})
    if len(atoms) > MAX_PREVIEW_ATOMS:
        return segments, None
    scene = {
        "M": cell, "pbc": list(atoms.pbc), "has_lattice": True, "bonds": [],
        "draw_atoms": [{"elem": atom.symbol, "cart": atom.position, "_source_index": atom.index,
                        "_mck_atom_id": str(atoms.arrays["atom_id"][atom.index])} for atom in atoms],
    }
    arrows = [{"id": seg["id"], "origin": seg["start_A"], "end": seg["end_A"],
               "color": "#c26228" if seg["kind"] == "closure" else "#187577"}
              for seg in segments if not np.allclose(seg["start_A"], seg["end_A"])]
    layers = [{"id": "fragment-graph", "magnitude_mode": "absolute", "viewport_policy": "include",
               "arrows": arrows}] if arrows else []
    plan = prepare_render(scene, view={"display": "unit_cell"}, render_spec=RenderSpec(
        representation="ball_stick", width=440, height=360, scale=1, show_cell=True),
        vector_overlays=layers)
    return segments, encode_preview_raster(plan, backend="cpu", image_format="png")
