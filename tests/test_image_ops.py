from __future__ import annotations

import pytest
from PySide6.QtCore import QPointF, QRect
from PySide6.QtGui import QColor, QFontDatabase, QImage

from app.core.image_ops import (
    TextBox,
    adjust_brightness_contrast,
    adjust_colors,
    adjust_saturation,
    adjust_vibrance,
    auto_enhance,
    crop_image,
    draw_text_box,
    encoded_size,
    equalize,
    flip_horizontal,
    flip_vertical,
    histogram,
    invert_colors,
    pixelate_region,
    quality_for_target,
    resize_image,
    rotate_180,
    rotate_left,
    rotate_right,
    suggest_adjustment,
    text_box_size,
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


def make_colour_image() -> QImage:
    """Six colours with different saturation levels."""
    image = QImage(3, 2, QImage.Format.Format_RGB32)
    for index, colour in enumerate(
        ("#c83232", "#96b4dc", "#3c8c50", "#f0d2a0", "#808080", "#1e1e1e")
    ):
        image.setPixelColor(index % 3, index // 3, QColor(colour))
    return image


def test_saturation_matches_a_reference_blend() -> None:
    image = make_colour_image()
    grey = to_grayscale(image)

    for amount in (-100, -40, 40, 100):
        factor = max(0.0, 1.0 + amount / 100.0)
        result = adjust_saturation(image, amount)
        for y in range(image.height()):
            for x in range(image.width()):
                g = grey.pixelColor(x, y).getRgb()[0]
                for channel in range(3):
                    c = image.pixelColor(x, y).getRgb()[channel]
                    if factor < 1.0:
                        want = factor * c + (1.0 - factor) * g
                    else:
                        want = c + (factor - 1.0) * (c - g)
                    want = min(255, max(0, round(want)))
                    assert abs(result.pixelColor(x, y).getRgb()[channel] - want) <= 3


def test_saturation_keeps_neutral_greys_neutral() -> None:
    image = QImage(3, 1, QImage.Format.Format_RGB32)
    for index, level in enumerate((40, 128, 200)):
        image.setPixelColor(index, 0, QColor(level, level, level))

    result = adjust_saturation(image, 80)

    for index, level in enumerate((40, 128, 200)):
        colour = result.pixelColor(index, 0)
        assert abs(colour.red() - level) <= 1
        assert colour.red() == colour.green() == colour.blue()


def test_saturation_keeps_the_alpha_channel() -> None:
    image = QImage(2, 1, QImage.Format.Format_ARGB32)
    image.setPixelColor(0, 0, QColor(200, 60, 60, 128))
    image.setPixelColor(1, 0, QColor(60, 120, 200, 64))

    result = adjust_saturation(image, 50)

    assert result.pixelColor(0, 0).alpha() == 128
    assert result.pixelColor(1, 0).alpha() == 64


def channel_delta(first: QImage, second: QImage) -> int:
    before = first.pixelColor(0, 0).getRgb()[:3]
    after = second.pixelColor(0, 0).getRgb()[:3]
    return max(abs(a - b) for a, b in zip(before, after))


def test_vibrance_protects_already_saturated_colours() -> None:
    vivid = QImage(1, 1, QImage.Format.Format_RGB32)
    vivid.setPixelColor(0, 0, QColor(250, 30, 30))
    muted = QImage(1, 1, QImage.Format.Format_RGB32)
    muted.setPixelColor(0, 0, QColor(150, 120, 100))

    vivid_vibrance = channel_delta(vivid, adjust_vibrance(vivid, 60))
    vivid_saturation = channel_delta(vivid, adjust_saturation(vivid, 60))
    muted_vibrance = channel_delta(muted, adjust_vibrance(muted, 60))
    muted_saturation = channel_delta(muted, adjust_saturation(muted, 60))

    assert vivid_vibrance < vivid_saturation
    assert muted_vibrance >= muted_saturation - 4


def test_vibrance_leaves_neutral_greys_alone() -> None:
    image = QImage(1, 1, QImage.Format.Format_RGB32)
    image.setPixelColor(0, 0, QColor(128, 128, 128))

    result = adjust_vibrance(image, 80)

    assert channel_delta(image, result) <= 1


def test_adjust_colors_is_a_no_op_at_zero() -> None:
    image = make_colour_image()

    result = adjust_colors(image)

    assert result is not image
    assert result.pixelColor(0, 0).getRgb() == image.pixelColor(0, 0).getRgb()


def test_adjust_colors_with_only_brightness_matches_the_old_operation() -> None:
    image = make_colour_image()

    combined = adjust_colors(image, 20, -10, 0, 0)
    direct = adjust_brightness_contrast(image, 20, -10)

    for y in range(image.height()):
        for x in range(image.width()):
            assert combined.pixelColor(x, y).getRgb() == direct.pixelColor(x, y).getRgb()


def test_adjust_colors_keeps_the_alpha_channel() -> None:
    image = QImage(2, 1, QImage.Format.Format_ARGB32)
    image.setPixelColor(0, 0, QColor(200, 60, 60, 128))
    image.setPixelColor(1, 0, QColor(60, 120, 200, 64))

    result = adjust_colors(image, 10, 5, 30, 20)

    assert result.pixelColor(0, 0).alpha() == 128
    assert result.pixelColor(1, 0).alpha() == 64


# -- one-click enhance, mosaic, captions and size-targeted export ----------
def flat_colour_image(colour: str, size: int = 32) -> QImage:
    image = QImage(size, size, QImage.Format.Format_RGB32)
    image.fill(QColor(colour))
    return image


def gradient_photo(size: int = 96) -> QImage:
    image = QImage(size, size, QImage.Format.Format_RGB32)
    for y in range(size):
        for x in range(size):
            image.setPixelColor(x, y, QColor(x % 256, y % 256, (x + y) % 256))
    return image


def balanced_levels(size: int = 64) -> QImage:
    """Four grey levels: mid brightness, wide spread, no colour cast."""
    image = QImage(size, size, QImage.Format.Format_RGB32)
    levels = (40, 110, 150, 220)
    step = max(1, size // 4)
    for y in range(size):
        for x in range(size):
            value = levels[((x // step) + (y // step)) % 4]
            image.setPixelColor(x, y, QColor(value, value, value))
    return image


def noise_photo(size: int = 64) -> QImage:
    image = QImage(size, size, QImage.Format.Format_RGB32)
    state = 12345
    for y in range(size):
        for x in range(size):
            state = (1103515245 * state + 12345) & 0x7FFFFFFF
            value = (state >> 16) & 0xFF
            image.setPixelColor(x, y, QColor(value, (value * 7) & 0xFF, (value * 13) & 0xFF))
    return image


def test_suggest_adjustment_brightens_a_dark_photo() -> None:
    advice = suggest_adjustment(flat_colour_image("#101010"))

    assert advice.brightness > 0
    assert advice.contrast > 0
    assert advice.notes


def test_suggest_adjustment_leaves_a_balanced_photo_alone() -> None:
    advice = suggest_adjustment(balanced_levels())

    assert advice.is_empty
    assert advice.notes == ("明暗和色彩已经不错，不需要调整",)


def test_auto_enhance_makes_a_dark_photo_lighter() -> None:
    dark = flat_colour_image("#101010")

    brighter = auto_enhance(dark).pixelColor(0, 0)

    assert brighter.lightness() > dark.pixelColor(0, 0).lightness()


def test_auto_enhance_brightens_gently_instead_of_washing_out() -> None:
    dark = flat_colour_image("#404040")

    brighter = auto_enhance(dark).pixelColor(0, 0)

    # Bright enough to help, far from the blown-out result of the first version.
    assert dark.pixelColor(0, 0).lightness() < brighter.lightness() <= 135


def test_auto_enhance_never_brightens_an_already_bright_photo() -> None:
    bright = flat_colour_image("#e0e0e0")

    result = auto_enhance(bright).pixelColor(0, 0)

    assert result.lightness() < bright.pixelColor(0, 0).lightness()


def test_auto_enhance_does_not_add_clipping_to_highlights() -> None:
    image = QImage(100, 100, QImage.Format.Format_RGB32)
    image.fill(QColor(95, 95, 95))
    for y in range(2):
        for x in range(100):
            image.setPixelColor(x, y, QColor(255, 255, 255))

    result = auto_enhance(image)

    white = sum(
        1 for y in range(100) for x in range(100) if result.pixelColor(x, y).lightness() == 255
    )
    assert white / 10000 <= 0.025


def test_pixelate_region_collapses_detail_only_inside_the_rect() -> None:
    image = gradient_photo(64)
    before = len({image.pixel(x, y) for x in range(16) for y in range(16)})

    patched = pixelate_region(image, QRect(0, 0, 32, 32), block=16)

    after = len({patched.pixel(x, y) for x in range(16) for y in range(16)})
    assert after < before
    assert patched.pixel(50, 50) == image.pixel(50, 50)


def test_pixelate_region_rejects_an_empty_rect() -> None:
    with pytest.raises(ValueError):
        pixelate_region(gradient_photo(16), QRect(0, 0, 0, 0))


def test_draw_text_box_returns_a_same_sized_copy() -> None:
    """Runs without a font database, so the QPainter path stays covered."""
    image = QImage(240, 160, QImage.Format.Format_RGB32)
    image.fill(QColor("#ffffff"))
    box = TextBox("HELLO", QPointF(120.0, 80.0), font_size=32)

    result = draw_text_box(image, box)

    assert result.size() == image.size()
    assert result.pixelColor(0, 0) == QColor("#ffffff")


def test_draw_text_box_draws_pixels_near_the_centre() -> None:
    # The offscreen platform plugin on Windows exposes no font families, so the
    # glyph-level assertion can only run where fonts exist (the Linux CI job).
    if not QFontDatabase.families():
        pytest.skip("no font database in this platform plugin")
    image = QImage(240, 160, QImage.Format.Format_RGB32)
    image.fill(QColor("#ffffff"))
    box = TextBox("HELLO", QPointF(120.0, 80.0), font_size=32)

    result = draw_text_box(image, box)

    white = QColor("#ffffff").rgb()
    centre = [result.pixel(x, y) for x in range(40, 200) for y in range(40, 120)]
    assert any(pixel != white for pixel in centre)
    assert result.pixelColor(0, 0) == QColor("#ffffff")


def test_draw_text_box_without_text_is_a_no_op() -> None:
    image = gradient_photo(32)
    box = TextBox("   ", QPointF(16.0, 16.0))

    assert rows(draw_text_box(image, box)) == rows(image)


def test_text_box_size_grows_with_the_font_size() -> None:
    if not QFontDatabase.families():
        pytest.skip("no font database in this platform plugin")
    small = text_box_size(TextBox("HELLO", QPointF(), font_size=20))
    large = text_box_size(TextBox("HELLO", QPointF(), font_size=40))

    assert large.width() > small.width()
    assert large.height() > small.height()


def test_quality_for_target_lands_inside_the_budget() -> None:
    photo = gradient_photo(96)
    budget = encoded_size(photo, "jpg", 60)

    quality = quality_for_target(photo, budget)

    assert quality is not None
    assert encoded_size(photo, "jpg", quality) <= budget


def test_quality_for_target_gives_up_when_even_the_floor_is_too_big() -> None:
    assert quality_for_target(noise_photo(64), 200) is None
