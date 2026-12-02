"""Compatibility imports.

Native scientific members live in ``mat_viewer.effects.native_io`` so the
loader can read them directly. Bundle assembly belongs to the loader.
"""

from __future__ import annotations

from ..effects.native_io import native_bytes, native_file, read_native, read_structure_member

def native_bundle(path, *, name, title=None, source="native"):
    from ..loader.bundle_builder import native_bundle as build
    return build(path, name=name, title=title, source=source)


__all__ = [
    "native_bundle",
    "native_bytes",
    "native_file",
    "read_native",
    "read_structure_member",
]
