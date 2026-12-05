"""Terminal entry point for structural operations.

The command delegates to the same EffectSession as the Python API, CLI,
and browser viewer. ``--repeat`` on the loader remains a display copy.
"""

from __future__ import annotations

from .loader_adapter import _load_bundle


def terminal_source(crystal, session=None, structure_id=None):
    from ..effects.session import EffectSession
    from ..workbench.service import import_file

    session = session or getattr(crystal, "_effect_session", None) or EffectSession()
    structure_id = structure_id or getattr(crystal, "_effect_structure_id", None) or getattr(crystal, "title", None) or "structure"
    metadata = getattr(crystal, "metadata", {})
    frame = str(metadata.get("scientific_frame", metadata.get("frame_index", 0)))
    if session.has(structure_id, frame):
        return session, session.current_ref(structure_id, frame)
    source = getattr(crystal, "scientific_source", None)
    if source is not None:
        ref = session.register(source, structure_id=structure_id, frame_ref=frame, viewer_name=structure_id,
                               properties=metadata.get("scientific_properties"),
                               provenance={"path": crystal.source_path, "source_sha256": metadata.get("source_sha256"),
                                           "source_format": metadata.get("input_format")})
    elif crystal.source_path:
        ref = import_file(session, crystal.source_path, structure_id=structure_id, frame_index=int(frame))
    else:
        raise ValueError("the active terminal structure has no scientific source")
    return session, ref


def execute_operate_command(crystal, args: list[str], *, session=None, structure_id: str | None = None):
    if not args or args[0].lower() in {"supercell", "repeat"}:
        raise ValueError("use 'operate build-supercell A B C'; display repeat is not a structural edit")
    operation = args[0].lower().replace("_", "-")
    if operation != "build-supercell":
        raise ValueError("the terminal currently commits 'operate build-supercell A B C'")
    if len(args) != 4:
        raise ValueError("operate build-supercell requires three positive integers")
    counts = tuple(int(value) for value in args[1:])
    source = getattr(crystal, "source_path", "") or ""
    session, ref = terminal_source(crystal, session, structure_id)
    result = session.operate(
        "build_supercell",
        {"a": counts[0], "b": counts[1], "c": counts[2]},
        structure_id=ref.id,
        expected_revision=ref.revision,
        frame_ref=ref.frame_ref,
    )
    committed = session.checkout(result.output_ref)
    from ..effects.materialize import loaded_crystal_from_crystal

    bundle = loaded_crystal_from_crystal(committed, name=result.viewer_name or ref.id, title=getattr(crystal, "title", None) or ref.id)
    updated = _load_bundle(
        bundle,
        path=source,
        input_format="cif",
        display_mode="unit_cell",
        frame_index=int(getattr(crystal, "metadata", {}).get("frame_index", 0)),
        transforms=None,
    )
    updated._effect_session = session
    updated._effect_structure_id = ref.id
    updated.metadata["scientific_frame"] = ref.frame_ref
    message = (
        f"committed build_supercell {counts[0]}x{counts[1]}x{counts[2]} "
        f"revision {result.output_ref.revision} sites {updated.n_atoms}"
    )
    return message, updated


__all__ = ["execute_operate_command"]
