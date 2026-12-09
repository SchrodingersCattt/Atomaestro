"""Decoded-pixel checks for CPU PNG golden tests.

An exact RGBA hash still passes. When the hash differs, a committed
reference image may pass only if the ink bounding box is unchanged and
the channel drift stays inside the frame-sized budget below. A moved or
clipped drawing fails the box check before the channel budget is
consulted. Numeric and geometry assertions in the calling tests stay.
"""

from __future__ import annotations

from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path

from PIL import Image, features
import numpy as np

# Two channel levels of edge antialiasing, and at most 0.2% of the
# pixels. On a 96x96 frame that is 18 pixels. The ink box is exact.
MAX_CHANNEL_DELTA = 2
MAX_MISMATCH_FRACTION = 0.002


def _rgba(png: bytes) -> tuple[tuple[int, int], bytes]:
    with Image.open(BytesIO(png)) as image:
        rgba = image.convert("RGBA")
        return rgba.size, rgba.tobytes()


def ink_box(rgba: bytes, size: tuple[int, int]) -> tuple[int, int, int, int] | None:
    """Inclusive pixel box of non-background ink. None when the frame is blank."""

    width, height = size
    pixels = np.frombuffer(rgba, dtype=np.uint8).reshape(height, width, 4)
    ink = np.any(pixels[:, :, :3] < 250, axis=2)
    ys, xs = np.nonzero(ink)
    if xs.size == 0:
        return None
    return int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())


def rgba_problem(
    actual: bytes,
    reference: bytes,
    *,
    size: tuple[int, int],
    max_channel_delta: int = MAX_CHANNEL_DELTA,
    max_mismatch_fraction: float = MAX_MISMATCH_FRACTION,
) -> str | None:
    """Return why two decoded frames are not the same drawing, or None."""

    actual_box = ink_box(actual, size)
    reference_box = ink_box(reference, size)
    if actual_box != reference_box:
        return f"ink box {actual_box} != {reference_box}"
    left = np.frombuffer(actual, dtype=np.uint8).reshape(-1, 4)
    right = np.frombuffer(reference, dtype=np.uint8).reshape(-1, 4)
    delta = np.abs(left.astype(np.int16) - right.astype(np.int16))
    peak = int(delta.max()) if delta.size else 0
    if peak > max_channel_delta:
        return f"channel delta {peak} exceeds {max_channel_delta}"
    mismatched = int(np.any(delta > 0, axis=1).sum())
    fraction = mismatched / max(left.shape[0], 1)
    if fraction > max_mismatch_fraction:
        return f"mismatched fraction {fraction:.6f} exceeds {max_mismatch_fraction}"
    return None


def assert_decoded_png(
    request,
    name: str,
    png: bytes,
    *,
    size: tuple[int, int],
    sha256_rgba: str,
    reference_png: bytes | None = None,
) -> None:
    decoded_size, rgba = _rgba(png)
    result = {
        "size": list(decoded_size),
        "rgba_sha256": sha256(rgba).hexdigest(),
        "png_sha256": sha256(png).hexdigest(),
        "pillow_zlib": features.version_codec("zlib"),
        "ink_box": ink_box(rgba, decoded_size),
    }
    request.node.user_properties.append((name, json.dumps(result, sort_keys=True)))
    destination = os.environ.get("MATTERVIS_RASTER_EVIDENCE_DIR")
    if destination:
        folder = Path(destination)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{name}.png").write_bytes(png)
        (folder / f"{name}.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    assert result["size"] == list(size), name
    if result["rgba_sha256"] == sha256_rgba:
        return
    if reference_png is None:
        assert result["rgba_sha256"] == sha256_rgba, name
        return
    _reference_size, reference = _rgba(reference_png)
    problem = rgba_problem(rgba, reference, size=size)
    assert problem is None, (name, result["rgba_sha256"], sha256_rgba, problem)
