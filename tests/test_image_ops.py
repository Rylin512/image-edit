from __future__ import annotations

import pytest
from PySide6.QtCore import QRect
from PySide6.QtGui import QColor, QImage

from app.core.image_ops import (
    adjust_brightness_contrast,
    crop_image,
    equalize,
    flip_horizontal,
    flip_vertical,
    histogram,
    invert_colors,
    resize_image,
    rotate_180,
    rotate_left,
    rotate_right,
    to_grayscale,
)


def make_marked_image() -> QImage:
    """A 3x2 image whose six pixels all have distinct colors."""
    image = QImage(3, 2, QImage.Format.Format_RGB32)
    colors = (
        ((0, 0), "#ff0000"),
        ((1, 0), "#00ff00"),
        ((2, 0), "#0000ff"),
        ((0, 1), "#ffff00"),
        ((1, 1), "#ff00ff"),
        ((2, 1), "#00ffff"),
    )
    for (x, y), color in colors:
        image.setPixelColor(x, y, QColor(color))
    return image


def rows(image: QImage) -> list[list[str]]:
    return [
        [image.pixelColor(x, y).name() for x in range(image.width())] for y in range(image.height())
    ]


def test_rotate_right_moves_the_top_row_to_the_right_column() -> None:
    result = rotate_right(make_marked_image())

    assert (result.width(), result.height()) == (2, 3)
    assert rows(result) == [
        ["#ffff00", "#ff0000"],
        ["#ff00ff", "#00ff00"],
        ["#00ffff", "#0000ff"],
    ]


def test_rotate_left_is_the_inverse_of_rotate_right() -> None:
    original = make_marked_image()
    assert rows(rotate_left(rotate_right(original))) == rows(original)

    result = rotate_left(original)
    assert (result.width(), result.height()) == (2, 3)
    assert rows(result) == [
        ["#0000ff", "#00ffff"],
        ["#00ff00", "#ff00ff"],
        ["#ff0000", "#ffff00"],
    ]


def test_rotate_180_turns_the_image_upside_down() -> None:
    result = rotate_180(make_marked_image())

    assert rows(result) == [
        ["#00ffff", "#ff00ff", "#ffff00"],
        ["#0000ff", "#00ff00", "#ff0000"],
    ]


def test_flip_horizontal_and_vertical_mirror_the_expected_axis() -> None:
    original = make_marked_image()

    assert rows(flip_horizontal(original)) == [
        ["#0000ff", "#00ff00", "#ff0000"],
        ["#00ffff", "#ff00ff", "#ffff00"],
    ]
    assert rows(flip_vertical(original)) == [
        ["#ffff00", "#ff00ff", "#00ffff"],
        ["#ff0000", "#00ff00", "#0000ff"],
    ]


def test_crop_clips_the_selection_to_the_image() -> None:
    result = crop_image(make_marked_image(), QRect(1, 0, 2, 3))

    assert (result.width(), result.height()) == (2, 2)
    assert rows(result) == [
        ["#00ff00", "#0000ff"],
        ["#ff00ff", "#00ffff"],
    ]
    clipped = crop_image(make_marked_image(), QRect(-4, -4, 5, 5))
    assert (clipped.width(), clipped.height()) == (1, 1)


def test_crop_rejects_an_empty_or_null_image() -> None:
    image = make_marked_image()
    with pytest.raises(ValueError):
        crop_image(image, QRect(20, 20, 5, 5))
    with pytest.raises(ValueError):
        crop_image(QImage(), QRect(0, 0, 1, 1))


def make_alpha_image() -> QImage:
    """A 2x2 half-transparent image, for checking alpha preservation."""
    image = QImage(2, 2, QImage.Format.Format_ARGB32)
    image.fill(QColor(200, 100, 50, 128))
    return image


def test_resize_scales_to_the_requested_size() -> None:
    result = resize_image(make_marked_image(), 6, 4)

    assert (result.width(), result.height()) == (6, 4)


def test_resize_same_size_returns_an_equal_copy() -> None:
    original = make_marked_image()
    result = resize_image(original, 3, 2)

    assert result is not original
    assert rows(result) == rows(original)


