"""Read-only, same-camera previews for the disorder candidate browser."""

from __future__ import annotations

from base64 import b64encode

from ..agent import prepare_render
from ..effects.refs import StructureRef
from ..render import RenderSpec, ViewSpec
from ..render.preview import encode_preview_raster
from ..render.preview_request import camera_payload


# The inline comparison can be enlarged. Both panels use these exact pixel
# dimensions as well as the same world-space camera and unit-cell convention.
_PANEL_SPEC = RenderSpec(width=420, height=420, scale=1, show_cell=False)
_CELL_VIEW = ViewSpec(display="unit_cell")


def candidate_pair(session, result, reference, selected, cancelled):
    """Draw a pair from the sealed generation; fit once to its parent sites."""
    by_id = {row["candidate_id"]: row for row in result["candidates"]}
    if selected not in by_id or (reference != "source" and reference not in by_id):
        raise ValueError("Choose candidates from this generation.")
    ref = StructureRef(**result["input"])
    source = prepare_render(
        session.checkout(ref), view=_CELL_VIEW, render_spec=_PANEL_SPEC
    )
    camera = source.camera
    panels = []
    for member in (reference, selected):
        if cancelled():
            return {}
        if member == "source":
            plan, label, fingerprint = (
                source,
                f"Source · revision {ref.revision}",
                result["input_fingerprint"],
            )
        else:
            row = by_id[member]
            plan = prepare_render(
                session.checkout_candidate(member),
                view=_CELL_VIEW,
                render_spec=_PANEL_SPEC,
                camera=camera,
            )
            label, fingerprint = row["label"], row["fingerprint"]
        png = encode_preview_raster(plan, backend="cpu", image_format="png")
        panels.append(
            {
                "label": label,
                "fingerprint": fingerprint,
                "camera": camera_payload(plan),
                "src": "data:image/png;base64," + b64encode(png).decode("ascii"),
            }
        )
    return {"panels": panels}
