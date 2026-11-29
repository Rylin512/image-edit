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
    patched = _translate_rgb(image, _channel_lut(brightness, contrast))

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


def _with_alpha(result: QImage, source: QImage) -> QImage:
    """Restore ``source``'s transparency after an RGB-only operation."""
    if not source.hasAlphaChannel():
        return result
    rgba = result.convertToFormat(QImage.Format.Format_ARGB32)
    apply_alpha(rgba, source)
    return rgba


def _translate_rgb(image: QImage, lut: bytes) -> QImage:
    """Run a 256-entry table over every colour byte of an RGB32 copy.

    RGB32 stores a fourth, unused byte per pixel. Qt keeps it at 0xFF and some
    composition modes read it as alpha, so it is restored after the table runs
    — otherwise a later Multiply would treat the pixel as transparent.
    """
    work = image.convertToFormat(QImage.Format.Format_RGB32)
    width, height = work.width(), work.height()
    data = bytearray(bytes(work.constBits()).translate(lut))
    data[3::4] = b"\xff" * (width * height)
    return QImage(
        bytes(data),
        width,
        height,
        work.bytesPerLine(),
        QImage.Format.Format_RGB32,
    ).copy()


def _scale_rgb(image: QImage, factor: float) -> QImage:
    """Multiply every colour channel by ``factor``, clamped to 0..255."""
    lut = bytes(min(255, max(0, round(value * factor))) for value in range(256))
    return _translate_rgb(image, lut)


def _invert_rgb(image: QImage) -> QImage:
    return _translate_rgb(image, bytes(255 - value for value in range(256)))


def _add_rgb(first: QImage, second: QImage) -> QImage:
    out = QImage(first.size(), QImage.Format.Format_RGB32)
    out.fill(Qt.GlobalColor.black)
    painter = QPainter(out)
    painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Plus)
    painter.drawImage(0, 0, first)
    painter.drawImage(0, 0, second)
    painter.end()
    return out


def _difference(first: QImage, second: QImage) -> QImage:
    out = first.convertToFormat(QImage.Format.Format_RGB32).copy()
    painter = QPainter(out)
    painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Difference)
    painter.drawImage(0, 0, second)
    painter.end()
    return out


def adjust_saturation(image: QImage, amount: int = 0) -> QImage:
    """Scale every pixel's distance from its grey value.

    ``amount`` runs from -100 (fully grey) to 100 (double saturation); greys
    keep their luminance at every setting. Turning saturation down is a plain
    weighted sum of the colour image and its greyscale version. Turning it up
    needs ``c + t * (c - grey)``, so the subtraction runs at half scale to keep
    headroom in 8 bits and is doubled afterwards.
    """
    _require_image(image)
    if amount == 0:
        return image.copy()

    factor = max(0.0, 1.0 + amount / 100.0)
    colour = image.convertToFormat(QImage.Format.Format_RGB32)
    grey = to_grayscale(image).convertToFormat(QImage.Format.Format_RGB32)

    if factor < 1.0:
        blended = _add_rgb(
            _scale_rgb(colour, factor),
            _scale_rgb(grey, 1.0 - factor),
        )
        return _with_alpha(blended, image)

    if factor == 1.0:
        return image.copy()

    # Half-scale terms keep every intermediate inside 0..255: the inverse-sum
    # trick below clamps to zero exactly where the correction would go negative.
    high = _scale_rgb(colour, factor / 2.0)
    low = _scale_rgb(grey, (factor - 1.0) / 2.0)
    difference = _invert_rgb(_add_rgb(_invert_rgb(high), low))
    boosted = _scale_rgb(difference, 2.0)
    return _with_alpha(boosted, image)


