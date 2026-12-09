from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter

from app.ui.main_window import MainWindow


def portrait_image(width: int = 480, height: int = 360) -> QImage:
    image = QImage(width, height, QImage.Format.Format_RGB32)
    painter = QPainter(image)
    painter.fillRect(0, 0, width, height, QColor(70, 90, 120))
    r = min(width, height) // 4
    painter.setBrush(QColor(226, 190, 160))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.drawEllipse(QPointF(width / 2, height / 2), r, r * 1.2)
    painter.setBrush(QColor(40, 34, 32))
    painter.drawEllipse(QPointF(width / 2 - r * 0.38, height / 2 - r * 0.25), r * 0.12, r * 0.08)
    painter.drawEllipse(QPointF(width / 2 + r * 0.38, height / 2 - r * 0.25), r * 0.12, r * 0.08)
    painter.setBrush(QColor(170, 90, 90))
    painter.drawEllipse(QPointF(width / 2, height / 2 + r * 0.45), r * 0.22, r * 0.1)
    painter.end()
    return image


@pytest.fixture()
def portrait_path(tmp_path: Path) -> Path:
    path = tmp_path / "portrait.png"
    assert portrait_image().save(str(path))
    return path


def test_auto_face_detection_opens_the_overlay(window: MainWindow, portrait_path: Path) -> None:
    assert window.load_path(portrait_path)

    window.actions.action("image.face_auto").trigger()

    assert window.canvas.is_recognising
    assert window.canvas.recognition_overlay.faces


def test_accepting_face_detection_crops_once(window: MainWindow, portrait_path: Path) -> None:
    assert window.load_path(portrait_path)
    original_size = window.document.image.size()
    window.actions.action("image.face_auto").trigger()

    window.canvas.recognitionAccepted.emit()

    assert not window.canvas.is_recognising
    assert window.undo_stack.undoText().startswith("裁切人脸")
    assert window.document.image.size() != original_size

    window.undo_stack.undo()

    assert window.document.image.size() == original_size


def test_manual_face_box_crop(window: MainWindow, portrait_path: Path) -> None:
    assert window.load_path(portrait_path)
    window.actions.action("image.face_manual").trigger()
    overlay = window.canvas.recognition_overlay
    assert not overlay.faces
    assert not overlay._apply_button.isEnabled()

    image = window.document.image
    box = QRectF(100, 80, 200, 200).intersected(QRectF(image.rect()))
    overlay._manual = box
    overlay.boxChanged.emit(box)

    assert overlay._apply_button.isEnabled()


def test_auto_cutout_makes_the_background_transparent(
    window: MainWindow, portrait_path: Path
) -> None:
    assert window.load_path(portrait_path)

    window.actions.action("image.cutout_auto").trigger()
    assert window.canvas.is_recognising
    assert window._cutout_mask is not None

    window.canvas.recognitionAccepted.emit()

    image = window.document.image
    assert image.hasAlphaChannel()
    assert image.pixelColor(2, 2).alpha() == 0
    assert window.undo_stack.undoText() == "抠出主体"


def test_threshold_slider_reruns_the_segmentation(window: MainWindow, portrait_path: Path) -> None:
    assert window.load_path(portrait_path)
    window.actions.action("image.cutout_auto").trigger()
    first = window._cutout_mask.copy()

    window._ensure_recognition_panel()._threshold.setValue(70)

    assert window._cutout_mask is not None
    assert window._cutout_mask is not first


def test_cancelling_cutout_restores_the_document(window: MainWindow, portrait_path: Path) -> None:
    assert window.load_path(portrait_path)
    before = window.document.image.copy()
    window.actions.action("image.cutout_auto").trigger()

    window._cancel_recognition_session()

    assert not window.canvas.is_recognising
    assert window.document.image == before
    assert not window.document.is_modified


def test_recognition_actions_follow_the_document(window: MainWindow) -> None:
    for key in (
        "image.face_auto",
        "image.face_manual",
        "image.cutout_auto",
        "image.cutout_manual",
    ):
        assert not window.actions.action(key).isEnabled()


def test_detection_on_empty_document_is_refused(window: MainWindow) -> None:
    window.actions.action("image.cutout_auto").trigger()

    assert not window.canvas.is_recognising
