"""Face detection with a small, dependency-free detector.

Two detectors share one registry, mirroring the decoder/encoder plugins:

* ``matrix`` runs OpenCV's Haar cascade through ``cv2.CascadeClassifier`` when
  OpenCV is installed. It is the most accurate and fastest option.
* ``builtin`` is always available. It finds skin-like blobs, scores each blob
  with the classical eye / mouth brightness structure every face has, and
  refines the box. It is deliberately conservative: a missed face is better
  than a wrong crop, and the manual box tool covers the rest.

The UI only ever talks to :func:`detect_faces`, which picks the best detector,
clusters duplicate boxes and clamps everything to the image bounds.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass

import numpy as np
from PySide6.QtCore import QRect
from PySide6.QtGui import QImage

from app.core import depth
from app.core.formats import module_available

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Face:
    """One detected face in image pixels, plus the confidence that found it."""

    rect: QRect
    score: float
    detector: str = "builtin"

    @property
    def area(self) -> int:
        return self.rect.width() * self.rect.height()

    def padded(self, image: QRect, factor: float = 0.18) -> QRect:
        """The face grown by ``factor`` on every side, clamped to ``image``."""
        grow_x = round(self.rect.width() * factor)
        grow_y = round(self.rect.height() * factor)
        grown = QRect(
            self.rect.x() - grow_x,
            self.rect.y() - grow_y,
            self.rect.width() + 2 * grow_x,
            self.rect.height() + 2 * grow_y,
        )
        return grown.intersected(image)


@dataclass(frozen=True)
class FaceDetectorSpec:
    """A face-detection plugin: which module it needs and how to run it.

    ``is_available`` lets a backend check more than an import (SCRFD also needs
    its bundled model file); when unset, only ``module`` is checked.
    """

    key: str
    label: str
    detect: "FaceDetectorCallable"
    module: str = ""
    hint: str = ""
    priority: int = 0
    is_available: Callable[[], bool] | None = None


FaceDetectorCallable = object  # documented for readers; see _DETECTORS below

_DETECTORS: dict[str, FaceDetectorSpec] = {}

# Detection runs on a reduced image: faces are large features and a 640 px
# longest side keeps a 12 MP photo under a few milliseconds of resizing.
DETECTION_LIMIT = 640
MIN_FACE_FRACTION = 0.035  # of the shorter side
MAX_FACE_FRACTION = 0.95
# A blob must show the eye/bridge/mouth layout to pass. The floor is high on
# purpose: SCRFD is the primary detector now, and the fallback should stay
# silent rather than guess when it is not sure.
FACE_STRUCTURE_FLOOR = 0.62
# Blobs whose height is this much larger than their width are a face plus a
# neck or shoulder; keep only the head portion.
HEAD_SHRINK_RATIO = 1.35
# The fallback detector trusts only reasonably compact, skin-coloured regions;
# a busier picture then yields nothing rather than invented faces.
SKIN_FILL_FLOOR = 0.42
# Without a trained classifier the fallback can only claim one confident face.
FALLBACK_MAX_FACES = 1


def _region_mean(rgb: np.ndarray, mask: np.ndarray, x: int, y: int, w: int, h: int) -> np.ndarray:
    """Mean colour of the skin pixels inside one component's box."""
    box_mask = mask[y : y + h, x : x + w]
    pixels = rgb[y : y + h, x : x + w][box_mask]
    return pixels.mean(axis=0)


def _plausible_skin(colour: np.ndarray) -> bool:
    r, g, b = float(colour[0]) * 255.0, float(colour[1]) * 255.0, float(colour[2]) * 255.0
    y = 0.299 * r + 0.587 * g + 0.114 * b
    cb = 128.0 - 0.168736 * r - 0.331264 * g + 0.5 * b
    cr = 128.0 + 0.5 * r - 0.418688 * g - 0.081312 * b
    return (
        (77.0 <= cb <= 127.0 or 85.0 <= cb <= 135.0)
        and 133.0 <= cr <= 180.0
        and 45.0 <= y <= 245.0
        and r > g > b
    )


