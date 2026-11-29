from __future__ import annotations

import random

import pytest
from PySide6.QtGui import QColor, QImage

from app.core.filters import box_blur, gaussian_blur, median_blur

RGB32 = QImage.Format.Format_RGB32


def noise_image(width: int = 12, height: int = 9) -> QImage:
    """Deterministic pseudo-random photo-ish image."""
    image = QImage(width, height, RGB32)
    rng = random.Random(7)
    for y in range(height):
        for x in range(width):
            image.setPixelColor(
                x, y, QColor(rng.randrange(256), rng.randrange(256), rng.randrange(256))
            )
    return image


def neighbour_colours(image: QImage, x: int, y: int) -> list[tuple[int, int, int]]:
    """The 3x3 neighbourhood with clamped (replicated) edges."""
    width, height = image.width(), image.height()
    colours = []
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            px = min(max(x + dx, 0), width - 1)
            py = min(max(y + dy, 0), height - 1)
            colours.append(image.pixelColor(px, py).getRgb()[:3])
    return colours


def test_box_blur_matches_a_reference_average() -> None:
    image = noise_image()
    result = box_blur(image)

    for y in range(image.height()):
        for x in range(image.width()):
            patch = neighbour_colours(image, x, y)
            got = result.pixelColor(x, y).getRgb()[:3]
            for channel in range(3):
                want = sum(colour[channel] for colour in patch) / 9
                assert abs(got[channel] - want) <= 2


def test_median_blur_matches_a_reference_median() -> None:
    image = noise_image()
    result = median_blur(image)

    assert result.size() == image.size()
    for y in range(image.height()):
        for x in range(image.width()):
            patch = neighbour_colours(image, x, y)
            want = [sorted(colour[channel] for colour in patch)[4] for channel in range(3)]
            assert result.pixelColor(x, y).getRgb()[:3] == tuple(want)


def test_median_blur_removes_salt_and_pepper() -> None:
    image = QImage(9, 9, RGB32)
    image.fill(QColor(80, 80, 80))
    image.setPixelColor(4, 4, QColor(255, 255, 255))
    image.setPixelColor(2, 6, QColor(0, 0, 0))

    result = median_blur(image)

    assert result.pixelColor(4, 4).getRgb()[:3] == (80, 80, 80)
    assert result.pixelColor(2, 6).getRgb()[:3] == (80, 80, 80)


@pytest.mark.parametrize("operation", [box_blur, gaussian_blur, median_blur])
def test_filters_keep_a_flat_image_flat(operation) -> None:
    image = QImage(24, 18, RGB32)
    image.fill(QColor(51, 102, 153))

    result = operation(image)

    assert result.size() == image.size()
    assert result.pixelColor(0, 0).getRgb()[:3] == (51, 102, 153)
    assert result.pixelColor(12, 9).getRgb()[:3] == (51, 102, 153)


@pytest.mark.parametrize("operation", [box_blur, gaussian_blur, median_blur])
def test_filters_keep_the_alpha_channel(operation) -> None:
    image = QImage(8, 8, QImage.Format.Format_ARGB32)
    image.fill(QColor(51, 102, 153, 128))

    result = operation(image)

    assert result.pixelColor(4, 4).alpha() == 128


def test_gaussian_spreads_an_impulse_and_stays_symmetric() -> None:
    image = QImage(11, 11, RGB32)
    image.fill(QColor(0, 0, 0))
    image.setPixelColor(5, 5, QColor(255, 255, 255))

    result = gaussian_blur(image)

    center = result.pixelColor(5, 5).red()
    assert 0 < center < 255
    assert result.pixelColor(4, 5).red() == result.pixelColor(6, 5).red()
    assert result.pixelColor(5, 4).red() == result.pixelColor(5, 6).red()
    assert result.pixelColor(0, 0).red() < center
