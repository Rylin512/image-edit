from __future__ import annotations

import numpy as np
import pytest
from PySide6.QtCore import QPointF, QRect, Qt
from PySide6.QtGui import QColor, QImage, QLinearGradient, QPainter

from app.core import cutout, faces


def circle_image(
    width: int = 240,
    height: int = 180,
    *,
    background=(70, 90, 120),
    subject=(226, 190, 160),
    radius: float = 0.24,
    gradient: bool = False,
) -> QImage:
    image = QImage(width, height, QImage.Format.Format_RGB32)
    painter = QPainter(image)
    if gradient:
        shade = QLinearGradient(0, 0, width, height)
        shade.setColorAt(0.0, QColor(60, 85, 120))
        shade.setColorAt(1.0, QColor(95, 120, 150))
        painter.fillRect(0, 0, width, height, shade)
    else:
        painter.fillRect(0, 0, width, height, QColor(*background))
    painter.setBrush(QColor(*subject))
    painter.setPen(Qt.PenStyle.NoPen)
    r = min(width, height) * radius
    painter.drawEllipse(QPointF(width / 2, height / 2), r, r)
    painter.end()
    return image


def portrait(width: int = 480, height: int = 360, offset_x: float = 0.0) -> QImage:
    """A face-like blob: light skin, two dark eyes and a mouth."""
    image = QImage(width, height, QImage.Format.Format_RGB32)
    painter = QPainter(image)
    painter.fillRect(0, 0, width, height, QColor(70, 90, 120))
    r = min(width, height) // 4
    cx, cy = width / 2 + offset_x, height / 2
    painter.setBrush(QColor(226, 190, 160))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.drawEllipse(QPointF(cx, cy), r, r * 1.2)
    painter.setBrush(QColor(40, 34, 32))
    painter.drawEllipse(QPointF(cx - r * 0.38, cy - r * 0.25), r * 0.12, r * 0.08)
    painter.drawEllipse(QPointF(cx + r * 0.38, cy - r * 0.25), r * 0.12, r * 0.08)
    painter.setBrush(QColor(170, 90, 90))
    painter.drawEllipse(QPointF(cx, cy + r * 0.45), r * 0.22, r * 0.1)
    painter.end()
    return image


# -- faces -------------------------------------------------------------------
def test_detects_a_single_face() -> None:
    found = faces.detect_faces(portrait())

    assert len(found) == 1
    assert found[0].score > 0.4


def test_detects_two_faces() -> None:
    image = QImage(960, 360, QImage.Format.Format_RGB32)
    painter = QPainter(image)
    painter.drawImage(0, 0, portrait(480, 360, offset_x=-90))
    painter.drawImage(480, 0, portrait(480, 360, offset_x=90))
    painter.end()

    # The fallback detector deliberately reports a single best face; multi-face
    # results come from the OpenCV backend, which is optional. Ask for it
    # explicitly so a higher-priority detector (SCRFD) cannot change the count.
    if not faces.module_available("cv2"):
        pytest.skip("multi-face detection needs the optional OpenCV backend")
    if faces._haar_cascade() is None:
        pytest.skip("OpenCV Haar cascade is not available in this build")
    found = faces.detect_faces(image, detector="opencv")

    assert len(found) == 2


def test_fallback_reports_a_single_best_face() -> None:
    image = QImage(960, 360, QImage.Format.Format_RGB32)
    painter = QPainter(image)
    painter.drawImage(0, 0, portrait(480, 360, offset_x=-90))
    painter.drawImage(480, 0, portrait(480, 360, offset_x=90))
    painter.end()

    found = faces.detect_faces(image, detector="builtin")

    assert len(found) <= 1


def test_no_faces_in_a_plain_background() -> None:
    image = QImage(240, 180, QImage.Format.Format_RGB32)
    image.fill(QColor(70, 90, 120))

    assert faces.detect_faces(image) == []


def test_face_boxes_stay_inside_the_image() -> None:
    found = faces.detect_faces(portrait())

    assert found
    for face in found:
        assert (
            face.rect.intersected(QImage(480, 360, QImage.Format.Format_RGB32).rect()) == face.rect
        )


def test_primary_face_and_union_rect() -> None:
    image = QImage(400, 300, QImage.Format.Format_RGB32)
    small = faces.Face(QRect(10, 10, 40, 40), 0.9)
    large = faces.Face(QRect(200, 120, 90, 90), 0.7)

    assert faces.primary_face([small, large]) is large
    assert faces.primary_face([]) is None
    box = faces.union_rect([small, large], image, padding=0.0)
    assert box.contains(QRect(200, 120, 90, 90))


