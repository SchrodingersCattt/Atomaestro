"""Render symmetry-operation layers and the average site's occupancy projection."""

from colorsys import hsv_to_rgb

from ..agent import prepare_render
from ..render import RenderSpec, ViewSpec
from ..render.preview import encode_preview_raster


MAX_PREVIEW_SITES = 384
SPEC = RenderSpec(width=440, height=360, scale=1, show_cell=True)
VIEW = ViewSpec(display="unit_cell", include_boundary_replicas=False)


def ordered_preview(crystal, site_count):
    if site_count > MAX_PREVIEW_SITES:
        return [], None
    grouped = {}
    for index, molecule in enumerate(crystal.molecules):
        grouped.setdefault(molecule.info["forward_operation_index"], []).append(index)
    layers, groups = [], []
    for i, (operation, molecules) in enumerate(sorted(grouped.items())):
        rgb = hsv_to_rgb((0.52 + i * .61803398875) % 1, .73, .74)
        color = "#" + "".join(f"{round(255 * channel):02x}" for channel in rgb)
        layers.append({"operation_index": operation, "molecules": molecules, "color": color})
        groups.append({"id": f"symmetry-{operation}", "name": f"Operation {operation}", "color": color,
                       "selector": {"molecule_indices": molecules}})
    plan = prepare_render(crystal, view=VIEW, render_spec=SPEC, atom_groups=groups)
    return layers, encode_preview_raster(plan, backend="cpu", image_format="png")


def average_preview(model):
    from ase.geometry import find_mic
    import numpy as np

    if not model.average_sites or len(model.average_sites) > MAX_PREVIEW_SITES:
        return None
    cell = model.context.lattice
    centers = {alt.orbit_id: alt.center_fractional for alt in (*model.alternatives, *model.vacancies)}
    anchors = np.asarray([centers[site.orbit_id] for site in model.average_sites])
    positions = np.asarray([site.fractional for site in model.average_sites])
    relative, _ = find_mic((positions - anchors) @ cell, cell, pbc=True)
    atoms = [{"elem": site.symbol, "cart": (anchors[index] @ cell) + relative[index], "occ": site.occupancy,
              "is_disordered": True, "_source_index": index}
             for index, site in enumerate(model.average_sites)]
    plan = prepare_render({"M": cell, "pbc": [True] * 3, "draw_atoms": atoms, "bonds": []},
                          view=VIEW, render_spec=RenderSpec(width=440, height=360, scale=1, show_cell=False))
    return encode_preview_raster(plan, backend="cpu", image_format="png")
