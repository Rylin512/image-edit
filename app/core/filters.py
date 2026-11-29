"""Cost-free denoise filters built on QPainter compositing.

The pixel work happens in Qt's rasteriser, never in a Python loop, so a 4K
photo costs a handful of full-image blits instead of tens of millions of
bytecode operations. Two primitives carry everything:

* exact addition — ``CompositionMode_Plus`` on a black canvas, fed by copies
  pre-divided with a lookup table, yields a box average without clipping;
* exact per-channel min/max — ``Darken`` / ``Lighten``.

Median filtering only needs comparisons, so it is expressed as the classic
3x3 median network over nine min/max composites.
"""

from __future__ import annotations

from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtGui import QImage, QPainter

from app.core import depth, pixels
from app.core.image_ops import apply_alpha

RGB32 = QImage.Format.Format_RGB32
MEDIAN_BAND = 128


def _as_rgb32(image: QImage) -> QImage:
    return image if image.format() == RGB32 else image.convertToFormat(RGB32)


def _divide(image: QImage, divisor: int) -> QImage:
    """Replace every colour byte with ``value / divisor``, rounded.

    Rounding keeps a flat area flat through two passes; the ceiling at
    ``255 // divisor`` stops the following addition from clipping.
    """
    cap = 255 // divisor
    lut = bytes(min(cap, round(value / divisor)) for value in range(256))
    data = bytes(image.constBits()).translate(lut)
    return QImage(data, image.width(), image.height(), image.bytesPerLine(), RGB32).copy()


def _composite_sum(image: QImage, offsets: list[QPoint]) -> QImage:
    out = QImage(image.size(), RGB32)
    out.fill(Qt.GlobalColor.black)
    painter = QPainter(out)
    painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Plus)
    for offset in offsets:
        painter.drawImage(offset, image)
    painter.end()
    return out


def _minimum(a: QImage, b: QImage) -> QImage:
    out = a.copy()
    painter = QPainter(out)
    painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Darken)
    painter.drawImage(0, 0, b)
    painter.end()
    return out


def _maximum(a: QImage, b: QImage) -> QImage:
    out = a.copy()
    painter = QPainter(out)
    painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Lighten)
    painter.drawImage(0, 0, b)
    painter.end()
    return out


def _median3(a: QImage, b: QImage, c: QImage) -> QImage:
    """max(min(a, b), min(max(a, b), c)) — the median of three images."""
    return _maximum(_minimum(a, b), _minimum(_maximum(a, b), c))


def _pad(image: QImage, radius: int) -> QImage:
    """Grow by ``radius`` with replicated edges so borders do not fade."""
    width, height = image.width(), image.height()
    padded = QImage(width + 2 * radius, height + 2 * radius, RGB32)
    padded.fill(Qt.GlobalColor.black)

    painter = QPainter(padded)
    painter.drawImage(QPoint(radius, radius), image)
    painter.drawImage(QRect(radius, 0, width, radius), image, QRect(0, 0, width, 1))
    painter.drawImage(
        QRect(radius, radius + height, width, radius), image, QRect(0, height - 1, width, 1)
    )
    painter.drawImage(QRect(0, radius, radius, height), image, QRect(0, 0, 1, height))
    painter.drawImage(
        QRect(radius + width, radius, radius, height), image, QRect(width - 1, 0, 1, height)
    )
    for corner, source in (
        ((0, 0), (0, 0)),
        ((radius + width, 0), (width - 1, 0)),
        ((0, radius + height), (0, height - 1)),
        ((radius + width, radius + height), (width - 1, height - 1)),
    ):
        painter.drawImage(QRect(*corner, radius, radius), image, QRect(*source, 1, 1))
    painter.end()
    return padded


def _box_pass(image: QImage, radius: int, horizontal: bool) -> QImage:
    divided = _divide(image, 2 * radius + 1)
    if horizontal:
        offsets = [QPoint(step, 0) for step in range(-radius, radius + 1)]
    else:
        offsets = [QPoint(0, step) for step in range(-radius, radius + 1)]
    return _composite_sum(divided, offsets)


