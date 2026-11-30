"""Pure image operations shared by menu actions and crop tooling.

Keeping these functions free of widgets and document state makes them easy to
test and lets any new feature reuse them through ``MainWindow.apply_operation``.
"""

from __future__ import annotations

from dataclasses import dataclass
from math import sqrt

from PySide6.QtCore import QBuffer, QIODevice, QPointF, QRect, QSizeF, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetricsF,
    QImage,
    QPainter,
    QPainterPath,
    QPen,
    QTransform,
)

from app.core import depth, pixels


def _require_image(image: QImage) -> QImage:
    if image.isNull():
        raise ValueError("图像操作需要一张有效图片")
    return image


def _rotated(image: QImage, degrees: int) -> QImage:
    """Rotate by a multiple of 90 degrees without resampling the pixels."""
    _require_image(image)
    if depth.is_deep(image):
        quarter_turns = (-degrees // 90) % 4
        rgb, alpha = depth.to_float(image)
        return depth.from_float(
            pixels.rotate90(rgb, quarter_turns),
            pixels.rotate90(alpha[..., None], quarter_turns)[..., 0],
        )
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
    if depth.is_deep(image):
        rgb, alpha = depth.to_float(image)
        return depth.from_float(
            pixels.flip(rgb, horizontal=horizontal, vertical=vertical),
            pixels.flip(alpha[..., None], horizontal=horizontal, vertical=vertical)[..., 0],
        )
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
    if depth.is_deep(image):
        rgb, alpha = depth.to_float(image)
        return depth.from_float(
            pixels.crop(rgb, target.x(), target.y(), target.width(), target.height()),
            pixels.crop(
                alpha[..., None],
                target.x(),
                target.y(),
                target.width(),
                target.height(),
            )[..., 0],
        )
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
    if depth.is_deep(image):
        rgb, alpha = depth.to_float(image)
        return depth.from_float(
            pixels.resize(rgb, width, height),
            pixels.resize(alpha[..., None], width, height)[..., 0],
        )
    return image.scaled(
        width,
        height,
        Qt.AspectRatioMode.IgnoreAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )


def to_grayscale(image: QImage) -> QImage:
    """Desaturate the image, keeping the alpha channel when there is one."""
    _require_image(image)
    if depth.is_deep(image):
        rgb, alpha = depth.to_float(image)
        return depth.from_float(pixels.grayscale(rgb), alpha)
    gray = image.convertToFormat(QImage.Format.Format_Grayscale8)
    if not image.hasAlphaChannel():
        return gray

    result = gray.convertToFormat(QImage.Format.Format_ARGB32)
    apply_alpha(result, image)
    return result


def invert_colors(image: QImage) -> QImage:
    """Invert the RGB channels; transparency is left untouched."""
    _require_image(image)
    if depth.is_deep(image):
        rgb, alpha = depth.to_float(image)
        return depth.from_float(pixels.invert(rgb), alpha)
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
    if depth.is_deep(image):
        rgb, alpha = depth.to_float(image)
        return depth.from_float(pixels.brightness_contrast(rgb, brightness, contrast), alpha)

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
    if depth.is_deep(image):
        rgb, alpha = depth.to_float(image)
        return depth.from_float(pixels.saturation(rgb, amount), alpha)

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
    if depth.is_deep(image):
        rgb, alpha = depth.to_float(image)
        return depth.from_float(pixels.vibrance(rgb, amount), alpha)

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
    if depth.is_deep(image):
        rgb, alpha = depth.to_float(image)
        return depth.from_float(
            pixels.adjust_colors(rgb, brightness, contrast, saturation, vibrance),
            alpha,
        )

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
    if depth.is_deep(image):
        return pixels.histogram_u16(depth.channels16(image), sample_size)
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
    if depth.is_deep(image):
        rgb, alpha = depth.to_float(image)
        return depth.from_float(pixels.equalize(rgb), alpha)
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


# -- plain-language helpers -------------------------------------------------
# Thresholds for the auto advisor. They are deliberately conservative, so a
# snapshot that was already fine comes back unchanged.
DARK_MEAN = 108.0
BRIGHT_MEAN = 170.0
FLAT_STDEV = 44.0
# Where "one click" aims: just under mid-grey, and never more than this much
# clipping. Brightening past that is what made the first version look washed out.
TARGET_MEAN = 118.0
TARGET_TOLERANCE = 8.0
MAX_CLIP = 0.01
BRIGHTEN_LIMIT = 20
DARKEN_LIMIT = 18
MOSAIC_BLOCK = 12
TEXT_DEFAULT_RATIO = 0.055
MIN_TEXT_SIZE = 4
MAX_TEXT_SIZE = 2000
QUALITY_FLOOR = 25
QUALITY_CEILING = 95


@dataclass(frozen=True)
class TextBox:
    """An editable text block placed on the canvas, in image coordinates.

    ``center`` and ``rotation`` position the block; the text is laid out
    centred on that point, so the same box paints identically in the canvas
    preview and in the baked image.
    """

    text: str
    center: QPointF
    font_family: str = ""
    font_size: int = 64
    color: str = "#ffffff"
    opacity: float = 1.0
    rotation: float = 0.0


@dataclass(frozen=True)
class ColorAdvice:
    """What "one click" suggests, plus the reasons written for humans."""

    brightness: int = 0
    contrast: int = 0
    saturation: int = 0
    vibrance: int = 0
    notes: tuple[str, ...] = ()

    @property
    def is_empty(self) -> bool:
        return not any((self.brightness, self.contrast, self.saturation, self.vibrance))

    def values(self) -> tuple[int, int, int, int]:
        """The positional arguments :func:`adjust_colors` expects."""
        return (self.brightness, self.contrast, self.saturation, self.vibrance)


def _weighted_mean(counts: list[int]) -> float:
    total = sum(counts)
    if total <= 0:
        return 0.0
    return sum(value * count for value, count in enumerate(counts)) / total


def _weighted_stdev(counts: list[int], mean: float) -> float:
    total = sum(counts)
    if total <= 0:
        return 0.0
    variance = sum(count * (value - mean) ** 2 for value, count in enumerate(counts)) / total
    return sqrt(variance)


def _simulate_levels(luma_counts: list[int], brightness: int, contrast: int) -> tuple[float, float]:
    """Apply the colour lookup table to the histogram without touching pixels.

    Returns the resulting mean level and the fraction of pixels pushed to pure
    black or white, which is how the suggestion avoids washing a photo out.
    """
    total = sum(luma_counts)
    if total <= 0:
        return 0.0, 0.0
    lut = _channel_lut(brightness, contrast)
    moved = [0] * 256
    for value, count in enumerate(luma_counts):
        if count:
            moved[lut[value]] += count
    mean = sum(value * count for value, count in enumerate(moved)) / total
    clipped = (moved[0] + moved[255]) / total
    return mean, clipped


def suggest_adjustment(image: QImage) -> ColorAdvice:
    """Read the histogram and decide where the colour sliders should go.

    This is the point of the feature: the user does not have to know what a
    histogram is, or that "washed out" means "a small standard deviation". The
    program measures it and says so in one sentence.

    Every candidate is simulated against the sampled histogram first, so the
    result can neither drift past the target brightness nor clip a meaningful
    part of the picture into pure white.
    """
    _require_image(image)
    red, green, blue = histogram(image, sample_size=512)
    luma = [0.299 * red[i] + 0.587 * green[i] + 0.114 * blue[i] for i in range(256)]

    total = sum(luma)
    mean = _weighted_mean(luma)
    stdev = _weighted_stdev(luma, mean)

    if total <= 0 or (DARK_MEAN <= mean <= BRIGHT_MEAN and stdev >= FLAT_STDEV):
        return ColorAdvice(notes=("明暗和色彩已经不错，不需要调整",))

    brightness = 0
    if mean < DARK_MEAN:
        brightness = min(BRIGHTEN_LIMIT, max(1, round((TARGET_MEAN - mean) / 2.55)))
    elif mean > BRIGHT_MEAN:
        brightness = max(-DARKEN_LIMIT, min(-1, round((TARGET_MEAN - mean) / 2.55)))

    contrast = 16 if stdev < FLAT_STDEV else 0

    # Photos that already contain pure white or black should not be penalised
    # for it: only the clipping this adjustment would add counts.
    base_clip = (luma[0] + luma[255]) / total if total else 0.0
    clip_limit = max(MAX_CLIP, base_clip + 0.005)

    if brightness > 0:
        # Back off until the simulated result stays inside the target band and
        # does not clip: this is what stops "one click" from over-brightening.
        while brightness > 0:
            out_mean, clipped = _simulate_levels(luma, brightness, contrast)
            if out_mean <= TARGET_MEAN + TARGET_TOLERANCE and clipped <= clip_limit:
                break
            brightness -= 1
    elif brightness < 0:
        while brightness < 0:
            out_mean, clipped = _simulate_levels(luma, brightness, contrast)
            if out_mean >= TARGET_MEAN - TARGET_TOLERANCE and clipped <= clip_limit:
                break
            brightness += 1

    if contrast and _simulate_levels(luma, brightness, contrast)[1] > clip_limit:
        contrast = 0

    notes: list[str] = []
    if brightness > 0:
        notes.append("整体偏暗，已按直方图提亮")
    elif brightness < 0:
        notes.append("整体偏亮，已按直方图压暗")
    if contrast:
        notes.append("画面发灰，已提高对比度")
    vibrance = 10 if contrast else 0
    if vibrance:
        notes.append("顺手加了一点自然饱和度")

    if not (brightness or contrast):
        return ColorAdvice(notes=("明暗和色彩已经不错，不需要调整",))
    return ColorAdvice(
        brightness=brightness,
        contrast=contrast,
        vibrance=vibrance,
        notes=tuple(notes),
    )


def auto_enhance(image: QImage) -> QImage:
    """Apply whatever :func:`suggest_adjustment` recommends, in one pass."""
    return adjust_colors(image, *suggest_adjustment(image).values())


def pixelate_region(image: QImage, rect: QRect, block: int = MOSAIC_BLOCK) -> QImage:
    """Replace ``rect`` with solid blocks so the detail inside cannot be read.

    Downsampling and then scaling back up with nearest neighbour collapses each
    ``block`` x ``block`` area to one colour, while the average keeps the patch
    in the same tonal range as its surroundings.
    """
    _require_image(image)
    target = rect.normalized().intersected(image.rect())
    if target.isEmpty():
        raise ValueError("打码区域超出图像范围")
    if block < 2:
        raise ValueError("打码方块不能小于 2 像素")
    if depth.is_deep(image):
        rgb, alpha = depth.to_float(image)
        return depth.from_float(
            pixels.mosaic(
                rgb,
                target.x(),
                target.y(),
                target.width(),
                target.height(),
                block,
            ),
            alpha,
        )

    columns = max(1, target.width() // block)
    rows = max(1, target.height() // block)
    tiny = image.copy(target).scaled(
        columns,
        rows,
        Qt.AspectRatioMode.IgnoreAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )
    blocks = tiny.scaled(
        target.size(),
        Qt.AspectRatioMode.IgnoreAspectRatio,
        Qt.TransformationMode.FastTransformation,
    )

    result = image.copy()
    painter = QPainter(result)
    painter.drawImage(target.topLeft(), blocks)
    painter.end()
    return result


def default_text_box(image: QImage) -> TextBox:
    """A centred starter box sized from the image height."""
    _require_image(image)
    return TextBox(
        text="输入文字",
        center=QPointF(image.width() / 2.0, image.height() / 2.0),
        font_family=QFont().family(),
        font_size=max(12, round(image.height() * TEXT_DEFAULT_RATIO)),
    )


def text_font(box: TextBox) -> QFont:
    """The font for ``box``; pixel sizes keep the preview and bake identical."""
    font = QFont(box.font_family) if box.font_family else QFont()
    font.setPixelSize(max(MIN_TEXT_SIZE, min(MAX_TEXT_SIZE, int(box.font_size))))
    font.setWeight(QFont.Weight.DemiBold)
    return font


def text_lines(box: TextBox) -> list[str]:
    return box.text.split("\n") or [""]


def text_box_size(box: TextBox) -> QSizeF:
    """The unrotated size of the laid-out text, in image pixels."""
    metrics = QFontMetricsF(text_font(box))
    lines = text_lines(box)
    width = max((metrics.horizontalAdvance(line) for line in lines), default=0.0)
    height = metrics.height() + (len(lines) - 1) * metrics.lineSpacing()
    return QSizeF(width, height)


def _text_path(box: TextBox, font: QFont) -> QPainterPath:
    """Text centred on the origin, ready for a caller-supplied transform."""
    metrics = QFontMetricsF(font)
    lines = text_lines(box)
    height = metrics.height() + (len(lines) - 1) * metrics.lineSpacing()
    path = QPainterPath()
    baseline = -height / 2.0 + metrics.ascent()
    for line in lines:
        if line:
            advance = metrics.horizontalAdvance(line)
            path.addText(QPointF(-advance / 2.0, baseline), font, line)
        baseline += metrics.lineSpacing()
    return path


def paint_text_box(painter: QPainter, box: TextBox) -> None:
    """Ink ``box`` in image coordinates; callers set translate/rotate/scale."""
    if not box.text.strip():
        return
    font = text_font(box)
    path = _text_path(box, font)
    color = QColor(box.color)
    if not color.isValid():
        color = QColor(255, 255, 255)

    outline = QPen(QColor(0, 0, 0, 170))
    outline.setWidthF(max(2.0, font.pixelSize() / 9.0))
    outline.setJoinStyle(Qt.PenJoinStyle.RoundJoin)

    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
    painter.setOpacity(max(0.0, min(1.0, box.opacity)))
    painter.strokePath(path, outline)
    painter.fillPath(path, color)
    painter.restore()


def draw_text_box(image: QImage, box: TextBox) -> QImage:
    """Bake ``box`` into a copy of ``image``."""
    _require_image(image)
    if not box.text.strip():
        return image.copy()
    if depth.is_deep(image):
        overlay = QImage(image.size(), QImage.Format.Format_ARGB32)
        overlay.fill(Qt.GlobalColor.transparent)
        painter = QPainter(overlay)
        painter.translate(box.center)
        painter.rotate(box.rotation)
        paint_text_box(painter, box)
        painter.end()
        rgb, alpha = depth.to_float(image)
        overlay_rgb, overlay_alpha = depth.to_float(overlay)
        return depth.from_float(pixels.blend_overlay(rgb, overlay_rgb, overlay_alpha), alpha)

    result = image.copy()
    painter = QPainter(result)
    painter.translate(box.center)
    painter.rotate(box.rotation)
    paint_text_box(painter, box)
    painter.end()
    return result


def encoded_size(image: QImage, image_format: str = "jpg", quality: int = 90) -> int:
    """Bytes the image would take when encoded, without writing a file."""
    if depth.is_deep(image):
        image = depth.to_8bit(image)
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, image_format, quality)
    return int(buffer.size())


def quality_for_target(
    image: QImage,
    target_bytes: int,
    image_format: str = "jpg",
    *,
    floor: int = QUALITY_FLOOR,
    ceiling: int = QUALITY_CEILING,
) -> int | None:
    """Largest quality whose encoded size still fits ``target_bytes``.

    ``None`` means even the floor quality is too big, so the caller has to
    offer shrinking the image first. A binary search needs about seven encodes
    for the whole 25..95 range, which is why "make it under 2 MB" feels instant.
    """
    _require_image(image)
    if target_bytes <= 0:
        raise ValueError("目标体积必须大于 0")
    if depth.is_deep(image):
        image = depth.to_8bit(image)

    best: int | None = None
    low, high = floor, ceiling
    while low <= high:
        quality = (low + high) // 2
        if encoded_size(image, image_format, quality) <= target_bytes:
            best = quality
            low = quality + 1
        else:
            high = quality - 1
    return best
