from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QImage, QTransform

from app.core.similarity import FeatureMatch, available, match_images

pytestmark = pytest.mark.skipif(not available(), reason="OpenCV is an optional dependency")

PORTRAITS = Path(__file__).parent / "data" / "faces" / "portraits"


def test_cropped_copy_is_matched() -> None:
    image = QImage(str(PORTRAITS / "portrait_01.jpg"))
    assert not image.isNull()
    cropped = image.copy(QRect(60, 60, image.width() - 120, image.height() - 120))

    result = match_images(image, cropped)

    assert result is not None
    assert result.confident
    assert result.inliers >= 20


def test_rotated_copy_is_matched() -> None:
    image = QImage(str(PORTRAITS / "portrait_01.jpg"))
    rotated = image.transformed(QTransform().rotate(90))

    result = match_images(image, rotated)

    assert result is not None
    assert result.confident


def test_unrelated_images_are_not_confident() -> None:
    first = QImage(str(PORTRAITS / "portrait_01.jpg"))
    second = QImage(str(PORTRAITS / "portrait_02.jpg"))

    result = match_images(first, second)

    assert result is None or not result.confident


def test_mirrored_copy_is_matched_after_the_fallback() -> None:
    image = QImage(str(PORTRAITS / "portrait_01.jpg"))
    mirrored = image.transformed(
        QTransform().scale(-1, 1), Qt.TransformationMode.FastTransformation
    )

    result = match_images(image, mirrored)

    assert result is not None
    assert result.confident
    assert result.mirrored


def test_confidence_tiers() -> None:
    strong = FeatureMatch([], QRect(), QRect(), 100, 100, 30)
    assert strong.confident
    assert not strong.weak

    weak = FeatureMatch([], QRect(), QRect(), 100, 100, 12)
    assert not weak.confident
    assert weak.weak

    none = FeatureMatch([], QRect(), QRect(), 100, 100, 3)
    assert not none.confident
    assert not none.weak
