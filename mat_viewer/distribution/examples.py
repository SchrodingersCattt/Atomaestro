"""Synthetic example shipped inside the wheel.

``scripts/data/DAP-4.cif`` stays a checkout catalog entry. It is not
package data. The wheel carries this small synthetic NaCl cell instead,
so a clean install can open an authorized example from any working
directory without writing into site-packages.
"""

from __future__ import annotations

import os
from importlib.resources import files
from pathlib import Path
import tempfile


BUNDLED_EXAMPLE_KEY = "synthetic-nacl"
BUNDLED_EXAMPLE_TITLE = "Synthetic NaCl"
BUNDLED_EXAMPLE_FILENAME = "synthetic_nacl.cif"


def bundled_example_path() -> str:
    """Filesystem path of the packaged example CIF.

    A wheel extracted on disk returns the file inside the distribution.
    That file is read-only. A zipped import materializes a copy in the
    user cache directory (``platformdirs.user_cache_dir``), not under
    site-packages. The copy goes to a unique temporary file first and is
    renamed into place, so concurrent callers never read a partial file.
    """

    resource = files("mat_viewer.distribution").joinpath("data", BUNDLED_EXAMPLE_FILENAME)
    location = Path(str(resource))
    if location.is_file():
        return str(location)
    from .paths import user_cache_root

    cache = user_cache_root() / BUNDLED_EXAMPLE_FILENAME
    payload = resource.read_bytes()
    if cache.is_file() and cache.read_bytes() == payload:
        return str(cache)
    cache.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(
        prefix=f".{cache.name}.", suffix=".tmp", dir=cache.parent
    )
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(payload)
        os.replace(temporary, cache)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise
    return str(cache)


def bundled_catalog_entry() -> dict[str, str] | None:
    path = bundled_example_path()
    if not os.path.isfile(path):
        return None
    return {"title": BUNDLED_EXAMPLE_TITLE, "cif_path": path}


def bundled_example_applies(root: str, *, explicit: bool) -> bool:
    """Include the packaged example for the default state root only.

    An explicit scratch ``root_dir`` (tests, a caller-owned directory)
    keeps the catalog it asked for. The default viewer root, and a call
    that does not pass a root, also see the packaged example.
    """

    if not explicit:
        return True
    from .paths import application_state_root, user_data_root

    try:
        resolved = os.path.realpath(root)
    except OSError:
        return False
    try:
        if resolved == os.path.realpath(application_state_root(migrate=False)):
            return True
    except OSError:
        return False
    try:
        return resolved == os.path.realpath(user_data_root())
    except (OSError, ImportError):
        return False


__all__ = [
    "BUNDLED_EXAMPLE_FILENAME",
    "BUNDLED_EXAMPLE_KEY",
    "BUNDLED_EXAMPLE_TITLE",
    "bundled_catalog_entry",
    "bundled_example_applies",
    "bundled_example_path",
]
