"""Backends named in #427 that the suite cannot measure yet.

Each is listed in ``backends.BACKENDS`` with ``adapter=None`` and held by
a strict "no adapter yet" ledger entry: adding an adapter makes these
tests XPASS, which fails until the entry is removed and the backend gets
its real matrix.
"""

from __future__ import annotations

import pytest

from tests.conformance.backends import BACKENDS
from tests.conformance.harness import matrix_params, recorder, run_check

UNADAPTED = tuple(
    backend.backend_id for backend in BACKENDS if backend.adapter is None and backend.module is None
)


@pytest.mark.parametrize(
    ("backend", "case_id", "check"),
    [
        pytest.param(backend, *param.values, id=f"{backend}-{param.id}", marks=param.marks)
        for backend in UNADAPTED
        for param in matrix_params(backend)
    ],
)
def test_physical_scale(backend, case_id, check, request):
    run_check(backend, case_id, check, recorder(request))
