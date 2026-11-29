"""Interactive text box: drag, corner-scale and rotate over the canvas.

The overlay only collects a :class:`~app.core.image_ops.TextBox`. When the user
commits, :func:`app.core.image_ops.draw_text_box` bakes it into the image, so
the usual undo and save paths stay unchanged. The modeless dialog edits the
same box live; the canvas always owns the current position and rotation.
"""

from __future__ import annotations

from dataclasses import replace
from enum import Enum, auto
from math import atan2, cos, degrees, hypot, radians, sin
from typing import TYPE_CHECKING

from PySide6.QtCore import QPointF, QRectF, QSizeF, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetricsF,
    QIcon,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPen,
    QPixmap,
    QPolygonF,
)
from PySide6.QtWidgets import (
    QColorDialog,
    QDialog,
    QDialogButtonBox,
    QFontComboBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QSlider,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from app.core.image_ops import (
    MAX_TEXT_SIZE,
    MIN_TEXT_SIZE,
    TextBox,
    paint_text_box,
    text_box_size,
)

if TYPE_CHECKING:
    from app.ui.canvas import CanvasView

_ACCENT = QColor("#5b8cff")
_HANDLE_SIZE = 9.0
_HIT_RADIUS = 11.0
_ROTATE_GAP = 28.0
_PLACEHOLDER_SIZE = QSizeF(220.0, 64.0)
_HINT_STYLE = "color: #96a0b3; font-size: 11px;"


class _Mode(Enum):
    NONE = auto()
    MOVE = auto()
    SCALE = auto()
    ROTATE = auto()


def _distance(first: QPointF, second: QPointF) -> float:
    return hypot(first.x() - second.x(), first.y() - second.y())


class TextOverlay(QWidget):
    """A movable, resizable and rotatable text frame over a CanvasView."""

    changed = Signal(object)  # TextBox after the user moves/scales/rotates it
    accepted = Signal(object)  # TextBox when the user presses Enter
    cancelled = Signal()
    editRequested = Signal()  # double click: focus the properties dialog

    def __init__(self, parent: QWidget, canvas: CanvasView) -> None:
        super().__init__(parent)
        self._canvas = canvas
        self._box = TextBox(text="", center=QPointF())
        self._start_box = self._box
        self._drag_origin = QPointF()
        self._start_angle = 0.0
        self._mode = _Mode.NONE
        self._active = False

        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.hide()

    # -- lifecycle -------------------------------------------------------
    @property
    def is_active(self) -> bool:
        return self._active

    @property
    def box(self) -> TextBox:
        return self._box

    def start(self, box: TextBox) -> None:
        if not self._canvas.has_image:
            return
        self._box = box
        self._start_box = box
        self._mode = _Mode.NONE
        self._active = True
        self.setGeometry(self._canvas.viewport().rect())
        self.show()
        self.raise_()
        self.setFocus(Qt.FocusReason.OtherFocusReason)
        self.update()

    def end(self) -> None:
        """Hide without emitting; callers already made the decision."""
        if not self._active:
            return
        self._active = False
        self._mode = _Mode.NONE
        self.hide()

    def cancel(self) -> None:
        if not self._active:
            return
        self.end()
        self.cancelled.emit()

    def apply(self) -> None:
        if not self._active:
            return
        if not self._box.text.strip():
            self.editRequested.emit()
            return
        box = self._box
        self.end()
        self.accepted.emit(box)

    def set_box(self, box: TextBox) -> None:
        """Replace the whole box without echoing a ``changed`` signal."""
        if box == self._box:
            return
        self._box = box
        self.update()

    def update_box(self, **changes) -> None:
        box = replace(self._box, **changes)
        if box == self._box:
            return
        self._box = box
        self.update()
        self.changed.emit(box)

    # -- geometry --------------------------------------------------------
    def _frame_size(self) -> QSizeF:
        if self._box.text.strip():
            return text_box_size(self._box)
        return QSizeF(_PLACEHOLDER_SIZE)

    def _zoom(self) -> float:
        return max(self._canvas.zoom_factor, 1e-6)

    def _to_view(self, local: QPointF) -> QPointF:
        """Local, centred, unrotated image offsets to viewport coordinates."""
        angle = radians(self._box.rotation)
        rotated = QPointF(
            local.x() * cos(angle) - local.y() * sin(angle),
            local.x() * sin(angle) + local.y() * cos(angle),
        )
        return self._canvas.image_to_view(self._box.center + rotated)

    def _local_point(self, image_pos: QPointF) -> QPointF:
        delta = image_pos - self._box.center
        angle = radians(-self._box.rotation)
        return QPointF(
            delta.x() * cos(angle) - delta.y() * sin(angle),
            delta.x() * sin(angle) + delta.y() * cos(angle),
        )

    def _corners(self) -> list[QPointF]:
        size = self._frame_size()
        half_width = size.width() / 2.0
        half_height = size.height() / 2.0
        return [
            self._to_view(QPointF(-half_width, -half_height)),
            self._to_view(QPointF(half_width, -half_height)),
            self._to_view(QPointF(half_width, half_height)),
            self._to_view(QPointF(-half_width, half_height)),
        ]

    def _rotate_handle(self) -> QPointF:
        height = self._frame_size().height() / 2.0
        return self._to_view(QPointF(0.0, -height - _ROTATE_GAP / self._zoom()))

    def _hit_test(self, position: QPointF) -> _Mode:
        for corner in self._corners():
            if _distance(position, corner) <= _HIT_RADIUS:
                return _Mode.SCALE
        if _distance(position, self._rotate_handle()) <= _HIT_RADIUS:
            return _Mode.ROTATE
        local = self._local_point(self._canvas.view_to_image(position))
        size = self._frame_size()
        if abs(local.x()) <= size.width() / 2.0 and abs(local.y()) <= size.height() / 2.0:
            return _Mode.MOVE
        return _Mode.NONE

    def _clamp_center(self, center: QPointF) -> QPointF:
        bounds = self._canvas.image_rect()
        return QPointF(
            min(max(center.x(), bounds.left()), bounds.right()),
            min(max(center.y(), bounds.top()), bounds.bottom()),
        )

    def _update_cursor(self, position: QPointF) -> None:
        mode = self._hit_test(position)
        cursors = {
            _Mode.MOVE: Qt.CursorShape.SizeAllCursor,
            _Mode.SCALE: Qt.CursorShape.SizeFDiagCursor,
            _Mode.ROTATE: Qt.CursorShape.CrossCursor,
        }
        self.setCursor(cursors.get(mode, Qt.CursorShape.ArrowCursor))

    # -- mouse and keyboard ---------------------------------------------
    def mousePressEvent(self, event: QMouseEvent) -> None:
        if not self._active or event.button() != Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
            return

        self.setFocus()
        self._mode = self._hit_test(event.position())
        if self._mode is _Mode.NONE:
            event.accept()
            return

        self._drag_origin = self._canvas.view_to_image(event.position())
        self._start_box = self._box
        self._start_angle = degrees(
            atan2(
                self._drag_origin.y() - self._box.center.y(),
                self._drag_origin.x() - self._box.center.x(),
            )
        )
        event.accept()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if not self._active:
            super().mouseMoveEvent(event)
            return

        if self._mode is _Mode.NONE:
            self._update_cursor(event.position())
            event.accept()
            return

        pointer = self._canvas.view_to_image(event.position())
        center = self._start_box.center
        if self._mode is _Mode.MOVE:
            delta = pointer - self._drag_origin
            self.update_box(center=self._clamp_center(center + delta))
        elif self._mode is _Mode.SCALE:
            start_distance = _distance(self._drag_origin, center)
            if start_distance > 1e-6:
                ratio = _distance(pointer, center) / start_distance
                size = round(self._start_box.font_size * ratio)
                self.update_box(font_size=max(MIN_TEXT_SIZE, min(MAX_TEXT_SIZE, size)))
        elif self._mode is _Mode.ROTATE:
            angle = degrees(atan2(pointer.y() - center.y(), pointer.x() - center.x()))
            rotation = self._start_box.rotation + angle - self._start_angle
            if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
                rotation = round(rotation / 15.0) * 15.0
            self.update_box(rotation=_normalise_degrees(rotation))
        event.accept()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if not self._active:
            super().mouseReleaseEvent(event)
            return
        self._mode = _Mode.NONE
        self._update_cursor(event.position())
        self.update()
        event.accept()

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        if self._active and self._hit_test(event.position()) is _Mode.MOVE:
            self.editRequested.emit()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if not self._active:
            super().keyPressEvent(event)
            return

        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.apply()
            event.accept()
            return
        if event.key() == Qt.Key.Key_Escape:
            self.cancel()
            event.accept()
            return

        step = 10.0 if event.modifiers() & Qt.KeyboardModifier.ShiftModifier else 1.0
        offsets = {
            Qt.Key.Key_Left: QPointF(-step, 0.0),
            Qt.Key.Key_Right: QPointF(step, 0.0),
            Qt.Key.Key_Up: QPointF(0.0, -step),
            Qt.Key.Key_Down: QPointF(0.0, step),
        }
        if event.key() in offsets:
            center = self._clamp_center(self._box.center + offsets[event.key()])
            self.update_box(center=center)
            event.accept()
            return
        super().keyPressEvent(event)

    def wheelEvent(self, event) -> None:
        # Placement happens at the fitted zoom; a wheel zoom here would move the
        # handles under the pointer mid-drag.
        event.ignore()

    # -- painting --------------------------------------------------------
    def paintEvent(self, event) -> None:
        if not self._active or not self._canvas.has_image:
            return

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        self._paint_text(painter)
        self._paint_frame(painter)
        self._paint_hint(painter)

    def _paint_text(self, painter: QPainter) -> None:
        if not self._box.text.strip():
            return
        zoom = self._zoom()
        painter.save()
        painter.translate(self._canvas.image_to_view(self._box.center))
        painter.rotate(self._box.rotation)
        painter.scale(zoom, zoom)
        paint_text_box(painter, self._box)
        painter.restore()

    def _paint_frame(self, painter: QPainter) -> None:
        corners = self._corners()
        border = QPen(QColor(244, 248, 255, 210), 1.3, Qt.PenStyle.DashLine)
        painter.setPen(border)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPolygon(QPolygonF(corners))

        half = _HANDLE_SIZE / 2.0
        painter.setPen(QPen(_ACCENT, 1.4))
        painter.setBrush(QColor("#f5f8ff"))
        for point in corners:
            painter.drawRoundedRect(
                QRectF(point.x() - half, point.y() - half, _HANDLE_SIZE, _HANDLE_SIZE),
                2.2,
                2.2,
            )

        top_middle = QPointF(
            (corners[0].x() + corners[1].x()) / 2.0,
            (corners[0].y() + corners[1].y()) / 2.0,
        )
        handle = self._rotate_handle()
        painter.setPen(QPen(_ACCENT, 1.2))
        painter.drawLine(top_middle, handle)
        painter.setBrush(QColor("#f5f8ff"))
        painter.drawEllipse(handle, 5.0, 5.0)

    def _paint_hint(self, painter: QPainter) -> None:
        label = "拖动移动 · 四角缩放 · 圆点旋转 · Enter 应用 · Esc 取消"
        font = QFont(self.font())
        font.setPointSizeF(9.0)
        metrics = QFontMetricsF(font)
        widget = QRectF(self.rect())
        width = metrics.horizontalAdvance(label) + 24.0
        if width > widget.width() - 32.0:
            return
        badge = QRectF(
            widget.center().x() - width / 2.0,
            widget.top() + 14.0,
            width,
            metrics.height() + 9.0,
        )
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(10, 13, 19, 185))
        painter.drawRoundedRect(badge, 8.0, 8.0)
        painter.setFont(font)
        painter.setPen(QColor(206, 218, 240, 225))
        painter.drawText(badge, Qt.AlignmentFlag.AlignCenter, label)


