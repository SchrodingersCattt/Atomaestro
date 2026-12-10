"""How the workbench shows the active preset file.

The status banner below the upload control names the preset by file name
only. The full filesystem path sits in a ``<details>`` block next to
**Save Preset** that starts closed, so a screenshot or screen share of the
normal workflow does not show local directory names. Only the display
changes: the preset file and how it is loaded and saved stay the same.
"""

from __future__ import annotations

import os
from typing import Optional

from dash import html

PRESET_FILE_DETAILS_ID = "preset-file-details"
PRESET_FILE_PATH_ID = "preset-file-path"


def preset_label(path: Optional[str]) -> str:
    """Return the file name that stands for ``path`` in the workbench."""
    if not path:
        return ""
    text = os.fspath(path)
    # Split on both separators so a Windows path is shortened on any host.
    name = text.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]
    return name or text


def preset_full_path(path: Optional[str]) -> str:
    """Return the absolute path shown only in the collapsed details block."""
    if not path:
        return ""
    return os.path.abspath(os.fspath(path))


def preset_file_details(path: Optional[str]) -> html.Details:
    """Build the closed block that carries the full preset path."""
    return html.Details(
        [
            html.Summary("Preset file location"),
            html.Code(
                preset_full_path(path),
                id=PRESET_FILE_PATH_ID,
                style={"wordBreak": "break-all"},
            ),
        ],
        id=PRESET_FILE_DETAILS_ID,
        open=False,
        style={"fontSize": "12px"},
    )
