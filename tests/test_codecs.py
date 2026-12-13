from __future__ import annotations

import pytest
from PySide6.QtGui import QColor, QImage, QPainter

from app.core.codecs import (
    available_encoders,
    default_params,
    encode_image,
    encoder_for,
    format_filter,
    normalise_params,
)


def make_image(width: int = 96, height: int = 64) -> QImage:
    image = QImage(width, height, QImage.Format.Format_RGB32)
    for y in range(height):
        for x in range(width):
            image.setPixelColor(x, y, QColor((x * 3) % 256, (y * 5) % 256, (x + y) % 256))
    return image


def test_builtin_encoders_are_available() -> None:
    keys = {encoder.key for encoder in available_encoders()}

    assert {"jpeg", "webp", "png", "tiff", "bmp"} <= keys


def test_formats_without_alpha_composite_onto_white() -> None:
    """A cut-out stores the old background under its transparent pixels, so an
    encoder that drops the alpha channel showed it as a coloured fringe."""
    image = QImage(40, 40, QImage.Format.Format_ARGB32)
    image.fill(QColor(20, 80, 190, 0))
    painter = QPainter(image)
    painter.fillRect(12, 12, 16, 16, QColor(210, 40, 40))
    painter.end()

    for key in ("jpeg", "bmp"):
        spec = encoder_for(key)
        assert spec is not None and not spec.keeps_alpha
        mode = "lossy" if spec.mode("lossy") else "lossless"
        decoded = QImage.fromData(encode_image(image, spec, mode))
        # JPEG is lossy, so allow a rounding step away from pure white.
        red, green, blue = decoded.pixelColor(2, 2).getRgb()[:3]
        assert min(red, green, blue) >= 250


def test_png_keeps_the_transparency_of_a_cutout() -> None:
    image = QImage(40, 40, QImage.Format.Format_ARGB32)
    image.fill(QColor(20, 80, 190, 0))
    spec = encoder_for("png")
    assert spec is not None and spec.keeps_alpha

    decoded = QImage.fromData(encode_image(image, spec, "lossless"))

    assert decoded.hasAlphaChannel()
    assert decoded.pixelColor(2, 2).alpha() == 0


def test_jpeg_round_trips_and_quality_changes_the_size() -> None:
    spec = encoder_for("jpeg")
    assert spec is not None
    image = make_image()
    low_params = default_params(spec, "lossy") | {"quality": 20}
    high_params = default_params(spec, "lossy") | {"quality": 95}

    low = encode_image(image, spec, "lossy", low_params)
    high = encode_image(image, spec, "lossy", high_params)

    assert low[:2] == b"\xff\xd8"
    assert high[:2] == b"\xff\xd8"
    assert len(low) < len(high)
    decoded = QImage.fromData(high)
    assert not decoded.isNull()
    assert decoded.size() == image.size()


def test_png_is_lossless_and_round_trips() -> None:
    spec = encoder_for("png")
    assert spec is not None
    image = make_image(24, 16)
    params = default_params(spec, "lossless") | {"compression": 9}

    data = encode_image(image, spec, "lossless", params)

    assert data.startswith(b"\x89PNG\r\n\x1a\n")
    decoded = QImage.fromData(data)
    assert not decoded.isNull()
    assert decoded.size() == image.size()


def test_normalise_fills_defaults_and_clamps() -> None:
    spec = encoder_for("jpeg")
    assert spec is not None

    values = normalise_params(spec, "lossy", {"quality": 9999, "progressive": "yes"})

    assert values["quality"] == 100
    assert values["progressive"] is True
    assert "optimize" in values


def test_unknown_mode_is_rejected() -> None:
    spec = encoder_for("jpeg")
    assert spec is not None

    with pytest.raises(ValueError):
        encode_image(make_image(), spec, "lossless", {})


def test_empty_image_is_rejected() -> None:
    spec = encoder_for("png")
    assert spec is not None

    with pytest.raises(ValueError):
        encode_image(QImage(), spec, "lossless", {})


def test_format_filter_names_the_suffix() -> None:
    spec = encoder_for("jpeg")
    assert spec is not None
    assert format_filter(spec) == "JPEG 图片 (*.jpg)"


def test_pillow_webp_supports_lossless_when_installed() -> None:
    pytest.importorskip("PIL")
    spec = encoder_for("webp")
    assert spec is not None
    assert spec.backend == "pillow"
    assert spec.mode("lossless") is not None

    data = encode_image(make_image(32, 24), spec, "lossless", default_params(spec, "lossless"))

    assert data[8:12] == b"WEBP"
    decoded = QImage.fromData(data)
    assert not decoded.isNull()
