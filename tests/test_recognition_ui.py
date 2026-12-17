from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QLinearGradient, QPainter, QRadialGradient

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


def gradient_portrait(width: int = 480, height: int = 360) -> QImage:
    """A portrait with soft edges so the threshold slider has a band to move.

    ``portrait_image`` uses flat colours: the colour model (the backend CI
    uses, because onnxruntime is optional) then scores every pixel either
    clearly in or clearly out, so every threshold keeps the same pixels and
    the slider test failed only where the model was absent.
    """
    image = QImage(width, height, QImage.Format.Format_RGB32)
    painter = QPainter(image)
    background = QLinearGradient(0, 0, width, height)
    background.setColorAt(0.0, QColor(60, 80, 110))
    background.setColorAt(1.0, QColor(120, 140, 170))
    painter.fillRect(0, 0, width, height, background)

    radius = min(width, height) * 0.3
    subject = QRadialGradient(QPointF(width / 2, height / 2), radius * 1.4)
    subject.setColorAt(0.0, QColor(245, 210, 180))
    subject.setColorAt(0.8, QColor(210, 160, 130))
    subject.setColorAt(1.0, QColor(120, 90, 80))
    painter.setBrush(subject)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.drawEllipse(QPointF(width / 2, height / 2), radius, radius * 1.2)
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


def test_threshold_slider_reruns_the_segmentation(window: MainWindow, tmp_path: Path) -> None:
    path = tmp_path / "gradient.png"
    assert gradient_portrait().save(str(path))
    assert window.load_path(path)
    window.actions.action("image.cutout_auto").trigger()
    first = window._cutout_mask.copy()
    first_coverage = float((first > 0).mean())

    window._ensure_recognition_panel()._threshold.setValue(70)

    assert window._cutout_mask is not None
    assert window._cutout_mask is not first
    # A new array is not enough: the slider has to change what is selected.
    # Comparing object identity alone passed even while the threshold was
    # ignored and every setting produced the same mask.
    assert not (window._cutout_mask == first).all()
    assert float((window._cutout_mask > 0).mean()) != pytest.approx(first_coverage)


def test_manual_box_keeps_everything_outside_the_box(
    window: MainWindow, portrait_path: Path
) -> None:
    """Box mode separates the subject inside the box; the rest stays opaque."""
    assert window.load_path(portrait_path)
    window.actions.action("image.cutout_manual").trigger()
    overlay = window.canvas.recognition_overlay
    image = window.document.image
    box = QRectF(120, 90, 240, 180).intersected(QRectF(image.rect()))
    overlay.boxChanged.emit(box)
    assert window._cutout_mask is not None

    window.canvas.recognitionAccepted.emit()

    result = window.document.image
    assert result.pixelColor(2, 2).alpha() == 255
    assert result.pixelColor(result.width() - 3, result.height() - 3).alpha() == 255


def test_cancelling_cutout_restores_the_document(window: MainWindow, portrait_path: Path) -> None:
    assert window.load_path(portrait_path)
    before = window.document.image.copy()
    window.actions.action("image.cutout_auto").trigger()

    window._cancel_recognition_session()

    assert not window.canvas.is_recognising
    assert window.document.image == before
    assert not window.document.is_modified


def test_saving_a_cutout_to_jpeg_does_not_show_the_old_background(
    window: MainWindow, portrait_path: Path, tmp_path: Path
) -> None:
    """JPEG has no alpha channel, so the colour kept under the transparent
    pixels showed up as a coloured fringe around the subject."""
    assert window.load_path(portrait_path)
    window.actions.action("image.cutout_auto").trigger()
    window.canvas.recognition_overlay.accept_recognised()
    assert window.document.image.pixelColor(1, 1).alpha() == 0

    target = tmp_path / "cut.jpg"
    assert window.document.save(target)

    from PySide6.QtGui import QImage

    saved = QImage(str(target))
    assert not saved.hasAlphaChannel()
    assert saved.pixelColor(1, 1).getRgb()[:3] == (255, 255, 255)


def test_enter_with_nothing_selected_keeps_the_session_open(
    window: MainWindow, portrait_path: Path
) -> None:
    """A face list with an empty selection ended the session and cropped
    nothing, which reads as a broken button rather than a no-op."""
    assert window.load_path(portrait_path)
    window.actions.action("image.face_auto").trigger()
    overlay = window.canvas.recognition_overlay
    overlay._selected = set()
    overlay._manual = None
    overlay._sync_button()

    assert not overlay._apply_button.isEnabled()
    overlay.accept_recognised()

    assert window.canvas.is_recognising
    assert not window.document.is_modified


def test_a_failed_apply_still_ends_the_session(
    window: MainWindow, portrait_path: Path, monkeypatch
) -> None:
    """If the commit raised, the canvas stayed in recognition mode and kept
    swallowing clicks with no way out but reopening the file."""
    from app.core import cutout

    def boom(image, mask, *, feather=0):
        raise RuntimeError("synthetic apply failure")

    assert window.load_path(portrait_path)
    window.actions.action("image.cutout_auto").trigger()
    assert window.canvas.is_recognising
    monkeypatch.setattr(cutout, "apply_mask", boom)

    window.canvas.recognition_overlay.accept_recognised()

    assert not window.canvas.is_recognising
    assert not window.document.is_modified