# ---------------------------------------------------------------------------
# internal helpers
# ---------------------------------------------------------------------------
def _to_array(image: QImage) -> np.ndarray:
    """RGB float32 in 0..1, upright, from 8-bit or 16-bit images."""
    if depth.is_deep(image):
        # Reuse the document's own conversion so channel order can never drift.
        rgb, _alpha = depth.to_float(image)
        return rgb
    rgba = image.convertToFormat(QImage.Format.Format_RGBA8888)
    width, height = rgba.width(), rgba.height()
    raw = np.frombuffer(rgba.constBits(), dtype=np.uint8)
    return (
        raw.reshape(height, rgba.bytesPerLine())[:, : width * 4]
        .reshape(height, width, 4)[..., :3]
        .astype(np.float32)
        / 255.0
    )


def _downscale(rgb: np.ndarray, limit: int = DETECTION_LIMIT) -> tuple[np.ndarray, float]:
    height, width = rgb.shape[:2]
    longest = max(width, height)
    if longest <= limit:
        return rgb, 1.0
    scale = limit / longest
    small_w = max(1, round(width * scale))
    small_h = max(1, round(height * scale))
    rows = (np.arange(small_h) * (height / small_h)).astype(np.intp)
    cols = (np.arange(small_w) * (width / small_w)).astype(np.intp)
    return rgb[rows][:, cols], scale


def _skin_mask(rgb: np.ndarray) -> np.ndarray:
    """Chrominance test for skin tones, tolerant of lighting and saturation.

    YCbCr holds up far better than RGB across bright, dim and warm light, and
    the daytime/evening ranges below cover the usual skin, warts and all.
    """
    r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
    y = 0.299 * r + 0.587 * g + 0.114 * b
    cb = 128.0 - 0.168736 * r * 255.0 - 0.331264 * g * 255.0 + 0.5 * b * 255.0
    cr = 128.0 + 0.5 * r * 255.0 - 0.418688 * g * 255.0 - 0.081312 * b * 255.0
    daylight = (cb >= 77) & (cb <= 127) & (cr >= 133) & (cr <= 173)
    evening = (cb >= 85) & (cb <= 135) & (cr >= 140) & (cr <= 180) & (y > 40)
    return daylight | evening


def _dilate(mask: np.ndarray) -> np.ndarray:
    padded = np.pad(mask, 1, mode="constant", constant_values=False)
    height, width = mask.shape
    out = mask.copy()
    for dy in range(3):
        for dx in range(3):
            out |= padded[dy : dy + height, dx : dx + width]
    return out


def _erode(mask: np.ndarray) -> np.ndarray:
    padded = np.pad(mask, 1, mode="constant", constant_values=False)
    height, width = mask.shape
    out = mask.copy()
    for dy in range(3):
        for dx in range(3):
            out &= padded[dy : dy + height, dx : dx + width]
    return out


def _connected_components(mask: np.ndarray) -> list[tuple[int, int, int, int, int]]:
    """Label 4-connected regions; returns (x, y, w, h, pixels) per component.

    Implemented as a two-pass union-find so it stays fast without SciPy and
    keeps memory at one int32 array for the label map.
    """
    height, width = mask.shape
    labels = np.zeros((height, width), dtype=np.int32)
    parent = [0]

    def find(index: int) -> int:
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    current = 0
    for y in range(height):
        row = mask[y]
        for x in np.flatnonzero(row):
            left = labels[y, x - 1] if x > 0 else 0
            up = labels[y - 1, x] if y > 0 else 0
            if left and up and left != up:
                root_left, root_up = find(int(left)), find(int(up))
                parent[root_up] = root_left
                labels[y, x] = root_left
            elif left or up:
                labels[y, x] = find(int(left or up))
            else:
                current += 1
                parent.append(current)
                labels[y, x] = current

    if current == 0:
        return []
    flat = labels.ravel()
    roots = np.array([find(int(label)) if label else 0 for label in range(current + 1)])
    flat = roots[flat]
    labels = flat.reshape(labels.shape)

    boxes: list[tuple[int, int, int, int, int]] = []
    for index in range(1, current + 1):
        ys, xs = np.nonzero(labels == index)
        if ys.size < 64:
            continue
        boxes.append(
            (
                int(xs.min()),
                int(ys.min()),
                int(xs.max() - xs.min() + 1),
                int(ys.max() - ys.min() + 1),
                int(ys.size),
            )
        )
    return boxes


