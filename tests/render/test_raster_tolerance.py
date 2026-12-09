"""Pixel tolerance keeps the ink box and still fails a real crop or shift."""

from __future__ import annotations

from io import BytesIO

from PIL import Image
import numpy as np

from _raster_golden import MAX_CHANNEL_DELTA, MAX_MISMATCH_FRACTION, rgba_problem


def _png(pixels: np.ndarray) -> bytes:
    image = Image.fromarray(pixels, mode="RGBA")
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def _frame() -> np.ndarray:
    pixels = np.full((32, 32, 4), 255, dtype=np.uint8)
    pixels[8:20, 10:22, 0] = 20
    pixels[8:20, 10:22, 1] = 40
    pixels[8:20, 10:22, 2] = 180
    pixels[8:20, 10:22, 3] = 255
    return pixels


def _decoded(pixels: np.ndarray) -> bytes:
    from _raster_golden import _rgba

    _size, rgba = _rgba(_png(pixels))
    return rgba


def test_identical_frames_pass_and_a_few_edge_levels_stay_inside_the_budget():
    original = _frame()
    assert rgba_problem(_decoded(original), _decoded(original), size=(32, 32)) is None
    noisy = original.copy()
    noisy[8, 10, 0] = 21
    noisy[19, 21, 2] = 181
    assert rgba_problem(_decoded(noisy), _decoded(original), size=(32, 32)) is None
    assert MAX_CHANNEL_DELTA == 2
    assert MAX_MISMATCH_FRACTION == 0.002


def test_a_shifted_drawing_fails_the_ink_box():
    original = _frame()
    shifted = np.full_like(original, 255)
    shifted[10:22, 12:24] = original[8:20, 10:22]
    problem = rgba_problem(_decoded(shifted), _decoded(original), size=(32, 32))
    assert problem is not None
    assert "ink box" in problem


def test_a_cropped_drawing_fails_the_ink_box():
    original = _frame()
    cropped = original.copy()
    cropped[8:12, :, :] = 255
    problem = rgba_problem(_decoded(cropped), _decoded(original), size=(32, 32))
    assert problem is not None
    assert "ink box" in problem


def test_a_recolor_past_the_channel_budget_fails():
    original = _frame()
    recolored = original.copy()
    recolored[8:20, 10:22, 0] = 80
    problem = rgba_problem(_decoded(recolored), _decoded(original), size=(32, 32))
    assert problem is not None
    assert "channel delta" in problem


def test_scattered_single_level_noise_past_the_fraction_fails():
    original = _frame()
    noisy = original.copy()
    # More than 0.2% of 32x32 is one pixel, so two touched pixels fail
    # only if they are outside the ink... touch eight background pixels.
    noisy[0, 0:8, 0] = 254
    problem = rgba_problem(_decoded(noisy), _decoded(original), size=(32, 32))
    assert problem is not None
    assert "fraction" in problem or "ink box" in problem
