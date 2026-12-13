"""Perceptual hashing (DCT-based) for near-duplicate detection.

Pure ``QImage -> int`` helpers: no widgets, no document state. The 64-bit hash
is stable under re-encoding, resizing and small brightness changes, which is
what makes it useful for duplicate/near-duplicate grouping.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QImage, QTransform

DEFAULT_SIZE = 8
DEFAULT_FACTOR = 4


def _gray(image: QImage, size: int) -> np.ndarray:
    """Downscale to ``size`` square and return a float grayscale array."""
    scaled = image.convertToFormat(QImage.Format.Format_RGBA8888).scaled(
        size,
        size,
        Qt.AspectRatioMode.IgnoreAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )
    width, height = scaled.width(), scaled.height()
    raw = np.frombuffer(scaled.constBits(), dtype=np.uint8).reshape(height, scaled.bytesPerLine())
    grid = raw[:, : width * 4].reshape(height, width, 4).astype(np.float64)
    return 0.299 * grid[..., 0] + 0.587 * grid[..., 1] + 0.114 * grid[..., 2]


def _dct2(block: np.ndarray) -> np.ndarray:
    """2-D DCT-II on a square float block (small blocks only)."""
    n = block.shape[0]
    k = np.arange(n)[:, None]
    m = np.arange(n)[None, :]
    basis = np.cos(np.pi * (2 * m + 1) * k / (2 * n)) * np.sqrt(2.0 / n)
    basis[0, :] *= np.sqrt(0.5)
    return basis @ block @ basis.T


def phash(image: QImage, size: int = DEFAULT_SIZE, factor: int = DEFAULT_FACTOR) -> int:
    """Return a 64-bit DCT perceptual hash for ``image``."""
    if image.isNull():
        raise ValueError("感知哈希需要一张有效图片")
    coeffs = _dct2(_gray(image, size * factor))[:size, :size]
    flat = coeffs.flatten()
    threshold = float(np.median(flat[1:]))  # ignore the DC term
    value = 0
    for bit in flat > threshold:
        value = (value << 1) | int(bit)
    return value


def hamming_distance(first: int, second: int) -> int:
    """Number of differing bits between two hashes."""
    return (first ^ second).bit_count()


@dataclass(frozen=True)
class Block:
    """One patch of an image together with its perceptual hash."""

    rect: QRect
    digest: int


@dataclass(frozen=True)
class BlockMatch:
    """A source patch that found a close match in the target image."""

    source: QRect
    target: QRect
    distance: int


def _positions(length: int, block: int, step: int) -> list[int]:
    if block >= length:
        return [0]
    step = max(1, step)
    values = list(range(0, length - block + 1, step))
    if values[-1] != length - block:
        values.append(length - block)
    return values


def block_hashes(
    image: QImage,
    grid: int = 8,
    overlap: bool = True,
    min_variance: float = 8.0,
) -> list[Block]:
    """Hash every patch of an ``grid x grid`` layout.

    Patches with very little detail (flat sky, solid background) are skipped:
    their hashes are nearly identical everywhere, so they would match any
    other flat patch and flood the result with false regions.
    """
    if image.isNull():
        raise ValueError("感知哈希需要一张有效图片")
    width, height = image.width(), image.height()
    grid = max(2, min(grid, width // 8, height // 8))
    block_width = max(8, width // grid)
    block_height = max(8, height // grid)
    step_x = block_width // 2 if overlap else block_width
    step_y = block_height // 2 if overlap else block_height

    blocks: list[Block] = []
    for y in _positions(height, block_height, step_y):
        for x in _positions(width, block_width, step_x):
            rect = QRect(x, y, block_width, block_height)
            patch = image.copy(rect)
            if float(np.var(_gray(patch, DEFAULT_SIZE * DEFAULT_FACTOR))) < min_variance:
                continue
            blocks.append(Block(rect, phash(patch)))
    return blocks


def match_blocks(source: list[Block], target: list[Block], threshold: int = 10) -> list[BlockMatch]:
    """Pair every source patch with its closest target patch, when close enough."""
    matches: list[BlockMatch] = []
    for item in source:
        best: tuple[int, Block] | None = None
        for candidate in target:
            distance = hamming_distance(item.digest, candidate.digest)
            if best is None or distance < best[0]:
                best = (distance, candidate)
        if best is not None and best[0] <= threshold:
            matches.append(BlockMatch(item.rect, best[1].rect, best[0]))
    return matches


def orientation_variants(image: QImage) -> list[int]:
    """Hashes of the eight dihedral orientations (4 turns x mirror)."""
    if image.isNull():
        raise ValueError("感知哈希需要一张有效图片")
    variants: list[int] = []
    current = image
    for _ in range(4):
        variants.append(phash(current))
        mirrored = current.transformed(
            QTransform().scale(-1, 1), Qt.TransformationMode.FastTransformation
        )
        variants.append(phash(mirrored))
        current = current.transformed(QTransform().rotate(90))
    return variants


def best_orientation_distance(first: QImage, second: QImage) -> tuple[int, int]:
    """Smallest hash distance across rotations/mirrors, plus the winning index."""
    first_variants = orientation_variants(first)
    second_variants = orientation_variants(second)
    best = (65, 0)
    for index, digest in enumerate(second_variants):
        distance = min(hamming_distance(digest, other) for other in first_variants)
        if distance < best[0]:
            best = (distance, index)
    return best


def near_duplicate_groups(hashes: list[int], threshold: int = 10) -> list[list[int]]:
    """Group indices whose hashes lie within ``threshold`` bits, vectorised.

    The pairwise XOR/popcount runs in NumPy in row chunks, so a folder of a few
    thousand images is fast enough without a separate index structure.
    """
    if not hashes:
        return []
    values = np.asarray(hashes, dtype=np.uint64)
    count = len(values)
    parent = list(range(count))

    def find(index: int) -> int:
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    def union(first: int, second: int) -> None:
        root_first, root_second = find(first), find(second)
        if root_first != root_second:
            parent[root_second] = root_first

    chunk = 256
    for start in range(0, count, chunk):
        block = values[start : start + chunk]
        distances = np.bitwise_count(np.bitwise_xor(block[:, None], values[None, :]))
        for row, index in enumerate(range(start, min(start + chunk, count))):
            for other in np.flatnonzero(distances[row] <= threshold):
                if other > index:
                    union(index, int(other))

    grouped: dict[int, list[int]] = {}
    for index in range(count):
        grouped.setdefault(find(index), []).append(index)
    return [group for group in grouped.values() if len(group) > 1]


def filter_consistent_matches(matches: list[BlockMatch], tolerance: int = 8) -> list[BlockMatch]:
    """Keep the largest cluster of matches that share one translation.

    False positives land on random offsets; voting for a common ``(dx, dy)``
    keeps the region that was genuinely moved or copied.
    """
    best: list[BlockMatch] = []
    for anchor in matches:
        dx = anchor.target.x() - anchor.source.x()
        dy = anchor.target.y() - anchor.source.y()
        cluster = [
            match
            for match in matches
            if abs((match.target.x() - match.source.x()) - dx) <= tolerance
            and abs((match.target.y() - match.source.y()) - dy) <= tolerance
        ]
        if len(cluster) > len(best):
            best = cluster
    return best


def best_distances(source: list[Block], target: list[Block]) -> list[int]:
    """Smallest hash distance from each source patch to any target patch."""
    if not target:
        return []
    return [
        min(hamming_distance(item.digest, candidate.digest) for candidate in target)
        for item in source
    ]


def suggest_threshold(distances: list[int]) -> int:
    """Otsu split of the distance histogram, clipped to a practical range.

    A gap between the matching and non-matching clusters makes Otsu flat across
    the gap, so the midpoint of that plateau is used instead of its left edge.
    When even the closest block is far away there is no matching cluster at all
    and a strict value is returned.
    """
    if not distances:
        return 10
    values = np.asarray(distances, dtype=np.int64)
    if int(values.min()) > 8:
        return 4
    histogram = np.bincount(values, minlength=65)[:65]
    total = int(histogram.sum())
    if total == 0:
        return 10
    sum_total = float(np.dot(np.arange(65), histogram))
    weight_background = 0.0
    sum_background = 0.0
    best_variance = -1.0
    best_low = best_high = 10
    for threshold in range(65):
        weight_background += histogram[threshold]
        if weight_background == 0:
            continue
        weight_foreground = total - weight_background
        if weight_foreground == 0:
            break
        sum_background += threshold * histogram[threshold]
        mean_background = sum_background / weight_background
        mean_foreground = (sum_total - sum_background) / weight_foreground
        variance = weight_background * weight_foreground * (mean_background - mean_foreground) ** 2
        if variance > best_variance + 1e-9:
            best_variance = variance
            best_low = best_high = threshold
        elif abs(variance - best_variance) <= 1e-9:
            best_high = threshold
    return int(np.clip((best_low + best_high) // 2, 0, 16))
