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


def test_naming_a_detector_pins_it() -> None:
    """Asking for one backend must not quietly return another one's faces.

    The auto path used to end in an unconditional built-in fallback, so a
    pinned detector that found nothing still produced a built-in guess, which is
    exactly what broke per-detector benchmarking.
    """
    image = portrait()
    for spec in faces.available_detectors():
        found = faces.detect_faces(image, detector=spec.key)
        assert all(face.detector == spec.key for face in found), spec.key


def test_unknown_detector_returns_nothing() -> None:
    assert faces.detect_faces(portrait(), detector="does-not-exist") == []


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

    # A weaker assertion passed even when the threshold was ignored entirely, so
    # this one requires the two masks to actually differ.
    assert loose.coverage > tight.coverage
    assert loose.coverage_rect.contains(tight.coverage_rect)
    assert not np.array_equal(loose.data, tight.data)


def test_a_flat_image_yields_an_empty_mask_instead_of_crashing() -> None:
    """A photo of a blank wall has no subject; it must not raise.

    The colour path took ``evidence[mask].min()`` over an all-False selection,
    which NumPy rejects with "zero-size array to reduction operation minimum".
    """
    for width, height, colour in (
        (1, 1, (10, 10, 10)),
        (2, 2, (200, 200, 200)),
        (200, 200, (37, 37, 37)),
        (1, 2000, (90, 90, 90)),
    ):
        image = QImage(width, height, QImage.Format.Format_RGB32)
        image.fill(QColor(*colour))
        mask = cutout.segment_subject(image, cutout.SegmentOptions(threshold=0.1))

        assert mask.empty or mask.coverage < 0.5
        assert mask.data.shape == (height, width)


def test_a_flat_image_has_no_subject_on_the_colour_path(monkeypatch) -> None:
    """The colour path normalises its score by the background spread, so a
    uniform frame used to score the whole picture as the subject. Force the
    colour path so the check runs even where the optional model is installed."""
    from app.core import matting

    monkeypatch.setattr(matting, "available", lambda: False)
    image = QImage(200, 200, QImage.Format.Format_RGB32)
    image.fill(QColor(37, 37, 37))

    mask = cutout.segment_subject(image, cutout.SegmentOptions(threshold=0.1))

    assert mask.empty or mask.coverage < 0.5
    assert mask.data.shape == (200, 200)


def test_a_huge_feather_radius_does_not_allocate_a_huge_buffer() -> None:
    """A radius of 1e9 asked NumPy for 149 GiB before producing the same blur
    that a full-image radius already gives."""
    alpha = np.random.default_rng(7).random((20, 30), dtype=np.float32)

    huge = cutout._feather(alpha, 10**9)
    full = cutout._feather(alpha, 30)

    assert huge.shape == alpha.shape
    assert np.allclose(huge, full, atol=1e-5)


def test_a_nan_threshold_falls_back_instead_of_selecting_nothing() -> None:
    """NaN compares false against every pixel, so it produced an empty mask
    that read as "no subject found" rather than a bad argument."""
    ramp = np.tile(np.linspace(0.0, 1.0, 200, dtype=np.float32), (100, 1))

    default = cutout.segment_from_alpha(ramp, cutout.SegmentOptions())
    nan = cutout.segment_from_alpha(ramp, cutout.SegmentOptions(threshold=float("nan")))

    assert nan.coverage == pytest.approx(default.coverage)
    assert np.array_equal(nan.data, default.data)


def test_the_saliency_threshold_is_honoured() -> None:
    """The model path must read the slider, not a hard-coded constant.

    It used to compare against ``matting.MASK_THRESHOLD`` directly, so every
    threshold produced the same mask while the README promised a live edge.
    A synthetic saliency map keeps the test independent of the model file.
    """
    ramp = np.tile(np.linspace(0.0, 1.0, 200, dtype=np.float32), (120, 1))

    loose = cutout.segment_from_alpha(ramp, cutout.SegmentOptions(threshold=0.2))
    tight = cutout.segment_from_alpha(ramp, cutout.SegmentOptions(threshold=0.8))

    assert loose.coverage > tight.coverage
    assert loose.coverage_rect.width() > tight.coverage_rect.width()


def test_feather_matches_a_full_2d_box_blur() -> None:
    """Security net for the separable rewrite: it must not change the result."""
    rng = np.random.default_rng(7)
    ramp = rng.random((24, 31)).astype(np.float32)
    for radius in (1, 2, 4):
        span = 2 * radius + 1
        expected = ramp
        for _ in range(2):
            padded = np.pad(expected, radius, mode="edge")
            height, width = expected.shape
            total = np.zeros_like(expected, dtype=np.float32)
            for dy in range(span):
                for dx in range(span):
                    total += padded[dy : dy + height, dx : dx + width]
            expected = total / (span * span)
        expected = np.clip(expected, 0.0, 1.0)
        assert cutout._feather(ramp, radius) == pytest.approx(expected, abs=1e-5)


def test_feather_leaves_a_zero_radius_untouched() -> None:
    mask = np.linspace(0.0, 1.0, 100, dtype=np.float32).reshape(10, 10)
    assert np.array_equal(cutout._feather(mask, 0), mask)


def test_segment_from_alpha_matches_segment_subject() -> None:
    """Retuning the threshold must reproduce the one-shot result exactly."""
    image = circle_image(gradient=True)
    alpha = cutout.salient_map(image)
    if alpha is None:
        pytest.skip("no saliency model installed")

    oneshot = cutout.segment_subject(image, cutout.SegmentOptions(threshold=0.42))
    reused = cutout.segment_from_alpha(alpha, cutout.SegmentOptions(threshold=0.42))

    assert np.array_equal(oneshot.data, reused.data)
    assert oneshot.coverage == pytest.approx(reused.coverage)


def test_apply_mask_rejects_a_mask_of_the_wrong_size() -> None:
    image = circle_image(240, 180)
    mask = cutout.Mask(np.full((90, 120), 255, dtype=np.uint8), 1.0, QRect(0, 0, 120, 90))

    with pytest.raises(ValueError, match="不一致"):
        cutout.apply_mask(image, mask)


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