def _ngf(grid: np.ndarray) -> np.ndarray:
    """Zero-mean unit-variance features so brightness cancels out."""
    centred = grid - grid.mean(axis=1, keepdims=True)
    norm = np.sqrt((centred**2).sum(axis=1, keepdims=True)) + 1e-6
    return centred / norm


def _structure_score(rgb: np.ndarray, box: QRect) -> float:
    """How much the patch looks like a face: two dark eyes and a mouth.

    Every real face has this layout, while hands, walls and wooden furniture —
    the usual skin-coloured false positives — do not. Each cue is a ratio, so
    the score does not depend on the absolute brightness of the picture.
    """
    x, y, w, h = box.x(), box.y(), box.width(), box.height()
    if w < 12 or h < 12:
        return 0.0
    patch = rgb[y : y + h, x : x + w]
    grey = patch.mean(axis=2)
    if grey.shape[0] < 8 or grey.shape[1] < 8:
        return 0.0

    def mean_at(cy: float, cx: float, half: float) -> float:
        y0 = max(0, int((cy - half) * h))
        y1 = min(h, max(y0 + 1, int((cy + half) * h) + 1))
        x0 = max(0, int((cx - half) * w))
        x1 = min(w, max(x0 + 1, int((cx + half) * w) + 1))
        return float(grey[y0:y1, x0:x1].mean())

    eye_y, cheek_y = 0.36, 0.55
    left_eye = mean_at(eye_y, 0.30, 0.07)
    right_eye = mean_at(eye_y, 0.70, 0.07)
    cheeks = mean_at(cheek_y, 0.30, 0.07) + mean_at(cheek_y, 0.70, 0.07)
    cheeks /= 2.0
    bridge = mean_at(cheek_y, 0.50, 0.06)
    forehead = mean_at(0.18, 0.50, 0.10)
    mouth = mean_at(0.76, 0.50, 0.09)

    eye_dark = 1.0 - (left_eye + right_eye) / 2.0 / max(cheeks, 1e-3)
    bridge_light = bridge / max(cheeks, 1e-3) - 1.0
    mouth_dark = 1.0 - mouth / max(forehead, 1e-3)
    symmetry = 1.0 - min(1.0, abs(left_eye - right_eye) / max(cheeks, 1e-3))

    score = 0.0
    score += 0.40 * min(1.0, max(0.0, eye_dark) * 6.0)
    score += 0.20 * min(1.0, max(0.0, bridge_light) * 10.0)
    score += 0.20 * min(1.0, max(0.0, mouth_dark) * 5.0)
    score += 0.20 * symmetry
    return float(min(1.0, max(0.0, score)))


def _merge_boxes(boxes: list[Face], iou_threshold: float = 0.25) -> list[Face]:
    """Drop duplicate detections from overlapping detectors or stages."""
    kept: list[Face] = []
    for face in sorted(boxes, key=lambda item: item.score * item.area, reverse=True):
        if any(_iou(face.rect, other.rect) > iou_threshold for other in kept):
            continue
        kept.append(face)
    return kept


def _iou(first: QRect, second: QRect) -> float:
    intersection = first.intersected(second)
    if intersection.isEmpty():
        return 0.0
    inter_area = intersection.width() * intersection.height()
    union = first.width() * first.height() + second.width() * second.height() - inter_area
    return inter_area / union if union else 0.0


def _bounds_for(image: QImage) -> tuple[int, int, int, int]:
    """Minimum and maximum face side in source pixels."""
    short = min(image.width(), image.height())
    return (
        max(16, round(short * MIN_FACE_FRACTION)),
        max(1, round(short * MAX_FACE_FRACTION)),
    )


def _clamp_box(x: int, y: int, w: int, h: int, image: QImage) -> QRect | None:
    rect = QRect(int(x), int(y), int(w), int(h)).intersected(image.rect())
    min_side, max_side = _bounds_for(image)
    if rect.width() < min_side or rect.height() < min_side:
        return None
    if rect.width() > max_side or rect.height() > max_side:
        return None
    ratio = rect.width() / max(1, rect.height())
    if not (0.55 <= ratio <= 1.9):
        return None
    return rect


