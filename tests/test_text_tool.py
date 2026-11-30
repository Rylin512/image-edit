from __future__ import annotations

from math import hypot

import pytest
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QColor, QFontDatabase, QImage, QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from app.core.image_ops import TextBox
from app.ui.canvas import CanvasView
from app.ui.text_tool import TextOverlay, TextToolDialog


def make_canvas(qapp: QApplication) -> CanvasView:
    image = QImage(800, 600, QImage.Format.Format_RGB32)
    image.fill(QColor("#2b8a3e"))
    canvas = CanvasView()
    canvas.resize(600, 400)
    canvas.set_image(image, reset_view=True)
    canvas.show()
    qapp.processEvents()
    return canvas


def make_box(text: str = "HELLO") -> TextBox:
    return TextBox(text=text, center=QPointF(400.0, 300.0), font_size=48)


def text_overlay(canvas: CanvasView) -> TextOverlay:
    overlay = canvas.findChild(TextOverlay)
    assert overlay is not None
    return overlay


def start_text(canvas: CanvasView, box: TextBox | None = None) -> TextOverlay:
    canvas.begin_text(box or make_box())
    QApplication.instance().processEvents()
    return text_overlay(canvas)


def require_fonts() -> None:
    # Check after the QApplication fixture exists; querying at import time can
    # report an empty database even on platforms that do have fonts.
    if not QFontDatabase.families():
        pytest.skip("no font database in this platform plugin")


def test_begin_text_shows_the_frame(qapp: QApplication) -> None:
    canvas = make_canvas(qapp)
    box = make_box()

    overlay = start_text(canvas, box)

    assert canvas.is_editing_text
    assert overlay.isVisible()
    assert canvas.text_box() == box
    canvas.cancel_text()
    assert not canvas.is_editing_text
    canvas.close()
    canvas.deleteLater()


def test_dragging_inside_moves_the_box(qapp: QApplication) -> None:
    require_fonts()
    canvas = make_canvas(qapp)
    box = make_box()
    overlay = start_text(canvas, box)
    origin = canvas.image_to_view(box.center).toPoint()
    target = origin + QPoint(60, 40)

    QTest.mousePress(overlay, Qt.MouseButton.LeftButton, pos=origin)
    QTest.mouseMove(overlay, target, delay=10)
    QTest.mouseRelease(overlay, Qt.MouseButton.LeftButton, pos=target)

    moved = canvas.text_box()
    assert moved is not None
    assert moved.center.x() == pytest.approx(box.center.x() + 60 / canvas.zoom_factor, abs=1.5)
    assert moved.center.y() == pytest.approx(box.center.y() + 40 / canvas.zoom_factor, abs=1.5)
    canvas.close()
    canvas.deleteLater()


def test_dragging_a_corner_scales_the_font(qapp: QApplication) -> None:
    require_fonts()
    canvas = make_canvas(qapp)
    box = make_box()
    overlay = start_text(canvas, box)
    centre = canvas.image_to_view(box.center)
    corner = overlay._corners()[3]
    offset = corner - centre
    length = max(hypot(offset.x(), offset.y()), 1e-6)
    target = QPointF(
        centre.x() + offset.x() * (1.0 + 40.0 / length),
        centre.y() + offset.y() * (1.0 + 40.0 / length),
    ).toPoint()

    QTest.mousePress(overlay, Qt.MouseButton.LeftButton, pos=corner.toPoint())
    QTest.mouseMove(overlay, target, delay=10)
    QTest.mouseRelease(overlay, Qt.MouseButton.LeftButton, pos=target)

    scaled = canvas.text_box()
    assert scaled is not None
    assert scaled.font_size > box.font_size
    canvas.close()
    canvas.deleteLater()


