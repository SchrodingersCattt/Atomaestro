"""Text overlay for the CPU raster: atom labels from the shared layout, other text by anchor."""

from __future__ import annotations

import numpy as np

from ..camera import CameraTransform
from ..contracts import RenderPlan, TextPrimitive, ViewportPlan
from .fragments import _DEPTH_EPSILON


def _draw_text(
    canvas: np.ndarray,
    plan: RenderPlan,
    depth_buffers: dict[str, np.ndarray],
    *,
    scale: int,
) -> None:
    from ..overlay.labels import atom_label_primitives, label_draws, label_font

    texts: list[tuple[ViewportPlan, TextPrimitive, tuple[float, float] | None]] = []
    for viewport in plan.viewports:
        draws = label_draws(plan, viewport) if atom_label_primitives(viewport) else None
        shared = {id(draw.primitive): draw.origin for draw in draws or ()}
        for primitive in viewport.primitives:
            if not isinstance(primitive, TextPrimitive):
                continue
            if draws is not None and primitive.metadata.get("kind") == "atom_label":
                if id(primitive) in shared:
                    texts.append((viewport, primitive, shared[id(primitive)]))
                continue  # hidden or dropped by the shared label layout
            texts.append((viewport, primitive, None))
    if not texts:
        return
    from PIL import Image, ImageDraw

    image = Image.fromarray(canvas)
    full_width, full_height = image.size
    for viewport, primitive, origin in sorted(texts, key=lambda item: item[1].semantic_id):
        left, top, right, bottom = _viewport_bounds(viewport, full_width, full_height)
        local_width = max(1, right - left)
        local_height = max(1, bottom - top)
        if origin is None:
            transform = CameraTransform(viewport.camera, local_width, local_height)
            projected = transform.project_world(np.asarray([primitive.position]))
            if not bool(projected.visible[0]):
                continue
            anchor = projected.xy[0]
            if not (0.0 <= anchor[0] < local_width and 0.0 <= anchor[1] < local_height):
                continue
            if primitive.depth_test:
                pixel_x, pixel_y = np.floor(anchor).astype(int)
                opaque_depth = depth_buffers[viewport.semantic_id][pixel_y, pixel_x]
                if opaque_depth < float(projected.depth[0]) - _DEPTH_EPSILON:
                    continue
            screen = anchor + np.asarray(primitive.offset_px) * scale
        else:
            screen = np.asarray(origin, dtype=float) * scale
        size_px = max(1, int(round(primitive.size_pt * scale * 96.0 / 72.0)))
        font = label_font(size_px)
        rgba = tuple(int(round(channel * 255.0)) for channel in primitive.rgba)
        label_layer = Image.new("RGBA", (local_width, local_height), (0, 0, 0, 0))
        draw = ImageDraw.Draw(label_layer)
        draw.text(tuple(screen), primitive.text, fill=rgba, font=font, anchor="ls")
        image.alpha_composite(label_layer, dest=(left, top))
    canvas[:] = np.asarray(image)


def _viewport_bounds(
    viewport: ViewportPlan,
    width: int,
    height: int,
) -> tuple[int, int, int, int]:
    x, y, viewport_width, viewport_height = viewport.rect
    return (
        int(round(x * width)),
        int(round(y * height)),
        int(round((x + viewport_width) * width)),
        int(round((y + viewport_height) * height)),
    )
