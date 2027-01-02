"""Scene context for the scientific panel, plus the process fingerprint on figures.

Panel, path, and figure assembly live in ``workbench.artifact_projection``.
This module supplies the Dash scene adapter and stamps downloads with the
fingerprint frozen for this process.
"""

from __future__ import annotations

import numpy as np

from ..effects.errors import RevisionConflict, ValidationError


# Fractional residual below which a drawn offset counts as a lattice vector.
_LATTICE_TOLERANCE = 1e-3


def _membership_state(state):
    """The scene state that lists every member of a displayed molecule.

    Hiding hydrogens or showing only minor disorder changes what is drawn,
    not which sites a molecule or PART is made of, so membership is read
    with hydrogens shown and the minor-only filter off. The display scope
    (mode, transforms) still decides which molecule instances exist.
    """
    options = [item for item in (state.get("display_options") or []) if item != "minor_only"]
    if "hydrogens" not in options:
        options.append("hydrogens")
    return dict(state, display_options=options)


def _display_image(atom):
    """Lattice translation from an atom's source site to where it is drawn.

    A compact formula unit records the translation of a whole molecule
    separately from the periodic image of a later display copy.
    """
    image = [0, 0, 0]
    for key in ("_formula_image_shift", "_image_shift"):
        shift = atom.get(key)
        if shift is not None:
            image = [total + int(value) for total, value in zip(image, shift)]
    return image


def _drawn_image(atom, sites, inverse):
    """Lattice translation measured from the source site to the drawn atom.

    Scientific sites are unwrapped by connectivity and the display may fold
    them back into the cell without recording it, so the geometry decides.
    The recorded shifts are kept only when the offset is not a lattice vector.
    """
    site = sites.get(atom.get("_source_index"))
    if site is not None and inverse is not None and atom.get("cart") is not None:
        offset = (np.asarray(atom["cart"], float) - np.asarray(site.cartesian, float)) @ inverse
        image = np.rint(offset)
        if np.abs(offset - image).max() < _LATTICE_TOLERANCE:
            return [int(value) for value in image]
    return _display_image(atom)


def _member_atom_targets(backend, state, targets, sites):
    """Yield ``(atom_target, parent_id)`` for each selected atom.

    A molecule or disorder PART target expands to the atoms whose loader
    membership names it (``atom_parent_targets``), each as the same atom
    target a single click on it would produce, including atoms the display
    currently hides. No molecule is re-derived here. Each atom's image is
    read from the displayed atom, which a picked target does not fully carry.
    """
    if not any(t.get("kind") in {"atom", "molecule", "part"} for t in targets):
        return
    from ..render.picking import atom_parent_targets
    from .backend_selection import _selection_target

    scene = backend.scene_for_state(_membership_state(state))
    fragments = scene.get("atom_fragment_labels") or []
    wanted = {str(t.get("id")) for t in targets if t.get("kind") in {"molecule", "part"}}
    members, images = {}, {}
    matrix = scene.get("M")
    inverse = None
    if matrix is not None and abs(np.linalg.det(np.asarray(matrix, float))) > 1e-9:
        inverse = np.linalg.inv(np.asarray(matrix, float))
    for index, atom in enumerate(scene.get("draw_atoms") or []):
        fragment = fragments[index] if index < len(fragments) else None
        picked = _selection_target(atom, index)
        picked["image_shift"] = _drawn_image(atom, sites, inverse)
        images[picked["id"]] = picked["image_shift"]
        for parent in atom_parent_targets(atom, fragment):
            if parent["id"] in wanted:
                members.setdefault(parent["id"], []).append(picked)
    for target in targets:
        if target.get("kind") == "atom":
            image = images.get(target.get("id"))
            yield (target if image is None else dict(target, image_shift=image)), None
        elif target.get("kind") in {"molecule", "part"}:
            for atom in members.get(str(target.get("id")), []):
                yield atom, str(target.get("id"))


