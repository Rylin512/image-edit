from __future__ import annotations

import pytest
from PySide6.QtGui import QColor, QImage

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