# ---------------------------------------------------------------------------
# built-in detector
# ---------------------------------------------------------------------------
def _detect_builtin(image: QImage) -> list[Face]:
    rgb = _to_array(image)
    small, scale = _downscale(rgb)
    mask = _skin_mask(small)
    # A mild opening removes the one-pixel skin speckles that litter busy
    # photos; without it every speck becomes a component and slows the pass.
    mask = _erode(_dilate(mask))
    blocks = _connected_components(mask)
    blocks.sort(key=lambda block: block[4], reverse=True)
    min_side, max_side = _bounds_for(image)

    faces: list[Face] = []
    for x, y, w, h, _pixels in blocks:
        if w < min_side * scale or h < min_side * scale:
            continue
        # A real face covers a decent area; jumping out early keeps the scan
        # short because the blocks are sorted large first.
        if w * h < (min_side * scale) ** 2 * 2.4:
            break
        # A cluster is only a skin region when it is compact and skin-coloured
        # all the way through. Sparse pixels of a texture (grass, asphalt,
        # fabric) pass the per-pixel chroma test but fail this, which is the
        # main source of false positives in the fallback detector.
        fill = _pixels / float(w * h)
        if fill < SKIN_FILL_FLOOR:
            continue
        skin_mean = _region_mean(small, mask, x, y, w, h)
        if not _plausible_skin(skin_mean):
            continue
        # A face never fills the frame edge to edge: a component that large is
        # skin-coloured background (a wooden wall, a beach), not a person.
        if w * h > 0.55 * small.shape[0] * small.shape[1]:
            continue
        box = QRect(x, y, w, h)
        # A head joined to a neck or shoulder is much taller than wide: score
        # the whole blob and the upper (head) part, keep the better one.
        score = _structure_score(small, box)
        if h > w * HEAD_SHRINK_RATIO:
            head = QRect(x, y, w, min(h, round(w * 1.15)))
            head_score = _structure_score(small, head)
            if head_score > score:
                box, score = head, head_score
        if score < FACE_STRUCTURE_FLOOR:
            continue
        faces.append(
            Face(
                rect=QRect(
                    round(box.x() / scale),
                    round(box.y() / scale),
                    max(1, round(box.width() / scale)),
                    max(1, round(box.height() / scale)),
                ),
                score=score,
                detector="builtin",
            )
        )

    result = []
    for face in faces:
        clamped = _clamp_box(
            face.rect.x(), face.rect.y(), face.rect.width(), face.rect.height(), image
        )
        if clamped is not None:
            result.append(Face(clamped, face.score, face.detector))
    # The fallback only reports its single strongest detection: without a
    # trained classifier the runner-up boxes are usually skin-coloured details,
    # and a single wrong box is worse than none.
    result = _merge_boxes(result)
    if result:
        result = sorted(result, key=lambda face: face.area * face.score, reverse=True)[
            :FALLBACK_MAX_FACES
        ]
    return result


# ---------------------------------------------------------------------------
# OpenCV detector
# ---------------------------------------------------------------------------
_CASCADE_CACHE: dict[str, object] = {}


def _haar_cascade():
    """The first usable frontal-face cascade, loaded once per process.

    Loading the XML takes about two seconds; after that detection is tens of
    milliseconds, so the classifier is cached rather than rebuilt per call.
    """
    if "cascade" in _CASCADE_CACHE:
        return _CASCADE_CACHE["cascade"]
    import cv2  # noqa: PLC0415 - optional dependency, imported on demand

    cascade = None
    classifier = getattr(cv2, "CascadeClassifier", None)
    data_dir = getattr(getattr(cv2, "data", None), "haarcascades", "")
    for name in ("haarcascade_frontalface_default.xml", "haarcascade_frontalface_alt.xml"):
        if classifier is None or not data_dir:
            break
        candidate = classifier(data_dir + name)
        if not candidate.empty():
            cascade = candidate
            break
    _CASCADE_CACHE["cascade"] = cascade
    return cascade


def _detect_opencv(image: QImage) -> list[Face]:
    rgb = _to_array(image)
    small, scale = _downscale(rgb)
    grey = np.ascontiguousarray((small.mean(axis=2) * 255.0).round().clip(0, 255).astype(np.uint8))

    # Haar cascades moved to cv2.data in OpenCV 4 and are gone from some
    # headless builds of newer releases, so probe for them; a missing cascade
    # means "try the next detector" rather than an error shown to the user.
    cascade = _haar_cascade()
    if cascade is None:
        raise RuntimeError("no Haar cascade available in this OpenCV build")

    detections = cascade.detectMultiScale(
        grey,
        scaleFactor=1.1,
        minNeighbors=5,
        minSize=(24, 24),
        maxSize=(grey.shape[1], grey.shape[0]),
    )
    faces: list[Face] = []
    for x, y, w, h in detections:
        rect = _clamp_box(
            round(x / scale), round(y / scale), round(w / scale), round(h / scale), image
        )
        if rect is None:
            continue
        faces.append(Face(rect, 0.9, "opencv"))
    return _merge_boxes(faces)