def test_resize_rejects_non_positive_sizes() -> None:
    with pytest.raises(ValueError):
        resize_image(make_marked_image(), 0, 2)


def test_grayscale_equalises_channels_and_keeps_alpha() -> None:
    color = to_grayscale(make_alpha_image()).pixelColor(0, 0)

    assert color.red() == color.green() == color.blue()
    assert color.alpha() == 128


def test_invert_flips_colours_and_keeps_alpha() -> None:
    color = invert_colors(make_alpha_image()).pixelColor(0, 0)

    assert color.getRgb() == (55, 155, 205, 128)


def test_brightness_moves_colours_towards_white_or_black() -> None:
    lighter = adjust_brightness_contrast(make_alpha_image(), 100, 0).pixelColor(0, 0)
    darker = adjust_brightness_contrast(make_alpha_image(), -100, 0).pixelColor(0, 0)

    assert lighter.getRgb() == (255, 255, 255, 128)
    assert darker.getRgb() == (0, 0, 0, 128)


def test_contrast_pushes_colours_away_from_mid_grey() -> None:
    image = QImage(2, 1, QImage.Format.Format_RGB32)
    image.setPixelColor(0, 0, QColor(180, 60, 128))
    image.setPixelColor(1, 0, QColor(128, 128, 128))

    result = adjust_brightness_contrast(image, 0, 50)

    assert result.pixelColor(0, 0).getRgb()[:3] == (206, 26, 128)
    assert result.pixelColor(1, 0).getRgb()[:3] == (128, 128, 128)


def test_zero_adjustment_returns_an_equal_copy() -> None:
    original = make_alpha_image()
    result = adjust_brightness_contrast(original, 0, 0)

    assert result is not original
    assert result.pixelColor(0, 0).getRgb() == original.pixelColor(0, 0).getRgb()


def test_histogram_counts_every_channel() -> None:
    image = QImage(2, 1, QImage.Format.Format_RGB32)
    image.setPixelColor(0, 0, QColor(255, 0, 0))
    image.setPixelColor(1, 0, QColor(0, 128, 255))

    red, green, blue = histogram(image)

    assert red[255] == 1 and red[0] == 1
    assert green[0] == 1 and green[128] == 1
    assert blue[255] == 1 and blue[0] == 1


def test_histogram_samples_large_images() -> None:
    image = QImage(1000, 10, QImage.Format.Format_RGB32)
    image.fill(QColor("#336699"))

    red, green, blue = histogram(image, sample_size=100)

    assert sum(red) == sum(green) == sum(blue) == 100


def test_equalize_stretches_a_narrow_range() -> None:
    image = QImage(2, 1, QImage.Format.Format_RGB32)
    image.setPixelColor(0, 0, QColor(40, 40, 40))
    image.setPixelColor(1, 0, QColor(60, 60, 60))

    result = equalize(image)

    assert result.pixelColor(0, 0).red() == 0
    assert result.pixelColor(1, 0).red() == 255


def test_equalize_leaves_a_flat_image_alone() -> None:
    image = QImage(4, 4, QImage.Format.Format_RGB32)
    image.fill(QColor(60, 60, 60))

    result = equalize(image)

    assert result.pixelColor(0, 0).getRgb() == (60, 60, 60, 255)


def test_equalize_keeps_neutral_greys_neutral() -> None:
    image = QImage(3, 1, QImage.Format.Format_RGB32)
    for index, level in enumerate((40, 90, 200)):
        image.setPixelColor(index, 0, QColor(level, level, level))

    result = equalize(image)

    for index in range(3):
        colour = result.pixelColor(index, 0)
        assert colour.red() == colour.green() == colour.blue()


def test_equalize_keeps_the_alpha_channel() -> None:
    image = QImage(2, 1, QImage.Format.Format_ARGB32)
    image.setPixelColor(0, 0, QColor(40, 40, 40, 128))
    image.setPixelColor(1, 0, QColor(60, 60, 60, 64))

    result = equalize(image)

    assert result.pixelColor(0, 0).alpha() == 128
    assert result.pixelColor(1, 0).alpha() == 64
