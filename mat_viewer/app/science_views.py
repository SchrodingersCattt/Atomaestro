"""Scene context for the scientific panel, plus the process fingerprint on figures.

Panel, path, and figure assembly live in ``workbench.artifact_projection``.
This module supplies the Dash scene adapter and stamps downloads with the
fingerprint frozen for this process.
"""

from __future__ import annotations

from ..effects.errors import ValidationError


def scene_context(backend, scene_id, query="", offset=0, limit=80):
    """Expose revision-local pick identities, with paged options for large cells."""
    if scene_id not in backend.scene_store.scenes:
        raise KeyError(scene_id)
    ref = backend.scientific_scene_ref(scene_id)
    session = backend.effect_session()
    snap = session.snapshot(ref)
    state = backend.get_state(scene_id)
    selected = []
    by_index = {s.global_index: s for s in snap.sites}
    for target in (state.get("selection") or {}).get("targets", []):
        index = target.get("source_index")
        if target.get("kind") != "atom" or not isinstance(index, int) or index not in by_index:
            continue
        site = by_index[index]
        selected.append({"site_id": site.site_id, "molecule_index": site.molecule_index,
                         "image": target.get("image_shift") or [0, 0, 0]})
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
