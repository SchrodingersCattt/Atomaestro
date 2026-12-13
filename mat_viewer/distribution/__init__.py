"""Install layout for an Atomaestro wheel.

The checkout keeps writable ``.local`` state beside the repository. A
wheel does not: site-packages is read-only, and presets, uploads, and
scene files belong in the per-user data directory. The synthetic NaCl
example is package data so it can be opened without the git tree.
"""

from __future__ import annotations

from .dependencies import (
    PLATFORMDIRS_SPEC,
    PLOTLY_JS_PRIVATE_FIELDS,
    TESTED_PINS,
    UNSUPPORTED_COMBINATIONS,
)
from .examples import (
    BUNDLED_EXAMPLE_KEY,
    BUNDLED_EXAMPLE_TITLE,
    bundled_example_path,
)
from .paths import application_state_root, user_config_file, user_data_root

__all__ = [
    "BUNDLED_EXAMPLE_KEY",
    "BUNDLED_EXAMPLE_TITLE",
    "PLATFORMDIRS_SPEC",
    "PLOTLY_JS_PRIVATE_FIELDS",
    "TESTED_PINS",
    "UNSUPPORTED_COMBINATIONS",
    "application_state_root",
    "bundled_example_path",
    "user_config_file",
    "user_data_root",
]
