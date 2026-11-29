from __future__ import annotations

from PySide6.QtCore import QRect
from PySide6.QtGui import QColor, QImage

from app.core import filters, image_ops
from app.core.pipeline import ImagePipeline


def sample_image(width: int = 24, height: int = 18) -> QImage:
    image = QImage(width, height, QImage.Format.Format_RGB32)
    for y in range(height):
        for x in range(width):
            image.setPixelColor(x, y, QColor((x * 11) % 256, (y * 13) % 256, (x * y) % 256))
    return image


def assert_same_pixels(first: QImage, second: QImage) -> None:
    assert first.size() == second.size()
    for y in range(first.height()):
        for x in range(first.width()):
            assert first.pixelColor(x, y).getRgb() == second.pixelColor(x, y).getRgb()


def test_headless_platform_keeps_the_software_pipeline(qapp) -> None:
    pipeline = ImagePipeline(prefer_gpu=True)

    assert not pipeline.gpu_available
    assert not pipeline.gpu_active


def test_requesting_gpu_again_reports_the_real_state(qapp) -> None:
    pipeline = ImagePipeline(prefer_gpu=True)

    assert pipeline.set_gpu_enabled(True) is False
    assert pipeline.set_gpu_enabled(False) is False


def test_software_pipeline_matches_the_direct_functions(qapp) -> None:
    pipeline = ImagePipeline(prefer_gpu=False)
    image = sample_image()

    assert pipeline.adjust_colors(image, 20, 10, 30, 20).pixelColor(3, 4).getRgb() == (
        image_ops.adjust_colors(image, 20, 10, 30, 20).pixelColor(3, 4).getRgb()
    )
    assert_same_pixels(pipeline.to_grayscale(image), image_ops.to_grayscale(image))
    assert_same_pixels(pipeline.invert_colors(image), image_ops.invert_colors(image))
    assert_same_pixels(pipeline.equalize(image), image_ops.equalize(image))
    assert_same_pixels(pipeline.box_blur(image), filters.box_blur(image))
    assert_same_pixels(pipeline.gaussian_blur(image), filters.gaussian_blur(image))
    assert_same_pixels(pipeline.median_blur(image), filters.median_blur(image))


def test_software_pipeline_keeps_transparency(qapp) -> None:
    pipeline = ImagePipeline(prefer_gpu=False)
    image = QImage(4, 1, QImage.Format.Format_ARGB32)
    image.setPixelColor(0, 0, QColor(200, 60, 60, 128))
    image.setPixelColor(1, 0, QColor(60, 120, 200, 64))

    result = pipeline.adjust_colors(image, 10, 0, 30, 0)

    assert result.pixelColor(0, 0).alpha() == 128
    assert result.pixelColor(1, 0).alpha() == 64


def test_software_pipeline_pixelates_like_the_direct_function(qapp) -> None:
    pipeline = ImagePipeline(prefer_gpu=False)
    image = sample_image(48, 32)
    rect = QRect(8, 6, 24, 18)

    assert_same_pixels(
        pipeline.pixelate_region(image, rect),
        image_ops.pixelate_region(image, rect),
    )
