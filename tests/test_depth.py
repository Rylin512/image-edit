from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
from PySide6.QtCore import QPointF, QRect
from PySide6.QtGui import QColor, QImage, QImageReader

from app.core import depth, depth_io
from app.core.codecs import default_params, encode_image, encoder_for
from app.core.document import ImageDocument
from app.core.filters import box_blur
from app.core.image_ops import (
    TextBox,
    adjust_colors,
    crop_image,
    draw_text_box,
    invert_colors,
    resize_image,
    rotate_left,
)


def make_image(width: int = 8, height: int = 6) -> QImage:
    image = QImage(width, height, QImage.Format.Format_RGB32)
    image.fill(QColor(30, 60, 90))
    return image


def test_working_depth_promotes_and_round_trips() -> None:
    working = depth.to_working(make_image())

    assert working.format() == depth.WORKING_FORMAT
    assert depth.bit_depth(working) == 16
    rgb, alpha = depth.to_float(working)
    assert np.allclose(rgb[0, 0], [30 / 255, 60 / 255, 90 / 255], atol=1e-6)
    assert np.allclose(alpha, 1.0)


def test_alpha_survives_the_float_round_trip() -> None:
    image = QImage(4, 4, QImage.Format.Format_ARGB32)
    image.fill(QColor(10, 20, 30, 128))

    working = depth.to_working(image)
    assert depth.has_transparency(working)

    result = depth.from_float(*depth.to_float(working))
    assert result.pixelColor(1, 1).alpha() == 128


def test_operations_keep_the_16_bit_container() -> None:
    working = depth.to_working(make_image())

    inverted = invert_colors(working)
    assert inverted.format() == depth.WORKING_FORMAT
    assert inverted.pixelColor(0, 0).getRgb()[:3] == (225, 195, 165)

    adjusted = adjust_colors(working, 20, 10, 20, 10)
    assert adjusted.format() == depth.WORKING_FORMAT

    resized = resize_image(working, 16, 12)
    assert resized.format() == depth.WORKING_FORMAT
    assert (resized.width(), resized.height()) == (16, 12)

    rotated = rotate_left(working)
    assert rotated.format() == depth.WORKING_FORMAT
    assert (rotated.width(), rotated.height()) == (working.height(), working.width())

    cropped = crop_image(working, QRect(1, 1, 4, 3))
    assert cropped.format() == depth.WORKING_FORMAT
    assert (cropped.width(), cropped.height()) == (4, 3)


def test_deep_filters_keep_a_flat_area_flat() -> None:
    working = depth.to_working(make_image())

    result = box_blur(working, 1)

    assert result.format() == depth.WORKING_FORMAT
    assert result.pixelColor(4, 3).getRgb()[:3] == (30, 60, 90)


def test_text_box_bakes_into_the_16_bit_image() -> None:
    from PySide6.QtGui import QFontDatabase

    if not QFontDatabase.families():
        pytest.skip("no font database in this platform plugin")
    working = depth.to_working(make_image(120, 80))
    box = TextBox("HI", QPointF(60.0, 40.0), font_size=24)

    result = draw_text_box(working, box)

    assert result.format() == depth.WORKING_FORMAT
    assert result.size() == working.size()


def test_from_channels16_packs_rgba16() -> None:
    channels = np.array(
        [[[1000, 2000, 3000, 65535], [4000, 5000, 6000, 32768]]],
        dtype=np.uint16,
    )

    image = depth.from_channels16(channels)

    assert image.format() == depth.WORKING_FORMAT
    assert image.pixelColor(0, 0).getRgb() == (4, 8, 12, 255)
    assert image.pixelColor(1, 0).alpha() == 128


def test_gpu_16_bit_path_when_a_context_is_available() -> None:
    from app.core.gpu_pipeline import GpuPipeline

    gpu = GpuPipeline.create()
    if gpu is None:
        pytest.skip("no OpenGL context in this environment")
    working = depth.to_working(make_image())

    result = gpu.invert_colors(working)

    assert depth.is_deep(result)
    assert result.pixelColor(0, 0).getRgb()[:3] == (225, 195, 165)


def test_png16_keeps_bit_depth_in_the_header() -> None:
    working = depth.to_working(make_image())

    data = depth_io.encode_png16(working)

    assert data.startswith(b"\x89PNG\r\n\x1a\n")
    assert data[24] == 16
    decoded = QImage.fromData(data)
    assert not decoded.isNull()
    assert decoded.size() == working.size()
    assert decoded.pixelColor(0, 0).getRgb()[:3] == (30, 60, 90)


def test_tiff16_reads_back_through_qt() -> None:
    working = depth.to_working(make_image())

    data = depth_io.encode_tiff16(working)

    assert data.startswith(b"II")
    decoded = QImage.fromData(data)
    assert not decoded.isNull()
    assert decoded.size() == working.size()
    assert decoded.pixelColor(0, 0).getRgb()[:3] == (30, 60, 90)


def test_document_promotes_on_load_and_saves_16_bit_png(
    sample_image_path: Path, tmp_path: Path
) -> None:
    document = ImageDocument()
    assert document.load(sample_image_path)
    assert document.bit_depth == 16

    target = tmp_path / "deep.png"
    assert document.save(target)

    data = target.read_bytes()
    assert data[24] == 16
    reader = QImageReader(str(target))
    assert reader.canRead()
    assert reader.read().size() == document.image.size()


def test_compression_png_can_choose_the_bit_depth() -> None:
    spec = encoder_for("png")
    assert spec is not None
    image = make_image(12, 9)
    params = default_params(spec, "lossless") | {"depth": "16"}

    data16 = encode_image(image, spec, "lossless", params)
    params["depth"] = "8"
    data8 = encode_image(image, spec, "lossless", params)

    assert data16[24] == 16
    assert data8[24] == 8
