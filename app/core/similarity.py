"""ORB feature matching for localised similarity (optional OpenCV backend).

Global perceptual hashes answer "is this the same image"; ORB answers "where in
the image", and keeps working when the copy was cropped, rotated, scaled or
mirrored. :func:`match_images` returns ``None`` when OpenCV is missing, so
callers can fall back to block hashing.
"""

from __future__ import annotations

from dataclasses import dataclass
from importlib.util import find_spec

import numpy as np
from PySide6.QtCore import QPointF, QRect, Qt
from PySide6.QtGui import QImage, QTransform


@dataclass(frozen=True)
class FeatureMatch:
    """Inlier keypoint pairs and the regions they cover."""

    pairs: list[tuple[QPointF, QPointF]]
    source_rect: QRect
    target_rect: QRect
    keypoints: int
    matched: int
    inliers: int
    mirrored: bool = False

    @property
    def score(self) -> float:
        return self.inliers / self.matched if self.matched else 0.0

    @property
    def confident(self) -> bool:
        """A conservative floor that separates real copies from coincidence."""
        return self.inliers >= 20 and self.score >= 0.15

    @property
    def weak(self) -> bool:
        """Some evidence of a local overlap, but not enough to conclude."""
        return not self.confident and self.inliers >= 8 and self.score >= 0.08


def available() -> bool:
    """Whether the optional OpenCV backend can be imported."""
    return find_spec("cv2") is not None


def _gray(image: QImage) -> np.ndarray:
    rgba = image.convertToFormat(QImage.Format.Format_RGBA8888)
    width, height = rgba.width(), rgba.height()
    raw = np.frombuffer(rgba.constBits(), dtype=np.uint8).reshape(height, rgba.bytesPerLine())
    grid = raw[:, : width * 4].reshape(height, width, 4)
    gray = 0.299 * grid[..., 0] + 0.587 * grid[..., 1] + 0.114 * grid[..., 2]
    return np.ascontiguousarray(gray.astype(np.uint8))


def _rect(points: np.ndarray, image: QImage, padding: int = 12) -> QRect:
    left = float(points[:, 0].min()) - padding
    top = float(points[:, 1].min()) - padding
    right = float(points[:, 0].max()) + padding
    bottom = float(points[:, 1].max()) + padding
    rect = QRect(int(left), int(top), int(right - left), int(bottom - top))
    return rect.intersected(image.rect())


def _match_pair(first: QImage, second: QImage, max_features: int) -> FeatureMatch | None:
    """One ORB/RANSAC pass in the orientation the images are given in."""
    import cv2  # noqa: PLC0415 - optional dependency, imported on demand

    orb = cv2.ORB_create(nfeatures=max_features)
    keypoints_first, descriptors_first = orb.detectAndCompute(_gray(first), None)
    keypoints_second, descriptors_second = orb.detectAndCompute(_gray(second), None)
    if (
        descriptors_first is None
        or descriptors_second is None
        or len(keypoints_first) < 4
        or len(keypoints_second) < 4
    ):
        return None

    matcher = cv2.BFMatcher(cv2.NORM_HAMMING, crossCheck=True)
    matches = sorted(matcher.match(descriptors_first, descriptors_second), key=lambda m: m.distance)
    matches = matches[:200]
    matched = len(matches)
    if matched < 4:
        return None

    source_points = np.float32([keypoints_first[m.queryIdx].pt for m in matches]).reshape(-1, 1, 2)
    target_points = np.float32([keypoints_second[m.trainIdx].pt for m in matches]).reshape(-1, 1, 2)
    _homography, mask = cv2.findHomography(source_points, target_points, cv2.RANSAC, 5.0)
    if mask is None:
        return None
    inliers = int(mask.sum())
    if inliers < 4:
        return None

    pairs: list[tuple[QPointF, QPointF]] = []
    source_inliers: list[tuple[float, float]] = []
    target_inliers: list[tuple[float, float]] = []
    for (source_point, target_point), keep in zip(
        zip(source_points.reshape(-1, 2), target_points.reshape(-1, 2)), mask.ravel()
    ):
        if not keep:
            continue
        source_xy = (float(source_point[0]), float(source_point[1]))
        target_xy = (float(target_point[0]), float(target_point[1]))
        pairs.append((QPointF(*source_xy), QPointF(*target_xy)))
        source_inliers.append(source_xy)
        target_inliers.append(target_xy)

    return FeatureMatch(
        pairs=pairs,
        source_rect=_rect(np.array(source_inliers), first),
        target_rect=_rect(np.array(target_inliers), second),
        keypoints=min(len(keypoints_first), len(keypoints_second)),
        matched=matched,
        inliers=inliers,
    )


def _unmirror(result: FeatureMatch, width: int) -> FeatureMatch:
    """Map a match found on a horizontally flipped target back to the original."""
    pairs = [
        (source, QPointF(width - 1 - target.x(), target.y())) for source, target in result.pairs
    ]
    rect = result.target_rect
    mapped = QRect(width - rect.x() - rect.width(), rect.y(), rect.width(), rect.height())
    return FeatureMatch(
        pairs=pairs,
        source_rect=result.source_rect,
        target_rect=mapped,
        keypoints=result.keypoints,
        matched=result.matched,
        inliers=result.inliers,
        mirrored=True,
    )


def match_images(first: QImage, second: QImage, max_features: int = 1500) -> FeatureMatch | None:
    """Return robust ORB correspondences, retrying the target mirrored.

    ORB descriptors are not reflection-invariant, so a mirrored copy matches
    poorly in the original orientation; flipping the target and mapping the
    result back recovers it.
    """
    if first.isNull() or second.isNull() or not available():
        return None

    best = _match_pair(first, second, max_features)
    if best is not None and best.confident:
        return best

    mirrored_second = second.transformed(
        QTransform().scale(-1, 1), Qt.TransformationMode.FastTransformation
    )
    flipped = _match_pair(first, mirrored_second, max_features)
    if flipped is not None:
        flipped = _unmirror(flipped, second.width())
        # Only prefer the mirrored pass when it is clearly better; otherwise
        # random extra inliers on unrelated images would upgrade the verdict.
        if best is None or (flipped.inliers >= best.inliers + 10 and flipped.score >= 0.15):
            best = flipped
    return best
