"""Compatibility imports.

Native scientific members live in ``mat_viewer.effects.native_io`` so the
loader does not import the workbench. New code should import that module.
"""

from __future__ import annotations

from ..effects.native_io import native_bundle, native_bytes, native_file, read_native, read_structure_member

__all__ = [
    "native_bundle",
    "native_bytes",
    "native_file",
    "read_native",
    "read_structure_member",
]