# -- cut-out -----------------------------------------------------------------
def test_segment_keeps_the_subject_and_drops_the_background() -> None:
    image = circle_image()
    mask = cutout.segment_subject(image)

    height, width = mask.data.shape
    assert mask.data[height // 2, width // 2] == 255
    assert mask.data[2, 2] == 0
    assert 0.10 < mask.coverage < 0.30


def test_threshold_moves_the_edge_on_a_gradient() -> None:
    image = circle_image(gradient=True)

    loose = cutout.segment_subject(image, cutout.SegmentOptions(threshold=0.2))
    tight = cutout.segment_subject(image, cutout.SegmentOptions(threshold=0.6))

    assert loose.coverage >= tight.coverage
    assert loose.coverage_rect.contains(tight.coverage_rect)


def test_invert_swaps_the_regions() -> None:
    image = circle_image()

    normal = cutout.segment_subject(image)
    inverted = cutout.segment_subject(image, cutout.SegmentOptions(invert=True))

    assert abs(normal.coverage + inverted.coverage - 1.0) < 0.02


def test_apply_mask_makes_the_background_transparent() -> None:
    image = circle_image()
    mask = cutout.segment_subject(image)

    result = cutout.apply_mask(image, mask)

    assert result.hasAlphaChannel()
    height, width = result.height(), result.width()
    assert result.pixelColor(1, 1).alpha() == 0
    assert result.pixelColor(width // 2, height // 2).alpha() == 255


def test_apply_mask_keeps_existing_transparency() -> None:
    image = QImage(120, 90, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(QColor(200, 60, 60, 0))

    mask = cutout.Mask(
        data=np.full((90, 120), 255, dtype=np.uint8),
        coverage=1.0,
        coverage_rect=QRect(0, 0, 120, 90),
    )
    result = cutout.apply_mask(image, mask)

    assert result.pixelColor(10, 10).alpha() == 0


def test_largest_component_matches_brute_force() -> None:
    rng = np.random.default_rng(5)
    for _ in range(40):
        height, width = int(rng.integers(2, 14)), int(rng.integers(2, 14))
        mask = rng.random((height, width)) < 0.55
        expected = _brute_components(mask, min_share=0.02)
        assert np.array_equal(cutout.largest_component(mask), expected)


def test_largest_component_drops_specks_but_keeps_a_second_subject() -> None:
    mask = np.zeros((20, 40), dtype=bool)
    mask[2:18, 2:18] = True  # one subject
    mask[2:18, 20:36] = True  # a second, same size
    mask[0, 39] = True  # a speck

    kept = cutout.largest_component(mask)

    assert kept[5, 5] and kept[5, 25]
    assert not kept[0, 39]


def test_fill_holes_matches_brute_force() -> None:
    rng = np.random.default_rng(9)
    for _ in range(60):
        height, width = int(rng.integers(2, 12)), int(rng.integers(2, 12))
        mask = rng.random((height, width)) < 0.5
        assert np.array_equal(cutout.fill_holes(mask), _brute_holes(mask))


def _brute_largest(mask: np.ndarray) -> np.ndarray:
    return _brute_components(mask, min_share=0.02)


def _brute_components(mask: np.ndarray, min_share: float) -> np.ndarray:
    height, width = mask.shape
    seen = np.zeros_like(mask, dtype=bool)
    blobs: list[list[tuple[int, int]]] = []
    for start_y, start_x in zip(*np.nonzero(mask)):
        if seen[start_y, start_x]:
            continue
        stack = [(int(start_y), int(start_x))]
        seen[start_y, start_x] = True
        pixels = []
        while stack:
            y, x = stack.pop()
            pixels.append((y, x))
            for ny, nx in ((y - 1, x), (y + 1, x), (y, x - 1), (y, x + 1)):
                if 0 <= ny < height and 0 <= nx < width and mask[ny, nx] and not seen[ny, nx]:
                    seen[ny, nx] = True
                    stack.append((ny, nx))
        blobs.append(pixels)
    if not blobs:
        return np.zeros_like(mask)
    biggest = max(len(blob) for blob in blobs)
    out = np.zeros_like(mask)
    for blob in blobs:
        if len(blob) >= biggest * min_share:
            for py, px in blob:
                out[py, px] = True
    return out


def _brute_holes(mask: np.ndarray) -> np.ndarray:
    height, width = mask.shape
    background = ~mask
    seen = np.zeros_like(mask, dtype=bool)
    stack: list[tuple[int, int]] = []

    def push(y: int, x: int) -> None:
        if background[y, x] and not seen[y, x]:
            seen[y, x] = True
            stack.append((y, x))

    for x in range(width):
        push(0, x)
        push(height - 1, x)
    for y in range(height):
        push(y, 0)
        push(y, width - 1)
    while stack:
        y, x = stack.pop()
        for ny, nx in ((y - 1, x), (y + 1, x), (y, x - 1), (y, x + 1)):
            if 0 <= ny < height and 0 <= nx < width:
                push(ny, nx)
    return ~seen


def test_segment_rejects_an_empty_image() -> None:
    with pytest.raises(ValueError):
        cutout.segment_subject(QImage())
