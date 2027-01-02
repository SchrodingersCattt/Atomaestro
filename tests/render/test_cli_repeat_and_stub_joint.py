"""``--repeat`` in the general renderer and the joint of two-colour stubs."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from mat_viewer.cli import main
from mat_viewer.render.contracts import CameraSpec
from mat_viewer.render.periodic_fade import OutwardStub
from mat_viewer.render.periodic_fade_style import ResolvedStubStyle, _ramped_stub_cylinders

NACL = Path(__file__).parents[1] / "fixtures" / "structures" / "synthetic_nacl.cif"


# Apple Accelerate raises spurious matmul floating-point flags on finite input.
@pytest.mark.filterwarnings("ignore:.*encountered in matmul:RuntimeWarning")
def test_general_renderer_applies_repeat(tmp_path, capsys):
    targets = []
    for counts in ((1, 1, 1), (4, 1, 1)):
        main(
            [
                "render", str(NACL), "-o", str(tmp_path / f"{counts[0]}.png"),
                "--renderer", "general", "--repeat", *map(str, counts),
                "--orthogonal", "--view-direction", "0", "0", "1",
                "--width", "320", "--height", "160", "--json",
            ]
        )
        targets.append(json.loads(capsys.readouterr().out)["camera"]["target"])
    # a = 5.64 A: the block centre moves from a/2 to 2a along a only.
    np.testing.assert_allclose(targets[0], [2.82, 2.82, 2.82], atol=0.1)
    np.testing.assert_allclose(targets[1], [11.28, 2.82, 2.82], atol=0.1)


def test_two_colour_stub_joint_is_composited_once():
    from mat_viewer.render.contracts import RenderPlan, ViewportPlan
    from mat_viewer.render.cpu.raster import render_rgba

    stub = OutwardStub((-2.0, 0.0, 0.0), (2.0, 0.0, 0.0), 0, 0, 0, (0, 0, 0), (1, 0, 0))
    # Two nearly equal colours force the split; a constant ramp isolates overlap.
    style = ResolvedStubStyle("#808080", "#818181", 0.5, 0.5, False)
    primitives = _ramped_stub_cylinders("s", stub, style, 1.0, sides=12, metadata={})
    camera = CameraSpec.looking_along((0, 0, 1), target=(0, 0, 0), ortho_scale=3.0)
    plan = RenderPlan(
        width=120,
        height=120,
        background=(1.0, 1.0, 1.0, 1.0),
        viewports=(ViewportPlan("main", camera, tuple(primitives)),),
    )
    row = render_rgba(plan).astype(int)[60, 30:91, 0]
    assert np.ptp(row) <= 2, row.tolist()
