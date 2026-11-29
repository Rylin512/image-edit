"""Float32 pixel operations for the 16-bit working pipeline.

Input and output are ``H x W x 3`` float32 arrays in gamma-encoded sRGB with
values in 0..1. Alpha lives outside these helpers so every operation can keep
it untouched. Nothing here imports Qt, which keeps the maths testable with
NumPy alone.
"""

from __future__ import annotations

import numpy as np

_LUMA = np.array([0.2126, 0.7152, 0.0722], dtype=np.float32)
_BAND_ROWS = 128
_EQUALIZE_SAMPLE = 512


def _clip(values: np.ndarray) -> np.ndarray:
    return np.clip(values, 0.0, 1.0)


def _to_linear(values: np.ndarray) -> np.ndarray:
    return np.where(values <= 0.04045, values / 12.92, ((values + 0.055) / 1.055) ** 2.4)


def _to_srgb(values: np.ndarray) -> np.ndarray:
    values = np.clip(values, 0.0, 1.0)
    return np.where(values <= 0.0031308, values * 12.92, 1.055 * values ** (1 / 2.4) - 0.055)


def luma(rgb: np.ndarray) -> np.ndarray:
    """Linear-light Rec.709 luminance, returned in gamma space like the GPU path."""
    linear = _to_linear(rgb.astype(np.float32, copy=False))
    return _to_srgb(linear @ _LUMA)


def grayscale(rgb: np.ndarray) -> np.ndarray:
    return np.repeat(luma(rgb)[..., None], 3, axis=2)


def invert(rgb: np.ndarray) -> np.ndarray:
    return 1.0 - rgb


def brightness_contrast(rgb: np.ndarray, brightness: int, contrast: int) -> np.ndarray:
    factor = max(0.0, 1.0 + contrast / 100.0)
    offset = brightness / 100.0
    return _clip((rgb - 0.5) * factor + 0.5 + offset)


def saturation(rgb: np.ndarray, amount: int) -> np.ndarray:
    if amount == 0:
        return rgb.copy()
    factor = max(0.0, 1.0 + amount / 100.0)
    grey = luma(rgb)[..., None]
    return _clip(grey + factor * (rgb - grey))


def vibrance(rgb: np.ndarray, amount: int) -> np.ndarray:
    if amount == 0:
        return rgb.copy()
    boosted = saturation(rgb, amount)
    grey = luma(rgb)[..., None]
    chroma = luma(np.abs(rgb - grey))[..., None]
    weight = _clip(1.0 - 2.0 * chroma)
    return _clip(rgb * (1.0 - weight) + boosted * weight)


def adjust_colors(
    rgb: np.ndarray,
    brightness: int = 0,
    contrast: int = 0,
    saturation_amount: int = 0,
    vibrance_amount: int = 0,
) -> np.ndarray:
    result = rgb
    if brightness or contrast:
        result = brightness_contrast(result, brightness, contrast)
    if saturation_amount:
        result = saturation(result, saturation_amount)
    if vibrance_amount:
        result = vibrance(result, vibrance_amount)
    return result