def _vibrance_weight(image: QImage) -> QImage:
    """Per-pixel protection mask: near-grey pixels get full weight."""
    colour = image.convertToFormat(QImage.Format.Format_RGB32)
    grey = to_grayscale(image).convertToFormat(QImage.Format.Format_RGB32)
    chroma = _difference(colour, grey).convertToFormat(QImage.Format.Format_Grayscale8)
    # 8-bit chroma scaled by two, so vivid pixels fall to zero and keep their
    # saturation instead of being pushed into clipping.
    lut = bytes(min(255, max(0, 255 - 2 * value)) for value in range(256))
    data = bytes(chroma.constBits()).translate(lut)
    return QImage(
        data,
        chroma.width(),
        chroma.height(),
        chroma.bytesPerLine(),
        QImage.Format.Format_Grayscale8,
    ).copy()


def _multiply(first: QImage, second: QImage) -> QImage:
    out = first.convertToFormat(QImage.Format.Format_RGB32).copy()
    painter = QPainter(out)
    painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Multiply)
    painter.drawImage(0, 0, second)
    painter.end()
    return out


def _blend_by_weight(base: QImage, top: QImage, weight: QImage) -> QImage:
    """out = base * (1 - w) + top * w using a grey 0..255 weight image.

    Qt 6 has no writable alpha mask, so both halves are produced with
    ``CompositionMode_Multiply`` and added: ``top * w + base * (255 - w)``.
    """
    grey = weight.convertToFormat(QImage.Format.Format_Grayscale8)
    inverse_data = bytes(grey.constBits()).translate(bytes(255 - v for v in range(256)))
    inverse = QImage(
        inverse_data,
        grey.width(),
        grey.height(),
        grey.bytesPerLine(),
        QImage.Format.Format_Grayscale8,
    ).copy()

    weight_rgb = grey.convertToFormat(QImage.Format.Format_RGB32)
    inverse_rgb = inverse.convertToFormat(QImage.Format.Format_RGB32)
    return _add_rgb(
        _multiply(top, weight_rgb),
        _multiply(base, inverse_rgb),
    )


def adjust_vibrance(image: QImage, amount: int = 0) -> QImage:
    """Saturate muted colours while leaving vivid ones alone.

    Already saturated pixels get little or no boost, which is what keeps skin
    tones and strong colours from clipping: the blend weight comes from each
    pixel's distance to its own grey value.
    """
    _require_image(image)
    if amount == 0:
        return image.copy()

    base = image.convertToFormat(QImage.Format.Format_RGB32)
    weight = _vibrance_weight(image)
    boosted = adjust_saturation(image, amount).convertToFormat(QImage.Format.Format_RGB32)
    blended = _blend_by_weight(base, boosted, weight)
    return _with_alpha(blended, image)


def adjust_colors(
    image: QImage,
    brightness: int = 0,
    contrast: int = 0,
    saturation: int = 0,
    vibrance: int = 0,
) -> QImage:
    """Apply the four colour sliders in one undoable step.

    Each stage is skipped when its slider sits at zero, so an untouched dialog
    costs nothing and a single-slider change runs only that stage.
    """
    _require_image(image)
    if not any((brightness, contrast, saturation, vibrance)):
        return image.copy()

    result = image
    if brightness or contrast:
        result = adjust_brightness_contrast(result, brightness, contrast)
    if saturation:
        result = adjust_saturation(result, saturation)
    if vibrance:
        result = adjust_vibrance(result, vibrance)
    return result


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


def equalize_luts(image: QImage) -> tuple[bytes, bytes, bytes]:
    """Per-channel equalisation tables, ordered blue, green, red."""
    _require_image(image)
    red, green, blue = histogram(image, sample_size=512)
    return _equalize_lut(blue), _equalize_lut(green), _equalize_lut(red)


def equalize(image: QImage) -> QImage:
    """Stretch each channel with its own cumulative histogram.

    Working per channel keeps neutral greys neutral: a shared curve would
    amplify the few units of difference between channels into a colour cast.
    The lookup tables are applied with strided byte slices, so 12 MP costs a
    handful of C-level copies rather than a Python pass over the pixels.
    """
    _require_image(image)
    luts = equalize_luts(image)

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
