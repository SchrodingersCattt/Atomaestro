"""Physical-scale conformance: Plotly figures at the projected-primitive level.

Mesh3d traces are world-space geometry: the oracle projects the spheres
and cylinders their vertices stand for. Scatter3d markers and lines are
screen-space: their size in px is the drawn size at every zoom. plotly.js
rasterization itself is not measured here (no browser); see the ledger
entry for ``interactive_html``.
"""

from __future__ import annotations

import pytest

from _optional_capability import require_capability

require_capability("plotly")

from tests.conformance.harness import matrix_params, recorder, run_check  # noqa: E402

BACKENDS = ("plotly_plan", "plotly_legacy_mesh", "plotly_legacy_flat", "plotly_legacy_fast")


@pytest.mark.parametrize(
    ("backend", "case_id", "check"),
    [
        pytest.param(backend, *param.values, id=f"{backend}-{param.id}", marks=param.marks)
        for backend in BACKENDS
        for param in matrix_params(backend)
    ],
)
def test_physical_scale(backend, case_id, check, request):
    run_check(backend, case_id, check, recorder(request))
