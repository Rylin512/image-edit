"""Pure image operations shared by menu actions and crop tooling.

Keeping these functions free of widgets and document state makes them easy to
test and lets any new feature reuse them through ``MainWindow.apply_operation``.
"""

from __future__ import annotations

from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QImage, QPainter, QTransform


def _require_image(image: QImage) -> QImage:
    if image.isNull():
        raise ValueError("图像操作需要一张有效图片")
    return image


def _rotated(image: QImage, degrees: int) -> QImage:
    """Rotate by a multiple of 90 degrees without resampling the pixels."""
    _require_image(image)
    return image.transformed(
        QTransform().rotate(degrees),
        Qt.TransformationMode.FastTransformation,
    )


def rotate_left(image: QImage) -> QImage:
    """Rotate the image 90 degrees counter-clockwise."""
    return _rotated(image, -90)


def rotate_right(image: QImage) -> QImage:
    """Rotate the image 90 degrees clockwise."""
    return _rotated(image, 90)


def rotate_180(image: QImage) -> QImage:
    """Rotate the image by a half turn."""
    return _rotated(image, 180)


def _flipped(image: QImage, horizontal: bool, vertical: bool) -> QImage:
    _require_image(image)
    return image.transformed(
        QTransform().scale(-1 if horizontal else 1, -1 if vertical else 1),
        Qt.TransformationMode.FastTransformation,
    )


def flip_horizontal(image: QImage) -> QImage:
    """Mirror the image left-to-right."""
    return _flipped(image, horizontal=True, vertical=False)


def flip_vertical(image: QImage) -> QImage:
    """Mirror the image top-to-bottom."""
    return _flipped(image, horizontal=False, vertical=True)


def crop_image(image: QImage, rect: QRect) -> QImage:
    """Return the part of ``image`` inside ``rect``.

    The rectangle is normalised and clipped to the image bounds so a selection
    that rounds a fraction of a pixel outside the image still works.
    """
    _require_image(image)
    target = rect.normalized().intersected(image.rect())
    if target.isEmpty():
        raise ValueError("裁剪区域超出图像范围")
    return image.copy(target)


def resize_image(image: QImage, width: int, height: int) -> QImage:
    """Scale the whole image to ``width`` × ``height`` pixels.

    The dialog enforces the aspect ratio, so the operation itself honours the
    requested size exactly. Same-size requests return a copy instead of going
    through the resampler.
    """
    _require_image(image)
    if width <= 0 or height <= 0:
        raise ValueError("图像尺寸必须为正整数")
    if width == image.width() and height == image.height():
        return image.copy()
    return image.scaled(
        width,
        height,
        Qt.AspectRatioMode.IgnoreAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )


def to_grayscale(image: QImage) -> QImage:
    """Desaturate the image, keeping the alpha channel when there is one."""
    _require_image(image)
    gray = image.convertToFormat(QImage.Format.Format_Grayscale8)
    if not image.hasAlphaChannel():
        return gray

    result = gray.convertToFormat(QImage.Format.Format_ARGB32)
    apply_alpha(result, image)
    return result


def invert_colors(image: QImage) -> QImage:
    """Invert the RGB channels; transparency is left untouched."""
    _require_image(image)
    result = image.copy()
    result.invertPixels(QImage.InvertMode.InvertRgb)
    return result


def _channel_lut(brightness: int, contrast: int) -> bytes:
    """Build a 256-entry lookup table applied to every colour byte."""
    factor = max(0.0, 1.0 + contrast / 100.0)
    offset = brightness * 2.55
    return bytes(
        min(255, max(0, round((value - 128) * factor + 128 + offset))) for value in range(256)
    )


