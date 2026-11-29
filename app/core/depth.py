"""16-bit working storage and float32 array conversion.

Documents keep pixels in ``QImage.Format_RGBA64`` (16 bits per channel). Edits
convert that to ``H x W x 3`` float32 RGB plus an alpha plane, run in
:mod:`app.core.pixels`, and convert the result back. The 16-bit container keeps
snapshots at half the memory of a full float32 image while the maths still runs
with plenty of headroom.
"""

from __future__ import annotations

import numpy as np
from PySide6.QtGui import QImage

WORKING_FORMAT = QImage.Format.Format_RGBA64
_SCALE = 1.0 / 65535.0

_DEEP_FORMATS = frozenset(
    {
        QImage.Format.Format_RGBA64,
        QImage.Format.Format_RGBA64_Premultiplied,
        QImage.Format.Format_RGBX64,
        QImage.Format.Format_RGBX64_Premultiplied,
        QImage.Format.Format_RGBA32F,
        QImage.Format.Format_RGBA32FPx4,
        QImage.Format.Format_RGBA32FPx4_Premultiplied,
        QImage.Format.Format_Grayscale16,
    }
)


def is_deep(image: QImage) -> bool:
    return image.format() in _DEEP_FORMATS


def bit_depth(image: QImage) -> int:
    return 16 if is_deep(image) else 8


def to_working(image: QImage) -> QImage:
    """Promote any image to the canonical 16-bit straight-alpha format."""
    if image.format() == WORKING_FORMAT:
        return image
    return image.convertToFormat(WORKING_FORMAT)


def to_8bit(image: QImage) -> QImage:
    """An 8-bit copy for display, JPEG/WebP output and legacy operations."""
    return image.convertToFormat(QImage.Format.Format_ARGB32)


def has_transparency(image: QImage) -> bool:
    """Whether any pixel is actually translucent.

    An RGBA64 image always advertises an alpha channel, so the JPEG warning has
    to inspect the values instead of trusting ``hasAlphaChannel()``.
    """
    if not image.hasAlphaChannel():
        return False
    if not is_deep(image):
        return True
    alpha = _channels(image)[:, :, 3]
    return bool(np.any(alpha < 65535))


def channels16(image: QImage) -> np.ndarray:
    """Raw RGBA uint16 channels for read-only analysis such as histograms."""
    return _channels(image)


def _channels(image: QImage) -> np.ndarray:
    """Raw ``H x W x 4`` uint16 view of an RGBA64 image."""
    converted = image if image.format() == WORKING_FORMAT else image.convertToFormat(WORKING_FORMAT)
    height, width = converted.height(), converted.width()
    stride = converted.bytesPerLine()
    raw = bytes(converted.constBits())
    words = np.frombuffer(raw, dtype=np.uint16, count=(stride * height) // 2)
    return words.reshape(height, stride // 2)[:, : width * 4].reshape(height, width, 4)


def to_float(image: QImage) -> tuple[np.ndarray, np.ndarray]:
    """RGB float32 (0..1) plus an alpha plane for the working image."""
    channels = _channels(image)
    rgb = channels[:, :, :3].astype(np.float32) * _SCALE
    alpha = channels[:, :, 3].astype(np.float32) * _SCALE
    return rgb, alpha


def from_float(rgb: np.ndarray, alpha: np.ndarray | None = None) -> QImage:
    """Pack float32 RGB/alpha back into a straight-alpha RGBA64 image."""
    rgb = np.clip(rgb, 0.0, 1.0)
    height, width = rgb.shape[:2]
    out = np.empty((height, width, 4), dtype=np.uint16)
    out[:, :, :3] = np.rint(rgb * 65535.0).astype(np.uint16)
    if alpha is None:
        out[:, :, 3] = 65535
    else:
        out[:, :, 3] = np.rint(np.clip(alpha, 0.0, 1.0) * 65535.0).astype(np.uint16)
    data = out.tobytes()
    return QImage(data, width, height, width * 8, WORKING_FORMAT).copy()


def from_channels16(channels: np.ndarray) -> QImage:
    """Pack an ``H x W x 4`` uint16 RGBA array into the working format."""
    channels = np.ascontiguousarray(channels, dtype=np.uint16)
    height, width = channels.shape[:2]
    data = channels.tobytes()
    return QImage(data, width, height, width * 8, WORKING_FORMAT).copy()


def from_rgb16(rgb16: np.ndarray) -> QImage:
    """Pack an ``H x W x 3`` uint16 array (RAW output) into the working format."""
    height, width = rgb16.shape[:2]
    out = np.empty((height, width, 4), dtype=np.uint16)
    out[:, :, :3] = rgb16
    out[:, :, 3] = 65535
    data = out.tobytes()
    return QImage(data, width, height, width * 8, WORKING_FORMAT).copy()
