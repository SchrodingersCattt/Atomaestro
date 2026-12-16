"""Command-line integration for static and stateful terminal views."""

from __future__ import annotations

import argparse
import sys

from ..cli_lazy import add_session_arguments


def prepare_tui_renderer(args: argparse.Namespace):
    """Resolve ``--renderer`` once. A bad selection exits before drawing.

    The binding is cached on the CLI namespace so static, JSONL, and
    interactive startup share one episode choice.
    """
    cached = getattr(args, "_mattervis_renderer_binding", None)
    if cached is not None:
        return cached
    from .render_backend import RendererContractError, renderer_binding_from_cli

    try:
        binding = renderer_binding_from_cli(args)
    except RendererContractError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        sys.exit(2)
    args._mattervis_renderer_binding = binding
    return binding


def interactive_depth_options(args: argparse.Namespace) -> dict:
    """Depth options accepted by both the Textual app and semantic controller."""
    binding = prepare_tui_renderer(args)
    return {
        "columns_per_angstrom": getattr(args, "columns_per_angstrom", None),
        "show_depth": not getattr(args, "no_depth", False),
        "parallax": getattr(args, "parallax", False),
        "slice_axis": getattr(args, "slice_axis", "off"),
        "slice_index": getattr(args, "slice_index", 0),
        "slice_width": getattr(args, "slice_width", 1.0),
        "renderer": binding.backend,
        "renderer_options": binding.options,
        "bond_policy": binding.bond_policy,
    }


def run_session(
    args: argparse.Namespace,
    crystal,
    camera,
    *,
    label_mode: str,
    binding=None,
) -> bool:
    """Run the requested machine session and report whether it handled the CLI."""
    if args.session_format != "jsonl":
        return False
    from .session import TerminalSession, run_jsonl_session

    resolved = binding if binding is not None else prepare_tui_renderer(args)
    session = TerminalSession(
        crystal,
        camera=camera,
        width=args.width or 80,
        height=args.height or 24,
        mono=True if args.charset == "ascii7" else args.mono,
        charset=args.charset,
        show_bonds=not args.no_bonds,
        show_cell=not args.no_cell,
        label_mode=label_mode,
        show_minor=args.show_minor,
        show_hydrogen=bool(getattr(args, "hydrogen", True)),
        show_boundary=bool(getattr(args, "boundary", False)),
        display_level=getattr(args, "level", "auto"),
        parallax=getattr(args, "parallax", False),
        show_axes=getattr(args, "axes", True),
        show_depth=not getattr(args, "no_depth", False),
        slice_axis=getattr(args, "slice_axis", "off"),
        slice_index=getattr(args, "slice_index", 0),
        slice_width=getattr(args, "slice_width", 1.0),
        columns_per_angstrom=getattr(args, "columns_per_angstrom", None),
        binding=resolved,
    )
    run_jsonl_session(session)
    return True


def compose_static_frame(
    args: argparse.Namespace,
    crystal,
    camera,
    points,
    depth,
    *,
    label_mode: str,
    display_level: str = "auto",
    binding=None,
) -> str:
    """Render static output with the same charset choices as agent sessions."""
    from .projection import physical_viewport
    from .render_backend import _resolve_frame_size, render_picture

    resolved = binding if binding is not None else prepare_tui_renderer(args)
    columns = getattr(args, "columns_per_angstrom", None)
    width, height = _resolve_frame_size(args.width, args.height)
    viewport = physical_viewport(camera, width, height, columns) if columns is not None else None
    return render_picture(
        crystal,
        camera,
        points,
        depth,
        width=width,
        height=height,
        viewport=viewport,
        mono=True if args.charset == "ascii7" else args.mono,
        charset=args.charset,
        label_mode=label_mode,
        show_bonds=not args.no_bonds,
        show_cell=not args.no_cell,
        show_minor=args.show_minor,
        show_hydrogen=bool(getattr(args, "hydrogen", True)),
        show_boundary=bool(getattr(args, "boundary", False)),
        display_level=display_level,
        zoom=camera.viewport_zoom,
        show_axes=getattr(args, "axes", True),
        show_depth=not getattr(args, "no_depth", False),
        slice_axis=getattr(args, "slice_axis", "off"),
        slice_index=getattr(args, "slice_index", 0),
        slice_width=getattr(args, "slice_width", 1.0),
        backend=resolved.backend,
        backend_options=resolved.options,
        bond_policy=resolved.bond_policy,
    ).text


def render_static_output(
    args, crystal, camera, points, depth, *, label_mode: str, binding=None
) -> str:
    """Render one bounded static CLI response, including its short header."""
    if args.format == "structured":
        from .serializer import serialize_crystal

        return serialize_crystal(
            crystal,
            camera,
            points,
            show_minor=args.show_minor,
            display_level=getattr(args, "level", "auto"),
        )

    display_level = getattr(args, "level", "auto")
    frame = compose_static_frame(
        args,
        crystal,
        camera,
        points,
        depth,
        label_mode=label_mode,
        display_level=display_level,
        binding=binding,
    )
    from .observation import build_static_header

    header = build_static_header(
        crystal,
        camera,
        display_level=display_level,
        label_mode=label_mode,
        show_bonds=not args.no_bonds,
        show_cell=not args.no_cell,
        show_minor=args.show_minor,
        mono=True if args.charset == "ascii7" else args.mono,
        width=args.width or 80,
        height=args.height or 24,
    )
    return f"{header}\n{frame}"


__all__ = [
    "add_session_arguments",
    "compose_static_frame",
    "render_static_output",
    "run_session",
]
