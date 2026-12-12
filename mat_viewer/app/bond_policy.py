"""Apply global bond policy changes to already loaded backend bundles."""

from __future__ import annotations

from typing import Any


def reload_bond_policy(backend: Any, config: Any) -> None:
    """Rebuild every populated bundle from its canonical atom/cell payload.

    A config reload must update catalog, uploaded, and directly supplied
    structures alike.  Their cached MolCrysKit analysis owns the bond graph,
    so clearing scene caches alone leaves stale connectivity behind.
    """
    from ..loader.bundle_builder import build_loaded_crystal_from_atoms
    from ..structure.bonds import normalize_bond_thresholds, validate_bond_scale
    from ..structure.disorder_status import RESOLUTION_KEYS

    configured = config.mck_overrides
    bond_scale = configured.get("bond_scale")
    if bond_scale is not None:
        bond_scale = validate_bond_scale(bond_scale)
    configured_thresholds = configured.get("bond_thresholds")
    bond_thresholds = (
        normalize_bond_thresholds(configured_thresholds)
        if configured_thresholds
        else None
    )

    with backend._bundle_lock:
        selected = list(backend.bundles.items())
    built = []
    for name, bundle in selected:
        # Pending/placeholder bundles have no chemistry to rebuild. Their
        # derived caches still need clearing to avoid stale figures.
        if not getattr(bundle, "raw_atoms", None) or getattr(
            bundle, "M", None
        ) is None or getattr(bundle, "cell", None) is None:
            built.append((name, bundle, None))
            continue
        # Reuse parsed atoms instead of re-reading a CIF. The rebuild runs
        # outside the bundle lock; the commit below swaps it onto the same
        # object when that object is still the live bundle.
        rebuilt = build_loaded_crystal_from_atoms(
            name=bundle.name,
            source_path=bundle.cif_path,
            raw_atoms=bundle.raw_atoms,
            cell=bundle.cell,
            M=bundle.M,
            title=bundle.title,
            preset=backend.preset,
            source=bundle.source,
            bond_scale=bond_scale,
            bond_thresholds=bond_thresholds,
        )
        built.append((name, bundle, rebuilt))

    with backend._bundle_lock:
        for name, bundle, rebuilt in built:
            current = backend.bundles.get(name)
            if current is not bundle:
                continue
            if rebuilt is None:
                bundle.scene_cache.clear()
                bundle.fragment_table_cache.clear()
                getattr(bundle, "_transformed_scene_cache", {}).clear()
                continue
            # Preserve format-adapter payload while replacing all chemistry
            # and scene-derived fields in place for active scene references.
            old_values = dict(vars(bundle))
            bundle.__dict__.update(vars(rebuilt))
            for key in (
                "cube_data",
                "frame_info",
                "atom_arrays",
                "pymatgen_structure",
            ):
                if key in old_values and old_values[key] is not None:
                    bundle.__dict__[key] = old_values[key]
            for key, value in old_values.items():
                if key.startswith("_") and key not in bundle.__dict__:
                    bundle.__dict__[key] = value
            # The rebuild reuses the tagged atoms and does not re-run the
            # solver. Keep the load-time and Resolve records it would reset.
            for key in RESOLUTION_KEYS:
                payload = old_values.get(key)
                if payload:
                    bundle.__dict__[key] = payload
                    if isinstance(bundle.scene, dict):
                        bundle.scene[key] = dict(payload)
    backend._invalidate_figure_cache()
    scene_ids = []
    with backend._lock:
        for scene_id in list(getattr(backend.scene_store, "scenes", {}) or {}):
            key = str(scene_id)
            revisions = getattr(backend, "_render_revisions", None)
            if isinstance(revisions, dict):
                revisions[key] = int(revisions.get(key, 0) or 0) + 1
                backend.scene_store.patch_scene(
                    key, {"render_revision": revisions[key]}, save=False
                )
            active_id = str(getattr(backend.scene_store, "active_id", "") or "")
            snapshot = backend._state_snapshot(backend.scene_state(key), key)
            if active_id == key:
                backend.current_state = backend.scene_state(key)
                backend.pending_state = snapshot
            else:
                from .pending_queue import remember_pending

                # Keep a background scene in its own map. The unscoped slot is
                # the active scene's poll snapshot and must not be replaced.
                remember_pending(backend, snapshot, replace_slot=False)
            scene_ids.append(key)
        backend._bump_version()
    worker = getattr(backend, "_render_worker", None)
    if worker is not None:
        for scene_id in scene_ids:
            state = backend.get_state(scene_id)
            try:
                worker.request_figure_build(state, reason="bond-policy")
            except TypeError:
                worker.request_figure_build(state)


__all__ = ["reload_bond_policy"]
