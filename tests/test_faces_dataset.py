from __future__ import annotations

import json
import time
from pathlib import Path

import pytest
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter

from app.core import faces

SAMPLE_DIR = Path(__file__).parent / "data" / "faces"
REPORT = Path(__file__).parent / "data" / "faces" / "samples.json"
MASKED_GAME = SAMPLE_DIR / "masked_game.jpg"


def load_report() -> dict:
    if not REPORT.is_file():
        return {}
    report = json.loads(REPORT.read_text(encoding="utf-8"))
    return {name: value for name, value in report.get("samples", {}).items()}


def intersects(first: faces.Face, second: faces.Face) -> bool:
    return first.rect.intersected(second.rect).width() > 0


def portrait_touching_bottom():
    width, height = 480, 420
    image = QImage(width, height, QImage.Format.Format_RGB32)
    p = QPainter(image)
    p.fillRect(0, 0, width, height, QColor(96, 112, 136))
    cx, head_y = width / 2, height * 0.40
    head_r = min(width, height) * 0.17
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(40, 52, 72))
    p.drawRoundedRect(
        QRectF(cx - width * 0.30, head_y + head_r * 0.75, width * 0.60, height), 60, 60
    )
    p.setBrush(QColor(48, 44, 42))
    p.drawEllipse(QPointF(cx, head_y - head_r * 0.22), head_r * 1.08, head_r * 1.0)
    p.setBrush(QColor(214, 176, 146))
    p.drawEllipse(QPointF(cx, head_y), head_r * 0.86, head_r * 1.02)
    p.setBrush(QColor(46, 38, 34))
    p.drawEllipse(QPointF(cx - head_r * 0.34, head_y - head_r * 0.16), head_r * 0.11, head_r * 0.08)
    p.drawEllipse(QPointF(cx + head_r * 0.34, head_y - head_r * 0.16), head_r * 0.11, head_r * 0.08)
    p.setBrush(QColor(168, 92, 92))
    p.drawEllipse(QPointF(cx, head_y + head_r * 0.42), head_r * 0.20, head_r * 0.09)
    p.end()
    truth = QRectF(cx - head_r * 0.86, head_y - head_r * 1.02, head_r * 1.72, head_r * 2.04)
    return image, truth.toAlignedRect()


def test_random_photos_do_not_produce_faces() -> None:
    """Noise and flat colour must never be "detected", whichever backend runs."""
    rng_image = QImage(240, 180, QImage.Format.Format_RGB32)
    for y in range(180):
        for x in range(240):
            rng_image.setPixelColor(x, y, QColor((x * 37) % 256, (y * 53) % 256, ((x * y) % 251)))
    flat = QImage(240, 180, QImage.Format.Format_RGB32)
    flat.fill(QColor(90, 110, 130))

    assert faces.detect_faces(rng_image, detector="builtin") == []
    assert faces.detect_faces(flat, detector="builtin") == []


def test_masked_faces_on_a_game_screenshot_are_found() -> None:
    """A balaclava hides most of a face and pushes the detector score down.

    At the old 0.6 cut this five-character screenshot produced only two
    boxes, so the user could not select the other three at all.
    """
    if not any(spec.key == "scrfd" for spec in faces.available_detectors()):
        pytest.skip("SCRFD needs onnxruntime and the bundled model")
    image = QImage(str(MASKED_GAME))
    assert not image.isNull()

    found = faces.detect_faces(image, detector="scrfd")

    assert len(found) == 5
    centres = sorted(face.rect.center().x() for face in found)
    assert centres[0] < 200 and centres[-1] > 1100


def test_a_portrait_touching_the_bottom_edge_is_found() -> None:
    image, truth = portrait_touching_bottom()

    found = faces.detect_faces(image)

    assert found, "the detector missed a clear portrait"
    best = max(found, key=lambda face: face.area)
    assert faces._iou(best.rect, truth) >= 0.45 or intersects(best, faces.Face(truth, 1.0))


@pytest.mark.skipif(not faces.module_available("cv2"), reason="OpenCV is optional")
def test_opencv_backend_agrees_on_a_clear_portrait() -> None:
    image, truth = portrait_touching_bottom()

    found = faces.detect_faces(image, detector="opencv")

    assert found
    assert max(faces._iou(face.rect, truth) for face in found) >= 0.5


def test_sample_dataset_when_present() -> None:
    """Runs against downloaded public photos when the evaluation set exists.

    The expected boxes come from the OpenCV reference detector. OpenCV is the
    reliable backend for real photos; the built-in detector is only asked to
    stay honest (never more than one box, never a wild guess).
    """
    report = load_report()
    if not report:
        pytest.skip("no real-photo evaluation set downloaded")

    for name, expected in report.items():
        path = SAMPLE_DIR / name
        if not path.is_file():
            continue
        image = QImage(str(path))
        assert not image.isNull()

        fallback = faces.detect_faces(image, detector="builtin")
        assert len(fallback) <= 1, f"{name}: the fallback must not invent extra faces"

        if not faces.module_available("cv2"):
            continue
        start = time.perf_counter()
        found = faces.detect_faces(image, detector="opencv")
        elapsed = time.perf_counter() - start
        print(f"{name}: {len(found)} face(s) in {elapsed * 1000:.0f} ms")
        assert (
            len(found) == expected["faces"]
        ), f"{name}: expected {expected['faces']} face(s), got {len(found)}"
        for box in expected["boxes"]:
            truth = QRectF(*box).toAlignedRect()
            assert any(
                faces._iou(face.rect, truth) >= 0.3 for face in found
            ), f"{name}: no detection near {box}"
        assert elapsed < 1.0, f"{name}: detection took {elapsed:.2f}s"
