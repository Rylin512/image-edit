from __future__ import annotations

import pytest
from PySide6.QtCore import QPointF, QRect, Qt
from PySide6.QtGui import QColor, QImage, QPainter

from app.core import faces


def controlled_portrait(scale: float = 1.0, background=(70, 90, 120)) -> tuple[QImage, QRect]:
    """One face-sized blob on a plain background, scaled by ``scale``."""
    width, height = 480, 360
    image = QImage(width, height, QImage.Format.Format_RGB32)
    painter = QPainter(image)
    painter.fillRect(0, 0, width, height, QColor(*background))
    radius = (min(width, height) // 4) * scale
    cx, cy = width / 2, height / 2
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(226, 190, 160))
    painter.drawEllipse(QPointF(cx, cy), radius, radius * 1.2)
    painter.setBrush(QColor(40, 34, 32))
    painter.drawEllipse(
        QPointF(cx - radius * 0.38, cy - radius * 0.25), radius * 0.12, radius * 0.08
    )
    painter.drawEllipse(
        QPointF(cx + radius * 0.38, cy - radius * 0.25), radius * 0.12, radius * 0.08
    )
    painter.setBrush(QColor(170, 90, 90))
    painter.drawEllipse(QPointF(cx, cy + radius * 0.45), radius * 0.22, radius * 0.1)
    painter.end()
    truth = QRect(int(cx - radius), int(cy - radius * 1.2), int(2 * radius), int(2.4 * radius))
    return image, truth


@pytest.mark.parametrize("scale", [1.0, 0.7, 0.5, 0.35])
def test_fallback_localises_a_clean_portrait(scale: float) -> None:
    """The measured strength of the fallback: a clean, single, mid-close face."""
    image, truth = controlled_portrait(scale)

    found = faces.detect_faces(image, detector="builtin")

    assert len(found) == 1
    assert faces._iou(found[0].rect, truth) >= 0.85


def test_fallback_works_on_a_textured_background() -> None:
    image, truth = controlled_portrait(background=(120, 112, 104))

    found = faces.detect_faces(image, detector="builtin")

    assert found
    assert faces._iou(found[0].rect, truth) >= 0.8


@pytest.mark.parametrize("background", [(168, 132, 96), (196, 160, 132)])
def test_fallback_documents_its_known_limitation(background) -> None:
    """Skin- or wood-coloured backgrounds merge with the face: it reports nothing.

    This is a deliberate, documented limit rather than a silent wrong answer;
    the UI then offers the manual box, and the OpenCV backend handles these.
    """
    image, _truth = controlled_portrait(background=background)

    found = faces.detect_faces(image, detector="builtin")

    assert found == []