def test_a_box_hanging_off_the_edge_still_applies(window: MainWindow, portrait_path: Path) -> None:
    """A box drawn past the image edge used to raise a broadcast error and
    abort the confirm, leaving the photo untouched with no explanation."""
    import numpy as np
    from PySide6.QtCore import QRect

    assert window.load_path(portrait_path)
    window.actions.action("image.cutout_auto").trigger()
    image = window.document.image
    mask = np.full((500, 500), 255, dtype=np.uint8)
    mask[100:400, 100:400] = 0
    window._cutout_mask = mask
    window._cutout_rect = QRect(image.width() - 200, image.height() - 200, 500, 500)

    window._apply_subject_cutout()

    assert window.document.is_modified
    assert window.document.image.size() == image.size()


def test_switching_modes_clears_the_previous_overlay(
    window: MainWindow, portrait_path: Path
) -> None:
    """Boxes from one mode must not survive into the other."""
    assert window.load_path(portrait_path)

    window.actions.action("image.face_auto").trigger()
    assert window.canvas.recognition_overlay._faces

    window._on_recognition_panel_mode("auto")  # cut-out
    overlay = window.canvas.recognition_overlay
    assert overlay._faces == []
    assert overlay.has_mask

    window._on_recognition_panel_mode("faces")
    overlay = window.canvas.recognition_overlay
    assert overlay._faces
    assert not overlay.has_mask


def test_a_detector_failure_reports_instead_of_flashing(
    window: MainWindow, portrait_path: Path, monkeypatch
) -> None:
    """A broken detector used to abort silently: no overlay, no message, and
    the menu entry looked dead."""
    from app.ui import recognition_session

    def boom(image, **kwargs):
        raise RuntimeError("synthetic detector failure")

    monkeypatch.setattr(recognition_session, "detect_faces", boom)
    assert window.load_path(portrait_path)

    window._begin_face_auto()

    assert not window.canvas.is_recognising
    assert not window.document.is_modified


def test_enter_applies_an_auto_cutout(window: MainWindow, portrait_path: Path) -> None:
    """Enter is advertised in the hint, so it must confirm the mask.

    It silently did nothing in subject mode: the guard only looked at faces and
    the manual box, so a ready mask was ignored.
    """
    assert window.load_path(portrait_path)
    window.actions.action("image.cutout_auto").trigger()
    overlay = window.canvas.recognition_overlay
    assert overlay.has_mask
    assert not overlay._faces and overlay.manual_box is None

    overlay.accept_recognised()

    assert not window.canvas.is_recognising
    assert window.document.is_modified
    corner = window.document.image.pixelColor(1, 1)
    assert corner.alpha() == 0


def test_feather_slider_softens_the_mask_preview(window: MainWindow, portrait_path: Path) -> None:
    """Moving the feather slider has to show up before the cut is applied."""
    import numpy as np

    assert window.load_path(portrait_path)
    window.actions.action("image.cutout_auto").trigger()

    def soft_edge_pixels() -> int:
        preview = window._mask_preview()
        alpha = np.frombuffer(preview.constBits(), np.uint8)
        alpha = alpha.reshape(preview.height(), preview.bytesPerLine())[:, : preview.width() * 4]
        alpha = alpha.reshape(preview.height(), preview.width(), 4)[..., 3]
        return int(((alpha > 10) & (alpha < 180)).sum())

    hard = soft_edge_pixels()
    window._on_cutout_feather(6)
    soft = soft_edge_pixels()

    assert hard == 0  # a plain binary mask has no partial edge
    assert soft > 0


def test_mask_preview_lines_up_with_the_mask(window: MainWindow, tmp_path: Path) -> None:
    """The tinted preview must cover exactly the pixels the cut will keep.

    It used to be shrunk to a square and then drawn back at the document's
    aspect, which slid the highlight far off the subject — the preview said one
    thing and Enter did another.
    """
    import numpy as np

    wide = QImage(1400, 900, QImage.Format.Format_RGB32)  # above the 720 limit
    painter = QPainter(wide)
    painter.fillRect(0, 0, wide.width(), wide.height(), QColor(210, 215, 225))
    painter.setBrush(QColor(226, 190, 160))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.drawEllipse(QPointF(700, 450), 250, 300)
    painter.end()
    path = tmp_path / "wide.png"
    assert wide.save(str(path))
    assert window.load_path(path)

    window.actions.action("image.cutout_auto").trigger()
    preview = window._mask_preview()
    mask = window._cutout_mask
    assert preview is not None and mask is not None

    tint = np.frombuffer(preview.constBits(), np.uint8)
    tint = tint.reshape(preview.height(), preview.bytesPerLine())[:, : preview.width() * 4]
    tint = tint.reshape(preview.height(), preview.width(), 4)[..., 3]
    ys, xs = np.nonzero(tint > 40)
    mask_ys, mask_xs = np.nonzero(mask)

    for preview_span, preview_size, mask_span, mask_size in (
        (xs, preview.width(), mask_xs, mask.shape[1]),
        (ys, preview.height(), mask_ys, mask.shape[0]),
    ):
        assert preview_span.min() / preview_size == pytest.approx(
            mask_span.min() / mask_size, abs=0.01
        )
        assert preview_span.max() / preview_size == pytest.approx(
            mask_span.max() / mask_size, abs=0.01
        )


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
