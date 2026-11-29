from __future__ import annotations

import numpy as np
import pytest

from app.core import pixels


def gradient(height: int = 64, width: int = 96) -> np.ndarray:
    rgb = np.zeros((height, width, 3), dtype=np.float32)
    rgb[..., 0] = np.linspace(0.0, 1.0, width, dtype=np.float32)[None, :]
    rgb[..., 1] = np.linspace(0.0, 1.0, height, dtype=np.float32)[:, None]
    rgb[..., 2] = 0.5
    return rgb


def test_colour_operations_stay_in_range_and_keep_shape() -> None:
    rgb = gradient()

    for result in (
        pixels.grayscale(rgb),
        pixels.invert(rgb),
        pixels.adjust_colors(rgb, 20, -15, 30, 10),
        pixels.equalize(rgb),
    ):
        assert result.shape == rgb.shape
        assert result.dtype == np.float32
        assert float(result.min()) >= 0.0
        assert float(result.max()) <= 1.0


def test_mid_grey_is_fixed_by_brightness_contrast() -> None:
    rgb = np.full((2, 2, 3), 0.5, dtype=np.float32)

    result = pixels.brightness_contrast(rgb, 0, 50)

    assert np.allclose(result, 0.5)


def test_saturation_minus_100_matches_grayscale() -> None:
    rgb = gradient()

    assert np.allclose(pixels.saturation(rgb, -100), pixels.grayscale(rgb), atol=1e-5)


@pytest.mark.parametrize("operation", [pixels.box_blur, pixels.gaussian_blur, pixels.median_blur])
def test_filters_keep_a_flat_image_flat(operation) -> None:
    rgb = np.full((16, 20, 3), 0.3, dtype=np.float32)

    result = operation(rgb)

    assert np.allclose(result, 0.3, atol=1e-5)


def test_median_removes_a_single_speck() -> None:
    rgb = np.full((9, 9, 3), 0.3, dtype=np.float32)
    rgb[4, 4] = 1.0

    result = pixels.median_blur(rgb)

    assert np.allclose(result[4, 4], 0.3, atol=1e-5)


def test_geometry_operations_preserve_tones() -> None:
    rgb = gradient(32, 48)

    assert pixels.resize(rgb, 24, 16).shape == (16, 24, 3)
    assert pixels.rotate90(rgb, 1).shape == (48, 32, 3)
    assert np.allclose(pixels.rotate90(rgb, 4), rgb)
    assert np.allclose(
        pixels.flip(
            pixels.flip(rgb, horizontal=True, vertical=False),
            horizontal=True,
            vertical=False,
        ),
        rgb,
    )
    assert pixels.crop(rgb, 5, 4, 10, 8).shape == (8, 10, 3)


def test_mosaic_averages_blocks() -> None:
    rgb = gradient(40, 40)

    result = pixels.mosaic(rgb, 8, 8, 24, 24, 8)

    assert np.allclose(result[8:16, 8:16], result[8, 8])


def test_equalize_stretches_a_narrow_range() -> None:
    rgb = np.full((8, 8, 3), 0.2, dtype=np.float32)
    rgb[0, 0] = 0.8

    result = pixels.equalize(rgb)

    assert result[0, 0, 0] == pytest.approx(1.0, abs=1e-3)
    assert result[4, 4, 0] == pytest.approx(0.0, abs=1e-3)


def test_histogram_has_256_bins() -> None:
    red, green, blue = pixels.histogram_256(gradient())

    assert len(red) == len(green) == len(blue) == 256
    assert sum(red) > 0


def test_blend_overlay_respects_alpha() -> None:
    rgb = gradient(8, 8)
    overlay = np.zeros_like(rgb)
    overlay[..., 2] = 1.0
    alpha = np.zeros((8, 8), dtype=np.float32)
    alpha[0, 0] = 1.0

    result = pixels.blend_overlay(rgb, overlay, alpha)

    assert np.allclose(result[0, 0], [0.0, 0.0, 1.0], atol=1e-6)
    assert np.allclose(result[4, 4], rgb[4, 4])
