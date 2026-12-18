"""Physical-scale conformance: the WebGPU backend.

``gpu_packets`` checks what the GPU backend is asked to draw (analytic
sphere and cylinder packets in A, cell line packets) and runs everywhere.
``gpu_raster`` measures real pixels and needs a graphics adapter; a host
without one skips it, as the other GPU device tests do.
"""

from __future__ import annotations

import pytest

from tests.conformance.harness import matrix_params, run_check


@pytest.mark.parametrize(("case_id", "check"), matrix_params("gpu_packets"))
def test_packets_physical_scale(case_id, check, record_property):
    run_check("gpu_packets", case_id, check, record_property)


@pytest.fixture(scope="module")
def gpu_adapter():
    from mat_viewer.render import gpu

    probe = gpu.probe()
    if not probe.available:
        pytest.skip("no wgpu adapter for the GPU pixel conformance checks")
    return probe


@pytest.mark.parametrize(("case_id", "check"), matrix_params("gpu_raster"))
def test_raster_physical_scale(case_id, check, record_property, gpu_adapter):
    run_check("gpu_raster", case_id, check, record_property)
