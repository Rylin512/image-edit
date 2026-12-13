"""Face detection and subject selection drawn over the canvas viewport.

The overlay shows what the detector found (or what the manual box currently
covers) and lets the user adjust it before anything is committed:

* faces: every box is drawn; clicking a box toggles it, dragging draws a new one
  so a missed face can be added by hand;
* subject (auto cut-out): the mask preview is shown, a click seeds "foreground"
  or "background", and the manual box tool is one click away;
* Every mode keeps the same Enter = apply / Esc = cancel behaviour as cropping.
"""

from __future__ import annotations

from enum import Enum, auto

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QImage, QKeyEvent, QMouseEvent, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QPushButton, QWidget

from app.core.faces import Face

_FACE_COLOR = QColor(94, 194, 255)
_FACE_SELECTED = QColor(120, 255, 170)
_BOX_COLOR = QColor(255, 214, 110)
_MASK_COLOR = QColor(94, 194, 255, 70)
_DIM = QColor(6, 8, 12, 120)
_HANDLE = 7.0
_MIN_DRAG = 6.0


class _Mode(Enum):
    NONE = auto()
    DRAW = auto()
    BOX_EDGE = auto()


class RecognitionOverlay(QWidget):
    """Interactive layer for face results, the subject mask and the manual box."""

    facesChanged = Signal(list)  # list[Face] after every click or drag
    boxChanged = Signal(object)  # QRectF in image pixels, or None
    accepted = Signal()
    cancelled = Signal()
    seedPicked = Signal(int, int, bool)  # x, y in image pixels, True = foreground

    def __init__(self, parent: QWidget, canvas) -> None:
        super().__init__(parent)
        self._canvas = canvas
        self._active = False
        self._faces: list[Face] = []
        self._selected: set[int] = set()
        self._mode = _Mode.NONE
        self._drag_start = QPointF()
        self._drag_current = QPointF()
        self._manual: QRectF | None = None
        self._mask: QPixmap | None = None
        self._mask_image: QImage | None = None
        self._coverage = 0.0
        self._hint = ""
        self._picking_seed = False
        self._dragging = False
        self._press_pos = QPointF()

        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setCursor(Qt.CursorShape.CrossCursor)

        self._cancel_button = QPushButton("取消", self)
        self._cancel_button.setObjectName("crop_cancel")
        self._cancel_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self._cancel_button.clicked.connect(self.cancel)

        self._apply_button = QPushButton("应用", self)
        self._apply_button.setObjectName("crop_apply")
        self._apply_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self._apply_button.clicked.connect(self.accept_recognised)

        self.hide()

    # -- lifecycle -------------------------------------------------------
    @property
    def is_active(self) -> bool:
        return self._active

    @property
    def faces(self) -> list[Face]:
        return list(self._faces)

    @property
    def selected_faces(self) -> list[Face]:
        return [self._faces[index] for index in sorted(self._selected) if index < len(self._faces)]

    @property
    def manual_box(self) -> QRectF | None:
        return QRectF(self._manual) if self._manual is not None else None

    def start_faces(
        self, faces: list[Face], *, accept_label: str | None = None, hint: str = ""
    ) -> None:
        self._begin(accept_label or "裁切所选人脸", hint)
        # Flipping the other way: a mask tinted for a previous cut-out would
        # otherwise stay painted underneath the new face boxes.
        self._mask_image = None
        self._coverage = 0.0
        self._faces = list(faces)
        self._selected = set(range(len(self._faces)))
        self._sync_button()
        self.facesChanged.emit(self.faces)

    def reset(self) -> None:
        """Clear results so a new session never inherits the previous one."""
        self._faces = []
        self._selected = set()
        self._manual = None
        self._mask_image = None
        self._coverage = 0.0
        self._hint = ""
        self._picking_seed = False
        self.update()

    def start_subject(
        self,
        mask: QImage | None,
        *,
        coverage: float = 0.0,
        accept_label: str = "应用抠图",
        hint: str = "",
    ) -> None:
        self._begin(accept_label, hint)
        # Subject mode draws a mask, not face boxes. Leaving the previous
        # session's faces in place painted stale rectangles over the photo and
        # left them selectable, so a mode switch looked like a merge of the two.
        self._faces = []
        self._selected = set()
        self.set_mask(mask, coverage)
        self._sync_button()

    def _begin(self, accept_label: str, hint: str) -> None:
        if not self._canvas.has_image:
            return
        self._hint = hint
        self._apply_button.setText(accept_label)
        self._active = True
        self._mode = _Mode.NONE
        self._manual = None
        self._picking_seed = False
        self._dragging = False
        self.setGeometry(self._canvas.viewport().rect())
        self.show()
        self.raise_()
        self._position_buttons()
        self.setFocus(Qt.FocusReason.OtherFocusReason)
        self.update()

    def end(self) -> None:
        self._active = False
        self.hide()

    def cancel(self) -> None:
        if not self._active:
            return
        self.end()
        self.cancelled.emit()

    def accept_recognised(self) -> None:
        if not self._active:
            return
        # Subject mode confirms a mask, face mode needs a selected face or a
        # box. Checking only the face list made Enter do nothing at all in
        # subject mode, so the hint promised "Enter 应用" while the key was
        # swallowed; a face list with nothing selected had the same effect in
        # reverse, ending the session without cropping anything.
        if not self._mask_image and not self.selected_faces and self._manual is None:
            return
        self.end()
        self.accepted.emit()

    # -- state -----------------------------------------------------------
    def set_faces(self, faces: list[Face]) -> None:
        self._faces = list(faces)
        self._selected = set(range(len(self._faces)))
        self._sync_button()
        self.facesChanged.emit(self.faces)
        self.update()

    def set_mask(self, mask: QImage | None, coverage: float = 0.0) -> None:
        """Store the mask at image resolution; it is stretched to the viewport when painting."""
        self._mask_image = mask if mask is not None and not mask.isNull() else None
        self._coverage = coverage
        self._sync_button()
        self.update()

    @property
    def has_mask(self) -> bool:
        return self._mask_image is not None

    def set_hint(self, hint: str) -> None:
        self._hint = hint
        self.update()

    def set_picking_seed(self, picking: bool) -> None:
        self._picking_seed = picking
        self.setCursor(Qt.CursorShape.CrossCursor if picking else Qt.CursorShape.ArrowCursor)
        self.update()

    def _sync_button(self) -> None:
        # Subject mode confirms the mask (the button stays enabled even before
        # the user draws a box), face mode needs a selected face or a box.
        ready = (
            self._mask_image is not None or bool(self.selected_faces) or self._manual is not None
        )
        self._apply_button.setEnabled(ready and self._active)
        self._position_buttons()

    # -- geometry --------------------------------------------------------
    def _to_view(self, image_pos: QPointF) -> QPointF:
        point = self._canvas.image_to_view(image_pos)
        return QPointF(point)

    def _image_position(self, view_pos: QPointF) -> QPointF:
        return self._canvas.view_to_image(view_pos)

    def _box_view(self) -> QRectF | None:
        if self._manual is None:
            return None
        return QRectF(
            self._to_view(self._manual.topLeft()),
            self._to_view(self._manual.bottomRight()),
        ).normalized()

    def _face_view(self, face: Face) -> QRectF:
        return QRectF(
            self._to_view(QPointF(face.rect.topLeft())),
            self._to_view(
                QPointF(face.rect.x() + face.rect.width(), face.rect.y() + face.rect.height())
            ),
        ).normalized()

    def _position_buttons(self) -> None:
        margin = 18
        gap = 8
        for button in (self._cancel_button, self._apply_button):
            button.adjustSize()
        apply_size = self._apply_button.sizeHint()
        cancel_size = self._cancel_button.sizeHint()
        y = max(margin, self.height() - margin - apply_size.height())
        apply_x = max(margin, self.width() - margin - apply_size.width())
        cancel_x = max(margin, apply_x - gap - cancel_size.width())
        self._apply_button.setGeometry(apply_x, y, apply_size.width(), apply_size.height())
        self._cancel_button.setGeometry(cancel_x, y, cancel_size.width(), cancel_size.height())

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._position_buttons()

    def set_canvas_image(self, mask: QImage) -> None:
        """Keep the stored mask in sync after the caller recomputes it."""
        self.set_mask(mask, self._coverage)

    # -- mouse and keyboard ---------------------------------------------
    def mousePressEvent(self, event: QMouseEvent) -> None:
        if not self._active or event.button() != Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
            return
        self.setFocus()
        self._press_pos = event.position()
        if self._picking_seed:
            image_pos = self._image_position(event.position())
            self.seedPicked.emit(int(image_pos.x()), int(image_pos.y()), not event.modifiers())
            event.accept()
            return

        for index, face in enumerate(self._faces):
            if self._face_view(face).adjusted(-6, -6, 6, 6).contains(event.position()):
                # A short click toggles; a drag inside a face starts a new box.
                self._dragging = True
                self._drag_start = self._image_position(event.position())
                self._drag_current = self._drag_start
                self._mode = _Mode.DRAW
                event.accept()
                return

        if self._box_view() is not None and self._box_view().contains(event.position()):
            self._dragging = True
            self._mode = _Mode.NONE
            event.accept()
            return

        self._dragging = True
        self._mode = _Mode.DRAW
        self._drag_start = self._image_position(event.position())
        self._drag_current = self._drag_start
        event.accept()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if not self._active:
            super().mouseMoveEvent(event)
            return
        if self._dragging and self._mode is _Mode.DRAW:
            self._drag_current = self._image_position(event.position())
            rect = self._drag_box()
            self._manual = rect if rect.width() > 0 and rect.height() > 0 else None
            self.update()
        event.accept()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if not self._active:
            super().mouseReleaseEvent(event)
            return
        if event.button() == Qt.MouseButton.LeftButton:
            distance = (event.position() - self._press_pos).manhattanLength()
            if distance < _MIN_DRAG:
                # A click: toggle the face under the cursor, if any.
                for index, face in enumerate(self._faces):
                    if self._face_view(face).adjusted(-6, -6, 6, 6).contains(event.position()):
                        if index in self._selected:
                            self._selected.discard(index)
                        else:
                            self._selected.add(index)
                        self._selected = {i for i in self._selected if i < len(self._faces)} or {
                            index
                        }
                        self._manual = None
                        self._sync_button()
                        self.facesChanged.emit(self.selected_faces)
                        self.update()
                        break
            elif self._manual is not None:
                self._sync_button()
                self.boxChanged.emit(QRectF(self._manual))
        self._dragging = False
        self._mode = _Mode.NONE
        event.accept()

    def _drag_box(self) -> QRectF:
        bounds = QRectF(self._canvas.image_rect())
        rect = QRectF(self._drag_start, self._drag_current).normalized().intersected(bounds)
        return rect

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if not self._active:
            super().keyPressEvent(event)
            return
        key = event.key()
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.accept_recognised()
            event.accept()
            return
        if key == Qt.Key.Key_Escape:
            self.cancel()
            event.accept()
            return
        if key in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            self.clear_manual()
            event.accept()
            return
        event.ignore()

    def clear_manual(self) -> None:
        self._manual = None
        self._sync_button()
        self.boxChanged.emit(None)
        self.update()

    def scale_mask(self, width: int, height: int) -> QImage | None:
        """The mask resized on demand, for callers that need image-space pixels."""
        if self._mask_image is None:
            return None
        return self._mask_image.scaled(
            width,
            height,
            Qt.AspectRatioMode.IgnoreAspectRatio,
            Qt.TransformationMode.FastTransformation,
        )

    # -- painting --------------------------------------------------------
    def paintEvent(self, event) -> None:
        if not self._active:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        if self._mask_image is not None:
            image_rect = self._canvas.image_rect()
            target = QRectF(
                self._to_view(image_rect.topLeft()),
                self._to_view(image_rect.bottomRight()),
            ).normalized()
            painter.setOpacity(0.55)
            painter.drawImage(target, self._mask_image)
            painter.setOpacity(1.0)

        for index, face in enumerate(self._faces):
            rect = self._face_view(face)
            if rect.isEmpty():
                continue
            selected = index in self._selected
            pen = QPen(_FACE_SELECTED if selected else _FACE_COLOR, 2.0)
            pen.setStyle(Qt.PenStyle.SolidLine if selected else Qt.PenStyle.DashLine)
            painter.setPen(pen)
            painter.setBrush(QColor(120, 255, 170, 28) if selected else Qt.BrushStyle.NoBrush)
            painter.drawRect(rect)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QColor(240, 250, 255, 210))
            label = QFont()
            label.setPixelSize(12)
            painter.setFont(label)
            painter.drawText(
                rect.adjusted(2, -16, 0, 0), Qt.AlignmentFlag.AlignLeft, f"人脸 {index + 1}"
            )

        box = self._box_view()
        if box is not None and not box.isEmpty():
            painter.setPen(QPen(_BOX_COLOR, 1.8, Qt.PenStyle.DashLine))
            painter.setBrush(QColor(255, 214, 110, 24))
            painter.drawRect(box)

        if self._hint:
            painter.setPen(QColor(238, 244, 253, 220))
            font = QFont()
            font.setPixelSize(14)
            painter.setFont(font)
            hint_rect = QRectF(16, 12, self.width() - 32, 24)
            painter.drawText(hint_rect, Qt.AlignmentFlag.AlignCenter, self._hint)
        if self._coverage:
            painter.setPen(QColor(160, 200, 255, 200))
            small = QFont()
            small.setPixelSize(12)
            painter.setFont(small)
            painter.drawText(
                QRectF(16, 36, self.width() - 32, 20),
                Qt.AlignmentFlag.AlignCenter,
                f"主体约占画面 {self._coverage * 100:.0f}%",
            )
        painter.end()
