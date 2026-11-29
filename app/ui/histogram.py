"""A compact RGB histogram overlay drawn with QPainter.

The widget is a passive overlay: it never takes mouse input and only repaints
when a new image arrives, so it costs nothing while the user pans or zooms.
"""

from __future__ import annotations

import math

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

from app.core.image_ops import histogram

# Additive blending turns overlapping channels white, the usual histogram look.
_CHANNELS = (
    QColor(255, 107, 107),
    QColor(81, 207, 102),
    QColor(77, 171, 247),
)
_BACKGROUND = QColor(13, 15, 20, 210)
_BORDER = QColor("#2a3040")


class HistogramView(QWidget):
    """Draws the red, green and blue distribution of the current image."""

    PADDING = 9

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("histogram")
        self.setFixedSize(212, 104)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setToolTip("RGB 直方图")
        self._channels: tuple[list[int], list[int], list[int]] | None = None
        self.hide()

    def set_image(self, image: QImage | None) -> None:
        """Recompute the curves; ``None`` empties the panel."""
        self._channels = None if image is None or image.isNull() else histogram(image)
        self.update()

    # -- painting --------------------------------------------------------
    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        frame = QPainterPath()
        frame.addRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 8, 8)
        painter.fillPath(frame, _BACKGROUND)
        painter.setPen(QPen(_BORDER, 1.0))
        painter.drawPath(frame)

        area = QRectF(self.rect()).adjusted(
            self.PADDING, self.PADDING, -self.PADDING, -self.PADDING
        )
        self._draw_grid(painter, area)

        if self._channels is not None:
            peak = max(max(channel) for channel in self._channels)
            if peak > 0:
                self._draw_channels(painter, area, peak)
        painter.end()

    def _draw_grid(self, painter: QPainter, area: QRectF) -> None:
        painter.setPen(QPen(QColor(255, 255, 255, 18), 1.0))
        for step in (1, 2, 3):
            y = area.top() + area.height() * step / 4
            painter.drawLine(area.left(), y, area.right(), y)

    def _draw_channels(self, painter: QPainter, area: QRectF, peak: int) -> None:
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Plus)
        painter.setPen(Qt.PenStyle.NoPen)

        last_index = len(self._channels[0]) - 1
        for channel, base in zip(self._channels, _CHANNELS):
            curve = QPainterPath()
            curve.moveTo(area.left(), area.bottom())
            for index, count in enumerate(channel):
                x = area.left() + area.width() * index / last_index
                # Square root keeps a single dominant spike from flattening the
                # rest of the curve into the baseline.
                height = math.sqrt(count / peak) * area.height()
                curve.lineTo(x, area.bottom() - height)
            curve.lineTo(area.right(), area.bottom())
            curve.closeSubpath()

            color = QColor(base)
            color.setAlpha(110)
            painter.fillPath(curve, color)

        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