def test_dragging_the_handle_rotates_the_box(qapp: QApplication) -> None:
    require_fonts()
    canvas = make_canvas(qapp)
    box = make_box()
    overlay = start_text(canvas, box)
    handle = overlay._rotate_handle().toPoint()
    target = canvas.image_to_view(box.center).toPoint() + QPoint(120, 0)

    QTest.mousePress(overlay, Qt.MouseButton.LeftButton, pos=handle)
    QTest.mouseMove(overlay, target, delay=10)
    QTest.mouseRelease(overlay, Qt.MouseButton.LeftButton, pos=target)

    rotated = canvas.text_box()
    assert rotated is not None
    assert rotated.rotation == pytest.approx(90.0, abs=1.0)
    canvas.close()
    canvas.deleteLater()


def test_enter_accepts_and_escape_cancels(qapp: QApplication) -> None:
    canvas = make_canvas(qapp)
    accepted: list[TextBox] = []
    cancelled: list[bool] = []
    canvas.textAccepted.connect(accepted.append)
    canvas.textCancelled.connect(lambda: cancelled.append(True))
    overlay = start_text(canvas)

    QTest.keyClick(overlay, Qt.Key.Key_Return)

    assert accepted == [make_box()]
    assert not canvas.is_editing_text

    start_text(canvas)
    QTest.keyClick(text_overlay(canvas), Qt.Key.Key_Escape)

    assert cancelled == [True]
    assert not canvas.is_editing_text
    canvas.close()
    canvas.deleteLater()


def test_wheel_does_not_zoom_while_editing_text(qapp: QApplication) -> None:
    canvas = make_canvas(qapp)
    start_text(canvas)
    before = canvas.zoom_factor

    pos = QPointF(canvas.viewport().rect().center())
    event = QWheelEvent(
        pos,
        pos,
        QPoint(0, 0),
        QPoint(0, 120),
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
        Qt.ScrollPhase.NoScrollPhase,
        False,
    )
    QApplication.sendEvent(canvas.viewport(), event)

    assert canvas.zoom_factor == pytest.approx(before)
    canvas.close()
    canvas.deleteLater()


def test_replacing_the_image_stops_text_editing(qapp: QApplication) -> None:
    canvas = make_canvas(qapp)
    start_text(canvas)

    canvas.set_image(QImage(200, 100, QImage.Format.Format_RGB32))

    assert not canvas.is_editing_text
    assert not text_overlay(canvas).isVisible()
    canvas.close()
    canvas.deleteLater()


def test_dialog_edits_the_box_and_emits(qapp) -> None:
    dialog = TextToolDialog(make_box())
    seen: list[TextBox] = []
    dialog.changed.connect(seen.append)

    dialog._text.setPlainText("秋天")
    dialog._size.setValue(72)
    dialog._opacity.setValue(40)

    assert dialog.box.text == "秋天"
    assert dialog.box.font_size == 72
    assert dialog.box.opacity == pytest.approx(0.4)
    assert seen[-1] == dialog.box


def test_dialog_syncs_canvas_changes_without_echoing(qapp) -> None:
    dialog = TextToolDialog(make_box())
    seen: list[TextBox] = []
    dialog.changed.connect(seen.append)
    moved = TextBox(text="HELLO", center=QPointF(10.0, 20.0), font_size=96)

    dialog.sync_box(moved)

    assert dialog.box == moved
    assert dialog._size.value() == 96
    assert seen == []


def test_dialog_disables_ok_for_empty_text(qapp) -> None:
    dialog = TextToolDialog(make_box())

    dialog._text.setPlainText("   ")

    assert not dialog._ok.isEnabled()


def test_dialog_picks_a_colour(qapp, monkeypatch) -> None:
    dialog = TextToolDialog(make_box())
    monkeypatch.setattr(
        "app.ui.text_tool.QColorDialog.getColor",
        lambda *args, **kwargs: QColor("#ff0000"),
    )

    dialog._color_button.click()

    assert dialog.box.color == "#ff0000"
    assert dialog._color_button.text() == "#FF0000"
