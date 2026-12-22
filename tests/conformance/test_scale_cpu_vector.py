"""Physical-scale conformance: CPU vector SVG backend.

The shared checks and the ledger live in tests/conformance; see
docs/architecture/rendering-contract.md for the contract.
"""

from __future__ import annotations

import pytest

from tests.conformance.harness import matrix_params, recorder, run_check

BACKEND = "cpu_vector_svg"


@pytest.mark.parametrize(("case_id", "check"), matrix_params(BACKEND))
def test_physical_scale(case_id, check, request):
    run_check(BACKEND, case_id, check, recorder(request))
