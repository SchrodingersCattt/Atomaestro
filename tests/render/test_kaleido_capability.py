"""Kaleido is skipped only when the extra is absent, and exercised when it is not."""

from __future__ import annotations

import os

from _optional_capability import require_capability


def test_plotly_kaleido_capability_is_explicit():
    require_capability("plotly-export")
    from mat_viewer.render.export import plotly_static_export_available

    probe = os.environ.get("MATTERVIS_REQUIRE_KALEIDO_WRITE") == "1"
    available, reason = plotly_static_export_available(real_write_probe=probe)
    if probe:
        assert available, reason
        return
    assert available or reason
    assert reason is None or "not installed" not in reason.lower()
