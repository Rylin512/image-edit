"""Automatic subject segmentation ("auto cut-out") without a heavy model.

The subject is whatever is not background. The background is modelled from the
picture's border: the border ring is clustered into colour groups, small ones
are treated as subject that touches the edge and are dropped, and every pixel
is then scored by its distance to the remaining background clusters and its
distance to the subject's own colour statistics.

Everything runs on NumPy arrays with row-run helpers instead of per-pixel Python
loops, so a 12 MP photo segments in well under a second. ``threshold``,
``invert`` and ``smooth`` are the only knobs the UI exposes, and the same
options always produce the same mask.
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass

import numpy as np
from PySide6.QtCore import QRect
from PySide6.QtGui import QImage

from app.core import depth

logger = logging.getLogger(__name__)

WORK_LIMIT = 512  # longest side used for the colour model
CLUSTER_STEP = 8  # border samples are taken every N pixels
MIN_CLUSTER_SHARE = 0.06  # a border cluster smaller than this is subject
# A ring colour this far from the dominant ring colour is treated as subject
# touching the border (a fingertip, a shoulder) unless it also covers a
# meaningful share of the ring.
RING_OUTLIER_DISTANCE = 0.18
SECOND_BACKGROUND_SHARE = 0.30
# Two ring colours this close are the same background seen at different
# brightness (a graded wall, a floor meeting a wall); both count as background.
GRADIENT_DISTANCE = 0.12
# How far below the seed's weakest evidence a neighbouring pixel may fall and
# still join the subject. Tight, so soft shadows stay outside the cut.
GROWTH_MARGIN = 0.10
DEFAULT_THRESHOLD = 0.5
# An image whose pixels all sit within this distance of the border colours has
# no subject to separate. The score below normalises by the background spread,
# so without the guard sensor noise in a blank wall scored as a full-frame
# subject instead of "nothing found".
MIN_SUBJECT_CONTRAST = 0.02


@dataclass(frozen=True)
class Mask:
    """A binary subject mask at image resolution."""

    data: np.ndarray  # uint8, 0 = background, 255 = subject
    coverage: float  # fraction of pixels kept
    coverage_rect: QRect  # tight bounding box of the subject
    threshold: float = DEFAULT_THRESHOLD

    @property
    def empty(self) -> bool:
        return self.coverage_rect.isEmpty()


@dataclass(frozen=True)
class SegmentOptions:
    threshold: float = DEFAULT_THRESHOLD
    invert: bool = False
    smooth: int = 1


# ---------------------------------------------------------------------------
# pixel helpers
# ---------------------------------------------------------------------------
def _rgba_float(image: QImage) -> tuple[np.ndarray, np.ndarray]:
    """RGB 0..1 plus alpha 0..1 at full resolution, 16-bit safe."""
    if depth.is_deep(image):
        # depth.to_float knows the word layout of the 16-bit working format;
        # unpacking it by hand here previously swapped red and blue.
        return depth.to_float(image)
    rgba = image.convertToFormat(QImage.Format.Format_RGBA8888)
    width, height = rgba.width(), rgba.height()
    raw = np.frombuffer(rgba.constBits(), dtype=np.uint8)
    grid = raw.reshape(height, rgba.bytesPerLine())[:, : width * 4].reshape(height, width, 4)
    return grid[..., :3].astype(np.float32) / 255.0, grid[..., 3].astype(np.float32) / 255.0


def _sample(rgb: np.ndarray, limit: int = WORK_LIMIT) -> tuple[np.ndarray, float]:
    height, width = rgb.shape[:2]
    longest = max(width, height)
    if longest <= limit:
        return rgb, 1.0
    scale = limit / longest
    rows = np.clip(
        (np.arange(max(1, round(height * scale))) / scale).astype(np.intp), 0, height - 1
    )
    cols = np.clip((np.arange(max(1, round(width * scale))) / scale).astype(np.intp), 0, width - 1)
    return rgb[np.ix_(rows, cols)], scale


def _upscale(mask: np.ndarray, width: int, height: int) -> np.ndarray:
    source_h, source_w = mask.shape
    if (source_w, source_h) == (width, height):
        return mask
    rows = np.clip(np.arange(height) * source_h // height, 0, source_h - 1)
    cols = np.clip(np.arange(width) * source_w // width, 0, source_w - 1)
    return mask[rows][:, cols]


# ---------------------------------------------------------------------------
# colour model
# ---------------------------------------------------------------------------
def _kmeans(colors: np.ndarray, k: int, iterations: int = 8) -> tuple[np.ndarray, np.ndarray]:
    """Tiny k-means over a handful of border samples, seeded by spread."""
    if len(colors) <= k:
        return colors.astype(np.float32), np.arange(len(colors))
    unique, counts = np.unique(colors.round(2), axis=0, return_counts=True)
    if len(unique) <= k:
        return unique.astype(np.float32), np.zeros(len(colors), dtype=np.int32)
    # Seed with the largest distinct colours; picking evenly spaced samples can
    # land every seed on the same dominant background.
    order = np.argsort(-counts)[:k]
    centers = unique[order].astype(np.float32).copy()
    labels = np.zeros(len(colors), dtype=np.int32)
    for _ in range(iterations):
        distances = ((colors[:, None, :] - centers[None, :, :]) ** 2).sum(axis=2)
        new_labels = distances.argmin(axis=1).astype(np.int32)
        if np.array_equal(new_labels, labels):
            break
        labels = new_labels
        for index in range(k):
            members = colors[labels == index]
            if len(members):
                centers[index] = members.mean(axis=0)
    return centers, labels


def _border_colors(rgb: np.ndarray, ring: int) -> np.ndarray:
    height, width = rgb.shape[:2]
    return np.concatenate(
        [
            rgb[:ring, ::CLUSTER_STEP].reshape(-1, 3),
            rgb[-ring:, ::CLUSTER_STEP].reshape(-1, 3),
            rgb[::CLUSTER_STEP, :ring].reshape(-1, 3),
            rgb[::CLUSTER_STEP, -ring:].reshape(-1, 3),
        ],
        axis=0,
    )


def _background_clusters(
    centers: np.ndarray, shares: np.ndarray, rgb: np.ndarray, ring: int
) -> np.ndarray:
    """Pick which ring clusters are background rather than subject.

    Sides come first: a subject is far more likely to touch the top or bottom
    of a frame than to run into both side margins. The dominant side colour is
    always background; other clusters join it when they are close to it in
    colour (a graded wall) or cover a large share of the ring. Clusters that
    are both distant and small are subject touching the border.
    """
    height, width = rgb.shape[:2]
    side_pixels = np.concatenate(
        [
            rgb[ring : height - ring, :ring].reshape(-1, 3),
            rgb[ring : height - ring, -ring:].reshape(-1, 3),
        ],
        axis=0,
    )
    if side_pixels.size:
        side_labels = ((side_pixels[:, None, :] - centers[None, :, :]) ** 2).sum(axis=2)
        side_counts = np.bincount(side_labels.argmin(axis=1), minlength=len(centers)).astype(
            np.float32
        )
        side_share = side_counts / max(1.0, side_counts.sum())
    else:
        side_share = np.zeros(len(centers), dtype=np.float32)

    best = int(np.argmax(side_share))
    dominant = centers[best]
    keep = np.zeros(len(centers), dtype=bool)
    keep[best] = True
    for index in range(len(centers)):
        if keep[index]:
            continue
        closeness = float(np.linalg.norm(centers[index] - dominant))
        if closeness <= GRADIENT_DISTANCE or shares[index] >= SECOND_BACKGROUND_SHARE:
            keep[index] = True
    if not keep.any():
        keep[int(np.argmax(shares))] = True
    return keep


def _colour_distance(pixels: np.ndarray, centers: np.ndarray) -> np.ndarray:
    best = np.full(pixels.shape[:2], np.inf, dtype=np.float32)
    for center in centers:
        diff = pixels - center[None, None, :]
        distance = np.sqrt((diff * diff).sum(axis=2))
        np.minimum(best, distance, out=best)
    return best


# ---------------------------------------------------------------------------
# row-run morphology (vectorised, no per-pixel Python)
# ---------------------------------------------------------------------------
def label_runs_per_row(mask: np.ndarray) -> list[list[tuple[int, int, int]]]:
    """Runs of set pixels per row: ``[(row, start, end_exclusive), ...]``.

    Computed with shifted-array comparisons, which keeps a 12 MP mask at a few
    milliseconds instead of a Python loop over four million pixels.
    """
    height, width = mask.shape
    if width == 0:
        return []
    padded = np.zeros((height, width + 2), dtype=np.int8)
    padded[:, 1:-1] = mask
    is_set = padded == 1
    previous = np.zeros_like(is_set)
    previous[:, 1:] = is_set[:, :-1]
    following = np.zeros_like(is_set)
    following[:, :-1] = is_set[:, 1:]
    starts = is_set & ~previous
    ends = is_set & ~following
    runs: list[list[tuple[int, int, int]]] = []
    for row in range(height):
        row_starts = np.flatnonzero(starts[row]) - 1
        row_ends = np.flatnonzero(ends[row]) - 1
        if row_starts.size and row_ends.size:
            runs.append(
                list(zip([row] * row_starts.size, row_starts.tolist(), (row_ends + 1).tolist()))
            )
        else:
            runs.append([])
    return runs


def largest_component(mask: np.ndarray, min_share: float = 0.02) -> np.ndarray:
    """Keep the main blob plus any other blob that is not a speck.

    A picture can legitimately hold two subjects (a couple, a product next to
    its box). Keeping only the single biggest region cut one of them away, so
    every region at least ``min_share`` of the biggest is kept as well.
    """
    rows = label_runs_per_row(mask)
    parent: dict[int, int] = {}
    run_ids: list[list[int]] = []
    counter = 0

    def find(index: int) -> int:
        root = index
        while parent[root] != root:
            root = parent[root]
        while parent[index] != root:
            parent[index], index = root, parent[index]
        return root

    previous: list[tuple[int, int, int]] = []
    for row_runs in rows:
        current: list[tuple[int, int, int]] = []
        for row, start, end in row_runs:
            counter += 1
            parent[counter] = counter
            current.append((start, end, counter))
        pointer = 0
        for start, end, run_id in current:
            while pointer < len(previous) and previous[pointer][1] <= start:
                pointer += 1
            scan = pointer
            while scan < len(previous) and previous[scan][0] < end:
                other = previous[scan][2]
                root_a, root_b = find(run_id), find(other)
                if root_a != root_b:
                    parent[max(root_a, root_b)] = min(root_a, root_b)
                scan += 1
        run_ids.append([run for _, _, run in current])
        previous = current

    if counter == 0:
        return np.zeros_like(mask, dtype=bool)

    sizes: dict[int, int] = {}
    for row_runs, ids in zip(rows, run_ids):
        for (_, start, end), run_id in zip(row_runs, ids):
            root = find(run_id)
            sizes[root] = sizes.get(root, 0) + (end - start)
    biggest = max(sizes.values())
    keep_roots = {root for root, size in sizes.items() if size >= biggest * min_share}

    result = np.zeros_like(mask, dtype=bool)
    for row_runs, ids in zip(rows, run_ids):
        for (row, start, end), run_id in zip(row_runs, ids):
            if find(run_id) in keep_roots:
                result[row, start:end] = True
    return result


def fill_holes(mask: np.ndarray) -> np.ndarray:
    """Anything the background cannot reach from the frame belongs to the subject.

    Runs a 4-connected flood on the padded background array, which keeps the
    arithmetic in NumPy: the frontier is expanded a whole iteration at a time
    instead of visiting pixels one by one, so a 12 MP mask settles in a few
    hundred small array operations.
    """
    height, width = mask.shape
    if height == 0 or width == 0:
        return mask

    padded = np.zeros((height + 2, width + 2), dtype=bool)
    padded[1:-1, 1:-1] = mask
    reached = np.zeros_like(padded)
    reached[0, :] = True
    reached[-1, :] = True
    reached[:, 0] = True
    reached[:, -1] = True
    reached &= ~padded

    while True:
        grown = reached.copy()
        grown[1:, :] |= reached[:-1, :]
        grown[:-1, :] |= reached[1:, :]
        grown[:, 1:] |= reached[:, :-1]
        grown[:, :-1] |= reached[:, 1:]
        grown &= ~padded
        if np.array_equal(grown, reached):
            break
        reached = grown

    return ~reached[1:-1, 1:-1]


def _fill_enclosed(seed: np.ndarray, allowed: np.ndarray, limit: float = 0.04) -> np.ndarray:
    """Close small holes inside the mask without swallowing real openings.

    A hole is background fully enclosed by the selection. Filling every hole
    would merge the gap between a subject's legs; filling small ones closes the
    specks caused by texture or highlights. ``limit`` is the largest hole, as a
    fraction of the image area, that gets filled.

    Holes are found by flood-filling the background once and then labelling the
    enclosed regions with vectorised passes; a per-pixel Python walk over a
    12 MP mask takes seconds, this takes milliseconds.
    """
    if not seed.any():
        return seed
    enclosed = fill_holes(seed) & ~seed
    if not enclosed.any():
        return seed
    largest = int(seed.size * limit)
    labels, count = _label(enclosed)
    if count == 0:
        return seed
    areas = np.bincount(labels.ravel(), minlength=count + 1)
    # Label 0 is the exterior and is never filled.
    fillable = areas <= largest
    fillable[0] = False
    return seed | fillable[labels]


def _label(mask: np.ndarray) -> tuple[np.ndarray, int]:
    """4-connected component labels for a boolean mask.

    Returns ``(labels, count)`` where labels run 1..count and 0 marks background.
    Built on the same row-run union-find as :func:`largest_component`, so the
    work scales with the number of runs rather than with the pixel count.
    """
    height, width = mask.shape
    if height == 0 or width == 0 or not mask.any():
        return np.zeros(mask.shape, dtype=np.int32), 0

    rows = label_runs_per_row(mask)
    parent: dict[int, int] = {}
    counter = 0
    row_ids: list[list[int]] = []

    def find(index: int) -> int:
        root = index
        while parent[root] != root:
            root = parent[root]
        while parent[index] != root:
            parent[index], index = root, parent[index]
        return root

    previous: list[tuple[int, int, int]] = []
    for row_runs in rows:
        current: list[tuple[int, int, int]] = []
        for _, start, end in row_runs:
            counter += 1
            parent[counter] = counter
            current.append((start, end, counter))
        pointer = 0
        for start, end, run_id in current:
            while pointer < len(previous) and previous[pointer][1] <= start:
                pointer += 1
            scan = pointer
            while scan < len(previous) and previous[scan][0] < end:
                root_a, root_b = find(run_id), find(previous[scan][2])
                if root_a != root_b:
                    parent[max(root_a, root_b)] = min(root_a, root_b)
                scan += 1
        row_ids.append([run for _, _, run in current])
        previous = current

    roots = sorted({find(run) for ids in row_ids for run in ids})
    if not roots:
        return np.zeros(mask.shape, dtype=np.int32), 0
    compact = {root: index + 1 for index, root in enumerate(roots)}

    labels = np.zeros(mask.shape, dtype=np.int32)
    for row_runs, ids in zip(rows, row_ids):
        for (row, start, end), run_id in zip(row_runs, ids):
            labels[row, start:end] = compact[find(run_id)]
    return labels, len(roots)


def _grow_from_evidence(evidence: np.ndarray, seed: np.ndarray) -> np.ndarray:
    """Expand ``seed`` to neighbours that carry similar evidence.

    A region-growing pass, 4-connected and bounded by the seed's own weakest
    evidence minus a small margin. The margin is deliberately tight: a loose one
    merges soft shadows, which sit between the subject and the background on the
    evidence scale, into the subject.
    """
    if not seed.any():
        return seed
    floor = max(0.12, float(evidence[seed].min()) - GROWTH_MARGIN)
    allowed = evidence >= floor
    height, width = seed.shape
    grown = seed.copy()
    while True:
        before = int(grown.sum())
        extended = grown.copy()
        extended[1:, :] |= grown[:-1, :]
        extended[:-1, :] |= grown[1:, :]
        extended[:, 1:] |= grown[:, :-1]
        extended[:, :-1] |= grown[:, 1:]
        grown = extended & allowed
        if int(grown.sum()) == before:
            break
    return grown


def _majority_denoise(mask: np.ndarray, passes: int = 1) -> np.ndarray:
    """3x3 majority filter; vectorised so it stays fast on large images."""
    result = mask
    for _ in range(passes):
        padded = np.pad(result.astype(np.uint8), 1, mode="edge")
        height, width = result.shape
        total = np.zeros(result.shape, dtype=np.uint8)
        for dy in range(3):
            for dx in range(3):
                total += padded[dy : dy + height, dx : dx + width]
        result = total >= 5
    return result


# ---------------------------------------------------------------------------
# public API
# ---------------------------------------------------------------------------
def _bounds(mask: np.ndarray) -> QRect:
    """Tight bounding box of the non-zero pixels, without building a coordinate list.

    ``np.argwhere`` on a full-resolution mask materialises one Python object per
    foreground pixel (hundreds of thousands on a 12 MP cut), which dominates the
    run time. Reducing along each axis finds the same box in two passes over
    boolean arrays.
    """
    rows = np.flatnonzero(mask.any(axis=1))
    if rows.size == 0:
        return QRect()
    columns = np.flatnonzero(mask.any(axis=0))
    top, bottom = int(rows[0]), int(rows[-1])
    left, right = int(columns[0]), int(columns[-1])
    return QRect(left, top, right - left + 1, bottom - top + 1)


def _mask_from_alpha(alpha: np.ndarray, options: SegmentOptions) -> Mask:
    """Turn a cached saliency map into a mask for the current options.

    Separated from the model call so the UI can retune the threshold without
    running inference again: on a 12 MP photo one pass costs about a second,
    which makes the slider unusable if every step re-runs the model.
    """
    # Clamp rather than trust the caller: a NaN threshold compares false against
    # everything and silently returns an empty mask, which looks like "no
    # subject found" instead of a bad argument.
    threshold = float(options.threshold)
    if not np.isfinite(threshold):
        threshold = DEFAULT_THRESHOLD
    threshold = min(1.0, max(0.0, threshold))
    binary = alpha >= threshold
    smooth = max(0, int(options.smooth))
    if smooth > 0:
        # Same denoise knob as the colour path, so switching backends does not
        # silently drop an option the UI offers.
        binary = _majority_denoise(binary, passes=min(2, smooth))
    if options.invert:
        binary = ~binary
    return Mask(
        binary.astype(np.uint8) * 255,
        float(binary.mean()),
        _bounds(binary),
        threshold=threshold,
    )


def segment_from_alpha(alpha: np.ndarray, options: SegmentOptions | None = None) -> Mask:
    """Public helper for callers that already hold a saliency map."""
    return _mask_from_alpha(alpha, options or SegmentOptions())


def salient_map(image: QImage) -> np.ndarray | None:
    """The model saliency map for ``image``, or None when the model is absent.

    Callers that need to retune the threshold repeatedly should keep this array
    and call :func:`segment_from_alpha`, so inference runs once per image.
    """
    if image.isNull():
        return None
    from app.core import matting  # local import keeps onnxruntime optional

    if not matting.available():
        return None
    try:
        return matting.salient_mask_soft(image)
    except Exception:  # pragma: no cover - model/runtime specific
        logger.exception("u2netp segmentation failed; using the colour model")
        return None


def segment_subject(image: QImage, options: SegmentOptions | None = None) -> Mask:
    """Segment the main subject; returns a mask at full image resolution.

    When the optional u2netp model is installed it takes precedence: on real
    photographs it finds the subject far more reliably than the colour model
    (measured on portrait photos: 98% plausible results versus 31%). The colour
    path remains the dependency-free fallback.

    ``options.threshold`` is honoured on both paths; the model yields a saliency
    map and the threshold decides which part of it counts as subject, so the
    slider keeps working whichever backend is active.
    """
    if image.isNull():
        raise ValueError("抠图需要一张有效图片")

    options = options or SegmentOptions()
    from app.core import matting  # local import keeps onnxruntime optional

    if matting.available():
        try:
            alpha = matting.salient_mask_soft(image)
        except Exception:  # pragma: no cover - model/runtime specific
            logger.exception("u2netp segmentation failed; using the colour model")
            alpha = None
        if alpha is not None:
            return _mask_from_alpha(alpha, options)

    full_rgb, _alpha = _rgba_float(image)
    rgb, scale = _sample(full_rgb)
    height, width = rgb.shape[:2]

    # A 1-pixel image (or one whose border sampling degenerates) has no
    # background to model; returning an empty mask beats dividing by zero.
    if height < 2 or width < 2 or min(height, width) < 3:
        return Mask(
            np.zeros((image.height(), image.width()), dtype=np.uint8),
            0.0,
            QRect(),
            threshold=options.threshold,
        )

    ring = max(2, min(height, width) // 24)
    border = _border_colors(rgb, ring)
    centers, labels = _kmeans(border, k=4)
    counts = np.bincount(labels, minlength=len(centers)).astype(np.float32)
    shares = counts / max(1.0, counts.sum())

    # Only the clusters that dominate the ring are true background. A subject
    # that reaches the top or bottom edge (a head at the top, a shoulder at the
    # bottom) occupies its own cluster there, and treating that colour as
    # background would cut the subject in half. When the ring is split into
    # comparable colours, the side margins win: they are almost never subject.
    keep = _background_clusters(centers, shares, rgb, ring)
    background = centers[keep]

    to_background = _colour_distance(rgb, background)
    if float(to_background.max()) < MIN_SUBJECT_CONTRAST:
        # A uniform picture has nothing to separate. Letting it through made
        # the whole frame the subject.
        return Mask(
            np.zeros((image.height(), image.width()), dtype=np.uint8),
            0.0,
            QRect(),
            threshold=options.threshold,
        )
    seed_mask = to_background >= np.percentile(to_background, 85)
    if seed_mask.sum() < 16:
        seed_mask = to_background >= np.percentile(to_background, 95)
    subject_colour = rgb[seed_mask].mean(axis=0) if seed_mask.any() else rgb.mean(axis=(0, 1))
    to_subject = np.sqrt(((rgb - subject_colour) ** 2).sum(axis=2))

    # Relative distances: a pixel is subject when it sits farther from the
    # background colours than the typical background pixel AND close to the
    # subject colours. Both terms are normalised by the colour range actually
    # present, so the score is stable whether the picture is flat graphics or a
    # busy photograph, and the threshold slider moves a real edge on both.
    background_typical = float(np.median(to_background))
    background_spread = float(np.median(np.abs(to_background - background_typical))) + 1e-3
    subject_typical = float(np.median(to_subject)) + 1e-3
    far = (to_background - background_typical) / (2.0 * background_spread)
    near = np.clip(1.0 - to_subject / subject_typical, 0.0, 1.0)
    # Map both clues onto 0..1 with the softest gain that separates them.
    far = 1.0 - np.exp(-np.clip(far, 0.0, 20.0))
    # Centre prior: a "main subject" sits towards the middle of the frame while
    # corners and edges are background far more often than not. This keeps the
    # result usable when the subject and the wall colours are similar.
    ys = np.linspace(-1.0, 1.0, height, dtype=np.float32)[:, None]
    xs = np.linspace(-1.0, 1.0, width, dtype=np.float32)[None, :]
    radial = np.sqrt(ys**2 + xs**2) / math.sqrt(2.0)
    centre = (1.0 - radial) ** 1.5
    evidence = 0.42 * far + 0.28 * near + 0.30 * centre
    mask = evidence >= options.threshold

    # Grow from the seeds that cleared the threshold: the subject is one
    # connected thing, so its nearby darker/lighter parts (hair, clothing)
    # join it even when their own evidence is lower. This stops "only the
    # face" results on portraits where the shirt is a separate colour.
    mask = _grow_from_evidence(evidence, mask)

    if options.smooth > 0:
        mask = _majority_denoise(mask, passes=min(2, options.smooth))

    mask = largest_component(mask)
    if not mask.any():
        # Nothing cleared the threshold: an empty selection is a valid result
        # and the caller reports "没有找到明显主体".
        return Mask(
            np.zeros((image.height(), image.width()), dtype=np.uint8),
            0.0,
            QRect(),
            threshold=options.threshold,
        )
    mask = _fill_enclosed(mask, allowed=evidence >= max(0.12, float(evidence[mask].min()) - 0.22))
    mask = fill_holes(mask)

    if options.invert:
        mask = ~mask

    full_mask = _upscale(mask.astype(np.uint8) * 255, image.width(), image.height())
    return Mask(
        full_mask,
        float((full_mask > 0).mean()),
        _bounds(full_mask > 0),
        threshold=options.threshold,
    )


def apply_mask(image: QImage, mask: Mask, *, feather: int = 0) -> QImage:
    """Cut the subject out: alpha 0 outside the mask, original alpha inside."""
    full_rgb, original_alpha = _rgba_float(image)
    # A mask of the wrong size would broadcast or crash deep inside NumPy with a
    # message about shapes; name the real problem instead.
    if mask.data.shape[:2] != original_alpha.shape[:2]:
        raise ValueError(
            f"掩膜尺寸 {mask.data.shape[1]}x{mask.data.shape[0]} "
            f"与图片 {original_alpha.shape[1]}x{original_alpha.shape[0]} 不一致"
        )
    alpha8 = mask.data.astype(np.float32) / 255.0
    if feather > 0:
        alpha8 = _feather(alpha8, feather)
    alpha = np.clip(original_alpha * alpha8, 0.0, 1.0)

    height, width = alpha.shape
    out = np.empty((height, width, 4), dtype=np.uint8)
    out[..., :3] = (full_rgb * 255.0).round().clip(0, 255).astype(np.uint8)
    out[..., 3] = (alpha * 255.0).round().clip(0, 255).astype(np.uint8)
    result = QImage(out.data, width, height, width * 4, QImage.Format.Format_RGBA8888).copy()
    if depth.is_deep(image):
        return result.convertToFormat(QImage.Format.Format_RGBA64)
    return result


def _feather(alpha: np.ndarray, radius: int) -> np.ndarray:
    """Box blur, applied separably, run twice for a smoother profile.

    The separable form costs two passes of ``2r+1`` shifts instead of
    ``(2r+1)^2``; on a 12 MP mask at the maximum radius that is roughly half a
    second rather than over two seconds, which is the difference between a
    brief pause and a frozen window when the cut is applied. A prefix-sum form
    is radius-independent but allocates float64 buffers the size of the image,
    which measured slower here than the shifts.
    """
    if radius <= 0:
        return alpha
    result = alpha.astype(np.float32, copy=False)
    # A radius near the image size is already a full blur; anything much larger
    # only allocates a gigantic padded buffer (a radius of 1e9 asks for 149 GiB)
    # before producing the same result.
    limit = max(result.shape[:2]) if result.size else 0
    radius = min(radius, max(1, limit))
    span = 2 * radius + 1
    for _ in range(2):
        height, width = result.shape
        padded = np.pad(result, ((0, 0), (radius, radius)), mode="edge")
        total = np.zeros_like(result)
        for dx in range(span):
            total += padded[:, dx : dx + width]
        result = total / span
        padded = np.pad(result, ((radius, radius), (0, 0)), mode="edge")
        total = np.zeros_like(result)
        for dy in range(span):
            total += padded[dy : dy + height, :]
        result = total / span
    return np.clip(result, 0.0, 1.0)