def _normalise_degrees(value: float) -> float:
    value = value % 360.0
    return value - 360.0 if value > 180.0 else value


class TextToolDialog(QDialog):
    """Modeless controls for the text box currently on the canvas."""

    changed = Signal(object)

    def __init__(self, box: TextBox, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._box = box
        self._updating = False
        self._color = QColor(box.color)
        if not self._color.isValid():
            self._color = QColor(255, 255, 255)
        self.setWindowTitle("添加文字")
        self.setMinimumWidth(380)

        self._text = QPlainTextEdit(self)
        self._text.setPlaceholderText("输入要放在图片上的文字，可以换行")
        self._text.setFixedHeight(84)
        self._text.setPlainText(box.text)

        self._font = QFontComboBox(self)
        self._font.setCurrentFont(QFont(box.font_family) if box.font_family else QFont())

        self._size = QSpinBox(self)
        self._size.setRange(MIN_TEXT_SIZE, MAX_TEXT_SIZE)
        self._size.setSuffix(" px")
        self._size.setValue(box.font_size)
        self._size.setAlignment(Qt.AlignmentFlag.AlignRight)

        self._color_button = QPushButton(self)
        self._update_color_button()

        self._opacity = QSlider(Qt.Orientation.Horizontal, self)
        self._opacity.setRange(0, 100)
        self._opacity.setValue(round(box.opacity * 100))
        self._opacity_value = QLabel(f"{self._opacity.value()}%", self)
        self._opacity_value.setMinimumWidth(38)
        self._opacity_value.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        opacity_row = QHBoxLayout()
        opacity_row.addWidget(self._opacity, 1)
        opacity_row.addWidget(self._opacity_value)

        form = QFormLayout()
        form.addRow("文字", self._text)
        form.addRow("字体", self._font)
        form.addRow("字号", self._size)
        form.addRow("颜色", self._color_button)
        form.addRow("不透明度", opacity_row)
        hint = QLabel(
            "在画布上拖动文字框移动，拖四角缩放，拖上方圆点旋转" "（按住 Shift 可按 15° 吸附）。",
            self,
        )
        hint.setWordWrap(True)
        hint.setStyleSheet(_HINT_STYLE)
        form.addRow("", hint)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            self,
        )
        self._ok = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self._ok.setText("确定")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(buttons)

        self._text.textChanged.connect(self._emit)
        self._font.currentFontChanged.connect(self._emit)
        self._size.valueChanged.connect(self._emit)
        self._opacity.valueChanged.connect(self._on_opacity_changed)
        self._color_button.clicked.connect(self._pick_color)
        self._update_ok_state()

    # -- public API ------------------------------------------------------
    @property
    def box(self) -> TextBox:
        return self._box

    def sync_box(self, box: TextBox) -> None:
        """Mirror a canvas manipulation without echoing it back."""
        if self._updating or box == self._box:
            return
        self._updating = True
        self._box = box
        if self._text.toPlainText() != box.text:
            self._text.setPlainText(box.text)
        family = box.font_family
        if family and self._font.currentFont().family() != family:
            self._font.setCurrentFont(QFont(family))
        self._size.setValue(box.font_size)
        color = QColor(box.color)
        if color.isValid():
            self._color = color
            self._update_color_button()
        self._opacity.setValue(round(box.opacity * 100))
        self._opacity_value.setText(f"{self._opacity.value()}%")
        self._update_ok_state()
        self._updating = False

    def focus_text(self, *, select_all: bool = False) -> None:
        self.raise_()
        self.activateWindow()
        self._text.setFocus(Qt.FocusReason.OtherFocusReason)
        if select_all:
            self._text.selectAll()

    def accept(self) -> None:
        if not self._text.toPlainText().strip():
            return
        self._emit()
        super().accept()

    # -- widgets ---------------------------------------------------------
    def _emit(self) -> None:
        if self._updating:
            return
        self._box = TextBox(
            text=self._text.toPlainText(),
            center=self._box.center,
            font_family=self._font.currentFont().family(),
            font_size=self._size.value(),
            color=self._color.name(),
            opacity=self._opacity.value() / 100.0,
            rotation=self._box.rotation,
        )
        self._update_ok_state()
        self.changed.emit(self._box)

    def _on_opacity_changed(self, value: int) -> None:
        self._opacity_value.setText(f"{value}%")
        self._emit()

    def _update_ok_state(self) -> None:
        self._ok.setEnabled(bool(self._box.text.strip()))

    def _pick_color(self) -> None:
        color = QColorDialog.getColor(self._color, self, "文字颜色")
        if not color.isValid():
            return
        self._color = color
        self._update_color_button()
        self._emit()

    def _update_color_button(self) -> None:
        pixmap = QPixmap(16, 16)
        pixmap.fill(self._color)
        self._color_button.setIcon(QIcon(pixmap))
        self._color_button.setText(self._color.name().upper())
        self._color_button.setToolTip("选择文字颜色")