def equalize(rgb: np.ndarray) -> np.ndarray:
    """Per-channel cumulative-histogram stretch over the 16-bit range."""
    height, width = rgb.shape[:2]
    step = max(1, max(height, width) // _EQUALIZE_SAMPLE)
    sample = rgb[::step, ::step]
    out = rgb.copy()
    for channel in range(3):
        values = np.clip(np.rint(sample[:, :, channel] * 65535.0), 0, 65535).astype(np.uint16)
        counts = np.bincount(values.ravel(), minlength=65536)
        cdf = np.cumsum(counts, dtype=np.int64)
        nonzero = np.flatnonzero(counts)
        if nonzero.size == 0:
            continue
        floor = int(cdf[nonzero[0]])
        span = int(counts.sum()) - floor
        if span <= 0:
            continue
        lut = np.clip((cdf - floor) / span, 0.0, 1.0).astype(np.float32)
        full = np.clip(np.rint(out[:, :, channel] * 65535.0), 0, 65535).astype(np.uint16)
        out[:, :, channel] = lut[full]
    return out


def histogram_256(
    rgb: np.ndarray, sample_size: int = 256
) -> tuple[list[int], list[int], list[int]]:
    height, width = rgb.shape[:2]
    step = max(1, max(height, width) // sample_size)
    sample = np.rint(rgb[::step, ::step] * 255.0).astype(np.uint8)
    channels: list[list[int]] = []
    for channel in range(3):
        counts = np.bincount(sample[:, :, channel].ravel(), minlength=256)
        channels.append(counts.astype(int).tolist())
    return channels[0], channels[1], channels[2]


def histogram_u16(
    channels: np.ndarray, sample_size: int = 256
) -> tuple[list[int], list[int], list[int]]:
    """Histogram straight from the 64-bit QImage words, without float conversion."""
    height, width = channels.shape[:2]
    step = max(1, max(height, width) // sample_size)
    sample = (channels[::step, ::step, :3] >> 8).astype(np.uint8)
    result: list[list[int]] = []
    for channel in range(3):
        counts = np.bincount(sample[:, :, channel].ravel(), minlength=256)
        result.append(counts.astype(int).tolist())
    return result[0], result[1], result[2]


def resize(rgb: np.ndarray, width: int, height: int) -> np.ndarray:
    """Bilinear resize; good enough for the high-depth path."""
    source_height, source_width = rgb.shape[:2]
    if (source_width, source_height) == (width, height):
        return rgb.copy()

    x = (np.arange(width, dtype=np.float32) + 0.5) * source_width / width - 0.5
    y = (np.arange(height, dtype=np.float32) + 0.5) * source_height / height - 0.5
    x = np.clip(x, 0.0, source_width - 1.0)
    y = np.clip(y, 0.0, source_height - 1.0)
    x0 = np.floor(x).astype(np.intp)
    y0 = np.floor(y).astype(np.intp)
    x1 = np.minimum(x0 + 1, source_width - 1)
    y1 = np.minimum(y0 + 1, source_height - 1)
    wx = (x - x0)[None, :, None]
    wy = (y - y0)[:, None, None]

    top = rgb[:, x0, :] * (1.0 - wx) + rgb[:, x1, :] * wx
    return top[y0, :, :] * (1.0 - wy) + top[y1, :, :] * wy


def rotate90(rgb: np.ndarray, quarter_turns: int) -> np.ndarray:
    return np.ascontiguousarray(np.rot90(rgb, quarter_turns))


def flip(rgb: np.ndarray, *, horizontal: bool, vertical: bool) -> np.ndarray:
    result = rgb[::-1, :, :] if vertical else rgb
    if horizontal:
        result = result[:, ::-1, :]
    return np.ascontiguousarray(result)


def crop(rgb: np.ndarray, x: int, y: int, width: int, height: int) -> np.ndarray:
    return np.ascontiguousarray(rgb[y : y + height, x : x + width, :])


def _box_axis(values: np.ndarray, radius: int, axis: int) -> np.ndarray:
    pad = [(0, 0)] * 3
    pad[axis] = (radius, radius)
    padded = np.pad(values, pad, mode="edge")
    cumulative = np.cumsum(padded, axis=axis, dtype=np.float32)
    shape = list(cumulative.shape)
    shape[axis] = 1
    cumulative = np.concatenate([np.zeros(shape, dtype=np.float32), cumulative], axis=axis)
    span = 2 * radius + 1
    high = [slice(None)] * 3
    low = [slice(None)] * 3
    high[axis] = slice(span, None)
    low[axis] = slice(0, -span)
    return (cumulative[tuple(high)] - cumulative[tuple(low)]) / span


def box_blur(rgb: np.ndarray, radius: int = 1) -> np.ndarray:
    if radius < 1:
        raise ValueError("降噪半径必须大于 0")
    return _box_axis(_box_axis(rgb, radius, 0), radius, 1)


def gaussian_blur(rgb: np.ndarray, radius: int = 1, passes: int = 3) -> np.ndarray:
    if radius < 1:
        raise ValueError("降噪半径必须大于 0")
    if passes < 1:
        raise ValueError("高斯降噪至少需要一遍平滑")
    result = rgb
    for _ in range(passes):
        result = box_blur(result, radius)
    return result


def median_blur(rgb: np.ndarray) -> np.ndarray:
    """Exact 3x3 median, processed in bands to keep peak memory bounded."""
    height, width = rgb.shape[:2]
    padded = np.pad(rgb, ((1, 1), (1, 1), (0, 0)), mode="edge")
    out = np.empty_like(rgb)
    for top in range(0, height, _BAND_ROWS):
        bottom = min(height, top + _BAND_ROWS)
        tiles = [
            padded[top + dy : bottom + dy, dx : dx + width, :] for dy in range(3) for dx in range(3)
        ]
        stack = np.stack(tiles, axis=0)
        out[top:bottom] = np.partition(stack, 4, axis=0)[4]
    return out


def mosaic(
    rgb: np.ndarray,
    x: int,
    y: int,
    width: int,
    height: int,
    block: int = 12,
) -> np.ndarray:
    """Average each ``block`` x ``block`` cell and paint it back."""
    if block < 2:
        raise ValueError("打码方块不能小于 2 像素")
    region = rgb[y : y + height, x : x + width, :]
    row_starts = np.arange(0, height, block)
    col_starts = np.arange(0, width, block)
    sums = np.add.reduceat(region, row_starts, axis=0)
    sums = np.add.reduceat(sums, col_starts, axis=1)
    row_counts = np.diff(np.append(row_starts, height)).astype(np.float32)
    col_counts = np.diff(np.append(col_starts, width)).astype(np.float32)
    means = sums / (row_counts[:, None, None] * col_counts[None, :, None])

    row_index = np.minimum(np.arange(height) // block, len(row_starts) - 1)
    col_index = np.minimum(np.arange(width) // block, len(col_starts) - 1)
    result = rgb.copy()
    result[y : y + height, x : x + width, :] = means[row_index][:, col_index, :]
    return result


def blend_overlay(
    base: np.ndarray, overlay_rgb: np.ndarray, overlay_alpha: np.ndarray
) -> np.ndarray:
    """Composite a straight-alpha RGBA overlay over the RGB base."""
    alpha = overlay_alpha[..., None]
    return _clip(base * (1.0 - alpha) + overlay_rgb * alpha)
