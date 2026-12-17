"""SCRFD face detector: a small, accurate ONNX model run with onnxruntime.

SCRFD (Sample and Computation Redistribution for Efficient Face Detection)
trade a few megabytes for accuracy that is far beyond Haar cascades, including
on distant faces in group photos. The model ships with the application; the
ONNX runtime is an optional dependency, and everything here degrades to None
when it is missing so the caller can fall back to the next detector.

The post-processing mirrors InsightFace's reference implementation
(``python-package/insightface/model_zoo/scrfd.py``): the network regresses
``ltrb`` distances from a stride-scaled anchor centre, scores come straight from
each pyramid level, and non-maximum suppression runs over the merged boxes.
"""

from __future__ import annotations

import logging
from pathlib import Path

import numpy as np
from PySide6.QtCore import QRect
from PySide6.QtGui import QImage

from app.core.faces import Face
from app.utils.paths import resource_path

logger = logging.getLogger(__name__)

MODEL_RELATIVE = ("app", "resources", "models", "scrfd_10g.onnx")
INPUT_SIZE = 640
# The decoder is defined by the exported graph: three feature levels, two
# anchors per cell and a five-point landmark branch (nine outputs in total).
FEATURE_STRIDES = (8, 16, 32)
ANCHORS_PER_CELL = 2
FEATURE_MAP_COUNT = len(FEATURE_STRIDES)
INPUT_MEAN = 127.5
INPUT_STD = 128.0
# Masks, balaclavas and hands cover most of a face and push the score down far
# more than pose or lighting: on a five-character game screenshot the scores
# were 0.70, 0.64, 0.49, 0.46 and 0.30, so the old 0.6 cut silently dropped
# three of them. 0.25 keeps all five while the 25-face labelled set stays at
# precision 1.00 / recall 1.00 and the dog photo still yields no faces.
DEFAULT_THRESHOLD = 0.25
NMS_THRESHOLD = 0.4
# InsightFace treats faces smaller than 10% of the model input as noise.
MIN_FACE_FRACTION = 0.02

_SESSIONS: dict[str, object] = {}


def model_path() -> Path:
    return resource_path(*MODEL_RELATIVE)


def available() -> bool:
    """True when both the runtime and the bundled model are present."""
    if not Path(model_path()).is_file():
        return False
    try:
        import onnxruntime  # noqa: F401, PLC0415 - optional dependency
    except ImportError:
        return False
    return True


def _session():
    path = str(model_path())
    cached = _SESSIONS.get(path)
    if cached is not None:
        return cached
    import onnxruntime as ort  # noqa: PLC0415 - optional dependency

    options = ort.SessionOptions()
    # Keep the log quiet: the shipped graph trips a harmless initializer warning.
    options.log_severity_level = 3
    options.intra_op_num_threads = 1
    session = ort.InferenceSession(path, sess_options=options, providers=["CPUExecutionProvider"])
    _SESSIONS[path] = session
    return session


def _decode_boxes(points: np.ndarray, distances: np.ndarray) -> np.ndarray:
    """Anchor centres plus left/top/right/bottom distances give the box corners."""
    return np.stack(
        [
            points[:, 0] - distances[:, 0],
            points[:, 1] - distances[:, 1],
            points[:, 0] + distances[:, 2],
            points[:, 1] + distances[:, 3],
        ],
        axis=-1,
    )


def _anchor_centres(feature_size: int, stride: int) -> np.ndarray:
    centres = np.stack(np.mgrid[:feature_size, :feature_size][::-1], axis=-1).astype(np.float32)
    centres = (centres * stride).reshape(-1, 2)
    return np.stack([centres] * ANCHORS_PER_CELL, axis=1).reshape(-1, 2)


def _letterbox(image: QImage) -> tuple[np.ndarray, float]:
    """Resize into a square canvas while keeping the aspect ratio."""
    from app.core.faces import _to_array  # local import avoids a cycle

    rgb = np.clip(_to_array(image), 0.0, 1.0)
    pixels = (rgb * 255.0).astype(np.uint8)
    height, width = pixels.shape[:2]
    if height >= width:
        new_height = INPUT_SIZE
        new_width = max(1, int(round(INPUT_SIZE * width / height)))
    else:
        new_width = INPUT_SIZE
        new_height = max(1, int(round(INPUT_SIZE * height / width)))

    scale = new_height / height
    ys = np.clip((np.arange(new_height) / scale).astype(int), 0, height - 1)
    xs = np.clip((np.arange(new_width) / scale).astype(int), 0, width - 1)
    canvas = np.zeros((INPUT_SIZE, INPUT_SIZE, 3), dtype=np.uint8)
    canvas[:new_height, :new_width, :] = pixels[np.ix_(ys, xs)]
    return canvas, scale


def _nms(rows: list[tuple[float, QRect]]) -> list[tuple[float, QRect]]:
    kept: list[tuple[float, QRect]] = []
    for score, rect in rows:
        duplicate = False
        for _other_score, other in kept:
            intersection = rect.intersected(other)
            if intersection.isEmpty():
                continue
            inter = intersection.width() * intersection.height()
            union = rect.width() * rect.height() + other.width() * other.height() - inter
            if union > 0 and inter / union > NMS_THRESHOLD:
                duplicate = True
                break
        if not duplicate:
            kept.append((score, rect))
    return kept


def detect(image: QImage, threshold: float = DEFAULT_THRESHOLD) -> list[Face]:
    """Detect faces with SCRFD; returns boxes in image pixels."""
    if image.isNull():
        return []
    session = _session()
    input_name = session.get_inputs()[0].name
    canvas, scale = _letterbox(image)

    blob = ((canvas.astype(np.float32) - INPUT_MEAN) / INPUT_STD)[:, :, ::-1]
    blob = np.ascontiguousarray(blob.transpose(2, 0, 1)[None])
    outputs = session.run(None, {input_name: blob})

    rows: list[tuple[float, QRect]] = []
    for level, stride in enumerate(FEATURE_STRIDES):
        scores = outputs[level].reshape(-1)
        distances = outputs[level + FEATURE_MAP_COUNT].reshape(-1, 4) * stride
        centres = _anchor_centres(INPUT_SIZE // stride, stride)
        if centres.shape[0] != scores.shape[0]:
            raise RuntimeError(
                f"SCRFD anchor mismatch on stride {stride}: "
                f"{centres.shape[0]} centres vs {scores.shape[0]} scores"
            )
        boxes = _decode_boxes(centres, distances) / scale
        for index in np.flatnonzero(scores >= threshold):
            x1, y1, x2, y2 = boxes[index]
            rect = QRect(
                int(max(0.0, x1)),
                int(max(0.0, y1)),
                max(1, int(x2 - x1)),
                max(1, int(y2 - y1)),
            ).intersected(image.rect())
            if rect.width() < image.width() * MIN_FACE_FRACTION:
                continue
            rows.append((float(scores[index]), rect))

    rows.sort(key=lambda row: -row[0])
    return [Face(rect=rect, score=score, detector="scrfd") for score, rect in _nms(rows)]
