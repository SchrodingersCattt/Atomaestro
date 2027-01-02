"""``mat-vis render --repeat`` for the general renderer.

The batch and asset renderers apply the repeat themselves. The general
renderer builds its plan from each frame's bundle, so this replaces the
bundle's scene with the repeated one and leaves the rest of the input (frame
indices, per-atom arrays, property manifest) untouched.
"""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace


def repeated_source(structure, args, view):
    """``structure`` with every frame repeated ``args.repeat`` times."""
    counts = tuple(int(v) for v in (getattr(args, "repeat", None) or (1, 1, 1)))
    if counts == (1, 1, 1):
        return structure
    from ..loader.core import build_bundle_scene
    from ..structure.inspect import scene_is_nonperiodic
    from ..transforms.pipeline import apply_one_transform
    from .representations import SPHERE_ONLY_REPRESENTATIONS

    if getattr(structure, "cube_data", None) is not None or structure.input_format == "cube":
        raise ValueError("--repeat is not supported for cube input")
    transform = {"kind": "repeat", "params": dict(zip("abc", counts))}
    frames = []
    for frame in structure.frames:
        bundle = frame.bundle
        if scene_is_nonperiodic(getattr(bundle, "scene", None)):
            raise ValueError("--repeat requires a periodic structure")
        scene = build_bundle_scene(
            bundle,
            display_mode=view.display,
            show_hydrogen=args.show_hydrogen,
            include_boundary_replicas=view.include_boundary_replicas,
            include_cross_boundary_bond_endpoints=(
                args.style not in SPHERE_ONLY_REPRESENTATIONS
            ),
        )
        scene = apply_one_transform(scene, transform, bundle=bundle)
        frames.append(
            replace(
                frame,
                bundle=SimpleNamespace(
                    scene=scene,
                    M=scene["M"],
                    cif_path=getattr(bundle, "cif_path", None),
                    source_sha256=getattr(bundle, "source_sha256", None),
                    molcrys_analysis=getattr(bundle, "molcrys_analysis", None),
                ),
            )
        )
    return replace(structure, frames=tuple(frames))