# ---------------------------------------------------------------------------
# registry
# ---------------------------------------------------------------------------
def register_detector(spec: FaceDetectorSpec) -> None:
    _DETECTORS[spec.key] = spec


def unregister_detector(key: str) -> None:
    _DETECTORS.pop(key, None)


def detector_available(spec: FaceDetectorSpec) -> bool:
    if spec.is_available is not None:
        try:
            return bool(spec.is_available())
        except Exception:  # pragma: no cover - defensive
            logger.exception("Availability check for %s failed", spec.key)
            return False
    return module_available(spec.module)


def available_detectors() -> list[FaceDetectorSpec]:
    return [spec for spec in _DETECTORS.values() if detector_available(spec)]


def detect_faces(image: QImage, *, detector: str | None = None) -> list[Face]:
    """Detect faces, trying the best available detector first.

    Without ``detector`` every registered backend is tried from the highest
    priority down, and any backend failure falls through to the next one, so the
    feature can never take the application down. Naming a backend pins it: the
    result is that backend's alone, which is what the benchmarks need to measure
    one detector at a time.
    """
    if image.isNull():
        return []

    if detector is not None:
        spec = _DETECTORS.get(detector)
        if spec is None or not detector_available(spec):
            return []
        try:
            return spec.detect(image)
        except Exception:  # pragma: no cover - driver/module specific
            logger.exception("Face detector %s failed", spec.key)
            return []

    candidates = sorted(
        _DETECTORS.values(), key=lambda spec: (detector_available(spec), spec.priority)
    )
    candidates.reverse()

    for spec in candidates:
        if not detector_available(spec):
            continue
        try:
            faces = spec.detect(image)
        except Exception:  # pragma: no cover - driver/module specific
            logger.exception("Face detector %s failed; trying the next one", spec.key)
            continue
        if faces:
            return faces

    return _detect_builtin(image)


def primary_face(faces: list[Face]) -> Face | None:
    """The largest face, which is what "auto crop the subject" should centre on."""
    if not faces:
        return None
    return max(faces, key=lambda face: face.area)


def union_rect(faces: list[Face], image: QImage, padding: float = 0.25) -> QRect:
    """A box that contains every face, padded and clamped to the image."""
    if not faces:
        return image.rect()
    left = min(face.rect.left() for face in faces)
    top = min(face.rect.top() for face in faces)
    right = max(face.rect.right() for face in faces)
    bottom = max(face.rect.bottom() for face in faces)
    width, height = right - left + 1, bottom - top + 1
    grow_x = round(width * padding)
    grow_y = round(height * padding)
    return QRect(left - grow_x, top - grow_y, width + 2 * grow_x, height + 2 * grow_y).intersected(
        image.rect()
    )


def _detect_scrfd(image: QImage) -> list[Face]:
    from app.core import scrfd  # local import: onnxruntime stays optional

    return scrfd.detect(image)


def _scrfd_available() -> bool:
    from app.core import scrfd

    return scrfd.available()


def _register_builtins() -> None:
    # SCRFD first: a 16 MB bundled model whose accuracy on real photos is far
    # beyond the Haar cascade. It needs the optional onnxruntime package.
    register_detector(
        FaceDetectorSpec(
            "scrfd",
            "SCRFD (ONNX)",
            _detect_scrfd,
            module="onnxruntime",
            hint="pip install onnxruntime",
            priority=200,
            is_available=_scrfd_available,
        )
    )
    register_detector(
        FaceDetectorSpec(
            "opencv",
            "OpenCV Haar",
            _detect_opencv,
            module="cv2",
            hint="pip install opencv-contrib-python-headless",
            priority=100,
        )
    )
    register_detector(
        FaceDetectorSpec(
            "builtin",
            "内置检测器",
            _detect_builtin,
            priority=0,
        )
    )


_register_builtins()