def site_targets(backend, scene_id, site_ids, fingerprint):
    """Viewport atom targets for the drawn copies of report sites.

    ``fingerprint`` is the source the report was computed from; a different
    current source is refused. Nothing is modified. Sites with no drawn atom
    (hidden, or outside the display scope) are returned in ``missing_site_ids``.
    """
    from .backend_selection import _selection_target

    if scene_id not in backend.scene_store.scenes:
        raise KeyError(scene_id)
    snap = backend.effect_session().snapshot(backend.scientific_scene_ref(scene_id))
    if fingerprint != snap.fingerprint:
        raise RevisionConflict("the report was computed from a different source revision")
    if not isinstance(site_ids, list) or not all(isinstance(item, str) for item in site_ids):
        raise ValidationError("site_ids must be a list of source site IDs")
    indices = {site.site_id: site.global_index for site in snap.sites}
    unknown = sorted(set(site_ids).difference(indices))
    if unknown:
        raise ValidationError(f"unknown source site IDs: {unknown}")
    wanted = {indices[item] for item in site_ids}
    scene = backend.scene_for_state(backend.get_state(scene_id))
    targets, drawn = [], set()
    for index, atom in enumerate(scene.get("draw_atoms") or []):
        source = atom.get("_source_index")
        if source in wanted:
            targets.append(_selection_target(atom, index))
            drawn.add(source)
    return {"targets": targets,
            "missing_site_ids": [item for item in dict.fromkeys(site_ids) if indices[item] not in drawn]}


def scene_context(backend, scene_id, query="", offset=0, limit=80):
    """Expose revision-local pick identities, with paged options for large cells.

    ``selected`` lists source sites. A selected molecule or disorder PART is
    listed as all its member sites with their periodic images, hidden
    hydrogens included, tagged with the parent's ``parent_id``; a site
    selected twice is listed once.
    """
    if scene_id not in backend.scene_store.scenes:
        raise KeyError(scene_id)
    ref = backend.scientific_scene_ref(scene_id)
    session = backend.effect_session()
    snap = session.snapshot(ref)
    state = backend.get_state(scene_id)
    selected = []
    seen = set()
    by_index = {s.global_index: s for s in snap.sites}
    targets = (state.get("selection") or {}).get("targets", [])
    for target, parent_id in _member_atom_targets(backend, state, targets, by_index):
        index = target.get("source_index")
        if not isinstance(index, int) or index not in by_index:
            continue
        site = by_index[index]
        image = list(target.get("image_shift") or [0, 0, 0])
        if (site.site_id, tuple(image)) in seen:
            continue
        seen.add((site.site_id, tuple(image)))
        entry = {"site_id": site.site_id, "molecule_index": site.molecule_index, "image": image}
        if parent_id is not None:
            entry["parent_id"] = parent_id
        selected.append(entry)
    term = query.casefold()
    hits = [s for s in snap.sites if not term or term in
            f"{s.label} {s.site_id} {s.symbol} {s.molecule_index}".casefold()]
    if offset < 0 or not 1 <= limit <= 200:
        raise ValidationError("site options require a nonnegative offset and a limit from 1 to 200")
    return {
        "scene_id": scene_id, "label": state.get("scene_label") or ref.id, "ref": ref.to_dict(),
        "history": session.history_actions(ref),
        "fingerprint": snap.fingerprint, "artifact_id": state.get("scientific_artifact"),
        "selected": selected, "site_count": snap.n_sites, "matching_sites": len(hits),
        "sites": [{"site_id": s.site_id, "label": s.label, "symbol": s.symbol,
                   "molecule_index": s.molecule_index} for s in hits[offset:offset + limit]],
    }


def artifact_views(*args, viewer_build=None, **kwargs):
    from .build_info import build_sha
    from ..workbench.artifact_projection import artifact_views as project

    return project(*args, viewer_build=viewer_build or build_sha(), **kwargs)


def path_movie(*args, viewer_build=None, **kwargs):
    from .build_info import build_sha
    from ..workbench.artifact_projection import path_movie as project

    return project(*args, viewer_build=viewer_build or build_sha(), **kwargs)


def figure_package(manifest, recipe, files, viewer_build=None):
    from .build_info import build_sha
    from ..workbench.artifact_projection import figure_package as package

    return package(manifest, recipe, files, viewer_build=viewer_build or build_sha())
