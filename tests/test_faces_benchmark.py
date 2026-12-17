from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path

import pytest
from PySide6.QtCore import QRect
from PySide6.QtGui import QImage

from app.core import faces

BENCH = Path(__file__).parent / "data" / "faces" / "bench"


def load_annotated() -> list[tuple[str, list[QRect]]]:
    """PASCAL VOC samples shipped with dlib, with their hand-labelled face boxes."""
    xml_path = BENCH / "testing.xml"
    if not xml_path.is_file():
        return []
    root = ET.parse(xml_path).getroot()
    samples: list[tuple[str, list[QRect]]] = []
    for node in root.iter("image"):
        name = node.get("file")
        if not (BENCH / name).is_file():
            continue
        boxes = [
            QRect(int(b.get("left")), int(b.get("top")), int(b.get("width")), int(b.get("height")))
            for b in node.iter("box")
        ]
        samples.append((name, boxes))
    return samples


def score(backend: str) -> tuple[int, int, int]:
    detected = matched = annotated = 0
    for name, truths in load_annotated():
        image = QImage(str(BENCH / name))
        found = faces.detect_faces(image, detector=backend)
        detected += len(found)
        annotated += len(truths)
        matched += sum(
            1 for truth in truths if any(faces._iou(face.rect, truth) >= 0.4 for face in found)
        )
    return detected, matched, annotated


@pytest.mark.skipif(not faces.module_available("cv2"), reason="OpenCV is optional")
def test_opencv_quality_on_labelled_photos() -> None:
    """Regression floor measured on the labelled VOC sample set (25 faces)."""
    detected, matched, annotated = score("opencv")

    precision = matched / detected if detected else 0.0
    recall = matched / annotated if annotated else 0.0
    print(f"opencv: detected={detected} matched={matched} annotated={annotated}")
    print(f"        precision={precision:.2f} recall={recall:.2f}")

    assert annotated >= 20
    assert recall >= 0.85, f"recall dropped to {recall:.2f}"
    assert precision >= 0.80, f"precision dropped to {precision:.2f}"


def test_scrfd_quality_on_labelled_photos() -> None:
    """A lower score cut for masks must not cost precision on ordinary faces."""
    if not any(spec.key == "scrfd" for spec in faces.available_detectors()):
        pytest.skip("SCRFD needs onnxruntime and the bundled model")
    detected, matched, annotated = score("scrfd")

    precision = matched / detected if detected else 0.0
    recall = matched / annotated if annotated else 0.0
    print(f"scrfd: detected={detected} matched={matched} annotated={annotated}")
    print(f"       precision={precision:.2f} recall={recall:.2f}")

    assert annotated >= 20
    assert recall >= 0.95, f"recall dropped to {recall:.2f}"
    assert precision >= 0.95, f"precision dropped to {precision:.2f}"


def test_fallback_never_floods_the_result() -> None:
    """The built-in detector is allowed to miss faces, never to invent a crowd."""
    for name, truths in load_annotated():
        image = QImage(str(BENCH / name))
        found = faces.detect_faces(image, detector="builtin")
        assert len(found) <= 1, f"{name}: fallback returned {len(found)} boxes"
        # Reporting nothing is acceptable (the UI then offers the manual box);
        # reporting a box that lands on no face at all is not.
        for face in found:
            best = max((faces._iou(face.rect, truth) for truth in truths), default=0.0)
            assert best >= 0.2, f"{name}: fallback box is far from every face ({best:.2f})"


def test_no_faces_in_dog_photo() -> None:
    path = BENCH / "dogs.jpg"
    if not path.is_file():
        pytest.skip("sample not downloaded")
    image = QImage(str(path))

    assert faces.detect_faces(image, detector="builtin") == []