def adjust_brightness_contrast(image: QImage, brightness: int = 0, contrast: int = 0) -> QImage:
    """Shift brightness and stretch contrast around mid-grey.

    Both arguments use the -100..100 range the dialog exposes. The pixel work
    runs in ``bytes.translate`` so a 4K image costs one buffer copy instead of a
    Python loop per pixel.
    """
    _require_image(image)
    if brightness == 0 and contrast == 0:
        return image.copy()

    # RGB32 is four bytes per pixel with no padding, so one translation table
    # covers every colour byte of the image.
    work = image.convertToFormat(QImage.Format.Format_RGB32)
    pixels = bytes(work.constBits()).translate(_channel_lut(brightness, contrast))
    patched = QImage(
        pixels,
        work.width(),
        work.height(),
        work.bytesPerLine(),
        QImage.Format.Format_RGB32,
    ).copy()

    if not image.hasAlphaChannel():
        return patched

    result = patched.convertToFormat(QImage.Format.Format_ARGB32)
    apply_alpha(result, image)
    return result


def apply_alpha(target: QImage, source: QImage) -> None:
    """Copy ``source``'s alpha channel onto ``target``, leaving colours alone."""
    painter = QPainter(target)
    painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
    painter.drawImage(0, 0, source)
    painter.end()


def histogram(image: QImage, sample_size: int = 256) -> tuple[list[int], list[int], list[int]]:
    """Count the red, green and blue byte values of ``image``.

    Large images are sampled down first: the panel is a thumbnail-sized preview,
    so visiting every pixel of a 4K photo would only slow the UI down. Nearest
    neighbour scaling keeps the sampled values untouched, which is what a
    histogram needs.
    """
    _require_image(image)
    sample = image
    longest = max(image.width(), image.height())
    if longest > sample_size:
        scale = sample_size / longest
        sample = image.scaled(
            max(1, round(image.width() * scale)),
            max(1, round(image.height() * scale)),
            Qt.AspectRatioMode.IgnoreAspectRatio,
            Qt.TransformationMode.FastTransformation,
        )

    data = bytes(sample.convertToFormat(QImage.Format.Format_RGB32).constBits())
    channels = []
    for offset in (2, 1, 0):  # RGB32 stores blue, green, red, unused
        counts = [0] * 256
        for value in data[offset::4]:
            counts[value] += 1
        channels.append(counts)
    return channels[0], channels[1], channels[2]


def _equalize_lut(counts: list[int]) -> bytes:
    """Map a channel histogram onto the full 0..255 range."""
    total = sum(counts)
    if total == 0:
        return bytes(range(256))

    cumulative: list[int] = []
    running = 0
    for count in counts:
        running += count
        cumulative.append(running)

    floor = cumulative[next(value for value, count in enumerate(counts) if count)]
    span = total - floor
    if span <= 0:
        return bytes(range(256))
    return bytes(min(255, max(0, round((value - floor) * 255 / span))) for value in cumulative)


def equalize(image: QImage) -> QImage:
    """Stretch each channel with its own cumulative histogram.

    Working per channel keeps neutral greys neutral: a shared curve would
    amplify the few units of difference between channels into a colour cast.
    The lookup tables are applied with strided byte slices, so 12 MP costs a
    handful of C-level copies rather than a Python pass over the pixels.
    """
    _require_image(image)
    red, green, blue = histogram(image, sample_size=512)
    luts = (_equalize_lut(blue), _equalize_lut(green), _equalize_lut(red))

    work = image.convertToFormat(QImage.Format.Format_RGB32)
    data = bytes(work.constBits())
    patched_data = bytearray(len(data))
    for offset, lut in zip((0, 1, 2), luts):
        patched_data[offset::4] = data[offset::4].translate(lut)
    patched_data[3::4] = data[3::4]

    patched = QImage(
        bytes(patched_data),
        work.width(),
        work.height(),
        work.bytesPerLine(),
        QImage.Format.Format_RGB32,
    ).copy()

    if not image.hasAlphaChannel():
        return patched
    result = patched.convertToFormat(QImage.Format.Format_ARGB32)
    apply_alpha(result, image)
    return result
