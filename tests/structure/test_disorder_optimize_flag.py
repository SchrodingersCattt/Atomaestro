"""Status and colour-spec checks survive ``python -O``."""

from __future__ import annotations

import subprocess
import sys
from textwrap import dedent


def test_disorder_status_and_color_spec_hold_under_optimize():
    script = dedent(
        """
        import sys

        from mat_viewer.properties import resolve_source_property_context
        from mat_viewer.structure.disorder_status import (
            FAILURE,
            require_disorder_status,
        )

        if require_disorder_status(FAILURE) != FAILURE:
            sys.exit(2)
        try:
            require_disorder_status("not-a-status")
        except ValueError:
            pass
        else:
            sys.exit(3)
        try:
            resolve_source_property_context(object(), None)
        except ValueError as exc:
            if "required" not in str(exc):
                sys.exit(4)
        else:
            sys.exit(5)
        sys.exit(0)
        """
    )
    completed = subprocess.run(
        [sys.executable, "-O", "-c", script],
        check=False,
        capture_output=True,
        text=True,
    )
    assert completed.returncode == 0, completed.stderr