def _finish(image: QImage, source: QImage) -> QImage:
    """Restore the source's alpha channel after RGB-only filtering."""
    if not source.hasAlphaChannel():
        return image
    result = image.convertToFormat(QImage.Format.Format_ARGB32)
    apply_alpha(result, source)
    return result


def box_blur(image: QImage, radius: int = 1) -> QImage:
    """Mean (box) filter over a (2 * radius + 1)² window."""
    if radius < 1:
        raise ValueError("降噪半径必须大于 0")
    if depth.is_deep(image):
        rgb, alpha = depth.to_float(image)
        return depth.from_float(pixels.box_blur(rgb, radius), alpha)
    work = _as_rgb32(image)
    padded = _pad(work, radius)
    horizontal = _box_pass(padded, radius, horizontal=True)
    blurred = _box_pass(horizontal, radius, horizontal=False)
    cropped = blurred.copy(QRect(radius, radius, work.width(), work.height()))
    return _finish(cropped, image)


def gaussian_blur(image: QImage, radius: int = 1, passes: int = 3) -> QImage:
    """Approximate a Gaussian by running the box filter ``passes`` times."""
    if radius < 1:
        raise ValueError("降噪半径必须大于 0")
    if passes < 1:
        raise ValueError("高斯降噪至少需要一遍平滑")
    if depth.is_deep(image):
        rgb, alpha = depth.to_float(image)
        return depth.from_float(pixels.gaussian_blur(rgb, radius, passes), alpha)

    result = image
    for _ in range(passes):
        result = box_blur(result, radius)
    return result


def _band(image: QImage, top: int, rows: int) -> QImage:
    """Slice ``rows`` image rows starting at ``top``, plus a 1 px border."""
    width, height = image.width(), image.height()
    block = QImage(width, rows + 2, RGB32)
    block.fill(Qt.GlobalColor.black)
    painter = QPainter(block)
    painter.drawImage(QRect(0, 0, width, 1), image, QRect(0, max(0, top - 1), width, 1))
    painter.drawImage(QRect(0, 1, width, rows), image, QRect(0, top, width, rows))
    painter.drawImage(
        QRect(0, rows + 1, width, 1),
        image,
        QRect(0, min(height - 1, top + rows), width, 1),
    )
    painter.end()

    wide = QImage(width + 2, rows + 2, RGB32)
    wide.fill(Qt.GlobalColor.black)
    painter = QPainter(wide)
    painter.drawImage(QPoint(1, 0), block)
    painter.drawImage(QRect(0, 0, 1, rows + 2), block, QRect(0, 0, 1, rows + 2))
    painter.drawImage(QRect(width + 1, 0, 1, rows + 2), block, QRect(width - 1, 0, 1, rows + 2))
    painter.end()
    return wide


def _median9(tiles: list[list[QImage]]) -> QImage:
    """Exact 3x3 median from nine shifted tiles.

    Sorting each row and taking ``max`` of the row minima, the median of the
    row medians and ``min`` of the row maxima reproduces the middle value of
    nine elements; the last step is another median of three.
    """
    lows, mids, highs = [], [], []
    for row in tiles:
        a, b, c = row
        lows.append(_minimum(_minimum(a, b), c))
        highs.append(_maximum(_maximum(a, b), c))
        mids.append(_median3(a, b, c))

    low = _maximum(_maximum(lows[0], lows[1]), lows[2])
    mid = _median3(mids[0], mids[1], mids[2])
    high = _minimum(_minimum(highs[0], highs[1]), highs[2])
    return _median3(low, mid, high)


def median_blur(image: QImage) -> QImage:
    """3x3 median filter, processed in bands to bound peak memory."""
    if depth.is_deep(image):
        rgb, alpha = depth.to_float(image)
        return depth.from_float(pixels.median_blur(rgb), alpha)
    work = _as_rgb32(image)
    width, height = work.width(), work.height()
    out = QImage(width, height, RGB32)
    painter = QPainter(out)
    for top in range(0, height, MEDIAN_BAND):
        rows = min(MEDIAN_BAND, height - top)
        band = _band(work, top, rows)
        tiles = [[band.copy(dx, dy, width, rows) for dx in (0, 1, 2)] for dy in (0, 1, 2)]
        painter.drawImage(QPoint(0, top), _median9(tiles))
    painter.end()
    return _finish(out, image)
