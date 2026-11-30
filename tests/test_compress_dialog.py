from __future__ import annotations

from PySide6.QtGui import QColor, QImage

from app.ui.compress_dialog import CompressDialog


def make_image() -> QImage:
    image = QImage(40, 30, QImage.Format.Format_RGB32)
    image.fill(QColor("#336699"))
    return image


def test_dialog_lists_the_available_encoders(qapp) -> None:
    dialog = CompressDialog(make_image())

    assert dialog._format.count() >= 1
    assert dialog.current_encoder() is not None
    assert dialog.current_mode()
    assert dialog.keep_exif()


def test_estimate_is_a_real_encode(qapp) -> None:
    dialog = CompressDialog(make_image(), original_size=100_000)

    dialog._update_estimate()

    assert "预计大小" in dialog._estimate.text()
    assert "原文件" in dialog._estimate.text()


def test_choosing_png_shows_lossless_compression_level(qapp) -> None:
    dialog = CompressDialog(make_image())
    index = dialog._format.findData("png")
    assert index >= 0

    dialog._format.setCurrentIndex(index)

    assert dialog.current_mode() == "lossless"
    assert "compression" in dialog.current_params()


def test_choosing_jpeg_shows_the_quality_parameter(qapp) -> None:
    dialog = CompressDialog(make_image())
    index = dialog._format.findData("jpeg")
    assert index >= 0

    dialog._format.setCurrentIndex(index)

    assert dialog.current_mode() == "lossy"
    assert "quality" in dialog.current_params()


def test_jpeg_has_a_single_lossy_mode(qapp) -> None:
    dialog = CompressDialog(make_image())
    dialog._format.setCurrentIndex(dialog._format.findData("jpeg"))

    assert dialog._mode.count() == 1
    assert not dialog._mode.isEnabled()
