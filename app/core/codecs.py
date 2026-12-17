"""Compression encoders and their adjustable parameters.

Every encoder declares its lossy/lossless modes and the parameters those modes
accept, so the dialog can build itself and new codecs only need to call
:func:`register_encoder`. Qt covers JPEG, PNG, WebP, TIFF and BMP out of the
box; installing Pillow upgrades WebP/TIFF/PNG with finer controls and enables
formats such as AVIF or JPEG 2000 encoders added by plugins.
"""

from __future__ import annotations

import io
import logging
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from PySide6.QtCore import QBuffer, QIODevice
from PySide6.QtGui import QColor, QImage, QImageWriter, QPainter

from app.core import depth, depth_io
from app.core.formats import module_available

logger = logging.getLogger(__name__)

LOSSY = "lossy"
LOSSLESS = "lossless"


@dataclass(frozen=True)
class ParamSpec:
    """One adjustable encoder parameter, rendered generically by the dialog."""

    key: str
    label: str
    kind: str  # "int" | "bool" | "choice"
    default: Any
    minimum: int = 0
    maximum: int = 100
    suffix: str = ""
    choices: tuple[tuple[str, str], ...] = ()  # (value, label)


@dataclass(frozen=True)
class ModeSpec:
    key: str
    label: str
    params: tuple[ParamSpec, ...] = ()


@dataclass(frozen=True)
class EncoderSpec:
    """A file format plus the encoder backend that writes it."""

    key: str
    label: str
    suffix: str
    format_name: str
    modes: tuple[ModeSpec, ...]
    backend: str  # "qt" | "pillow"
    module: str = ""
    hint: str = ""
    priority: int = 0
    # Formats without an alpha channel need transparent pixels composited onto
    # a background first. Leaving the colour underneath made a cut-out saved as
    # JPEG show the old background as a pink halo.
    keeps_alpha: bool = True

    def mode(self, key: str) -> ModeSpec | None:
        return next((mode for mode in self.modes if mode.key == key), None)


_ENCODERS: dict[str, list[EncoderSpec]] = {}
_ORDER: list[str] = []


def register_encoder(spec: EncoderSpec) -> None:
    if spec.key not in _ENCODERS:
        _ENCODERS[spec.key] = []
        _ORDER.append(spec.key)
    _ENCODERS[spec.key].append(spec)


def encoder_available(spec: EncoderSpec) -> bool:
    return module_available(spec.module)


def encoder_for(key: str) -> EncoderSpec | None:
    """The best available backend for a format key."""
    specs = _ENCODERS.get(key, [])
    usable = [spec for spec in specs if encoder_available(spec)]
    if not usable:
        return None
    return max(usable, key=lambda spec: spec.priority)


def available_encoders() -> list[EncoderSpec]:
    """One encoder per format, in registration order, best backend first."""
    encoders: list[EncoderSpec] = []
    for key in _ORDER:
        encoder = encoder_for(key)
        if encoder is not None:
            encoders.append(encoder)
    return encoders


def default_params(spec: EncoderSpec, mode: str) -> dict[str, Any]:
    mode_spec = spec.mode(mode)
    if mode_spec is None:
        return {}
    return {param.key: param.default for param in mode_spec.params}


def normalise_params(
    spec: EncoderSpec, mode: str, params: Mapping[str, Any] | None
) -> dict[str, Any]:
    """Clamp and fill values so a backend never receives a surprise."""
    mode_spec = spec.mode(mode)
    if mode_spec is None:
        raise ValueError(f"{spec.label} 不支持这种压缩模式")
    values: dict[str, Any] = {}
    source = params or {}
    for param in mode_spec.params:
        raw = source.get(param.key, param.default)
        if param.kind == "bool":
            values[param.key] = bool(raw)
        elif param.kind == "int":
            try:
                number = int(raw)
            except (TypeError, ValueError):
                number = int(param.default)
            values[param.key] = max(param.minimum, min(param.maximum, number))
        else:
            allowed = {choice for choice, _ in param.choices}
            values[param.key] = raw if raw in allowed else param.default
    return values


def format_filter(spec: EncoderSpec) -> str:
    return f"{spec.label} 图片 (*{spec.suffix})"


def _flatten_alpha(image: QImage, background: QColor | None = None) -> QImage:
    """Composite the image onto an opaque background.

    A cut-out keeps the original colour under its transparent pixels, so an
    encoder that drops the alpha channel reveals that colour: saving to JPEG
    showed the removed background as a coloured fringe around the subject.
    """
    if not image.hasAlphaChannel():
        return image
    flat = QImage(image.size(), QImage.Format.Format_RGB32)
    flat.fill(background or QColor(255, 255, 255))
    painter = QPainter(flat)
    painter.drawImage(0, 0, image)
    painter.end()
    return flat


def encode_image(
    image: QImage,
    spec: EncoderSpec,
    mode: str,
    params: Mapping[str, Any] | None = None,
) -> bytes:
    """Encode ``image`` with ``spec``; returns the finished file bytes."""
    if image.isNull():
        raise ValueError("没有可导出的图片")
    values = normalise_params(spec, mode, params)
    if not spec.keeps_alpha and image.hasAlphaChannel():
        image = _flatten_alpha(image)

    if spec.key in {"png", "tiff"}:
        requested = values.get("depth", "auto")
        target_depth = (
            (16 if depth.is_deep(image) else 8) if requested == "auto" else int(requested)
        )
        if target_depth == 16:
            if spec.key == "png":
                return depth_io.encode_png16(
                    image, compress_level=int(values.get("compression", 6))
                )
            compression = "none" if values.get("compression") == "none" else "deflate"
            return depth_io.encode_tiff16(image, compression=compression)
        if depth.is_deep(image):
            image = depth.to_8bit(image)
    elif depth.is_deep(image):
        image = depth.to_8bit(image)

    if spec.backend == "pillow":
        data = _encode_pillow(image, spec, mode, values)
    else:
        data = _encode_qt(image, spec, values)
    if not data:
        raise ValueError(f"{spec.label} 编码结果为空")
    return data


def _encode_qt(image: QImage, spec: EncoderSpec, values: Mapping[str, Any]) -> bytes:
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    writer = QImageWriter(buffer, spec.format_name.encode("ascii"))
    if "quality" in values:
        writer.setQuality(int(values["quality"]))
    if "progressive" in values:
        setter = getattr(writer, "setProgressiveScanWrite", None) or getattr(
            writer, "setProgressiveScan", None
        )
        if setter is not None:
            setter(bool(values["progressive"]))
    if "optimize" in values:
        setter = getattr(writer, "setOptimizedWrite", None)
        if setter is not None:
            setter(bool(values["optimize"]))
    if "compression" in values and hasattr(writer, "setCompression"):
        writer.setCompression(int(values["compression"]))
    if not writer.write(image):
        raise ValueError(writer.errorString() or f"{spec.label} 编码失败")
    return bytes(buffer.data())


def _qimage_to_pil(image: QImage):
    from PIL import Image

    if image.hasAlphaChannel():
        converted = image.convertToFormat(QImage.Format.Format_RGBA8888)
        mode = "RGBA"
    else:
        converted = image.convertToFormat(QImage.Format.Format_RGB888)
        mode = "RGB"
    data = bytes(converted.constBits())
    return Image.frombytes(
        mode,
        (converted.width(), converted.height()),
        data,
        "raw",
        mode,
        converted.bytesPerLine(),
        1,
    )


_SUBSAMPLING = {"4:4:4": 0, "4:2:2": 1, "4:2:0": 2}
_TIFF_COMPRESSION = {"lzw": "tiff_lzw", "deflate": "tiff_adobe_deflate"}


def _encode_pillow(image: QImage, spec: EncoderSpec, mode: str, values: Mapping[str, Any]) -> bytes:
    from PIL import Image

    pil = _qimage_to_pil(image)
    buffer = io.BytesIO()
    target = spec.format_name.upper()
    kwargs: dict[str, Any] = {}

    if spec.key == "jpeg":
        if pil.mode == "RGBA":
            background = Image.new("RGB", pil.size, (255, 255, 255))
            background.paste(pil, mask=pil.getchannel("A"))
            pil = background
        kwargs.update(
            quality=int(values.get("quality", 92)),
            progressive=bool(values.get("progressive", False)),
            optimize=bool(values.get("optimize", True)),
            subsampling=_SUBSAMPLING.get(values.get("subsampling", "4:2:0"), 2),
        )
    elif spec.key == "webp":
        kwargs.update(
            method=int(values.get("method", 4)),
            exact=bool(values.get("exact", False)),
        )
        if mode == LOSSLESS:
            kwargs["lossless"] = True
        else:
            kwargs["quality"] = int(values.get("quality", 90))
    elif spec.key == "png":
        kwargs.update(
            compress_level=int(values.get("compression", 6)),
            optimize=bool(values.get("optimize", True)),
        )
    elif spec.key == "tiff":
        compression = _TIFF_COMPRESSION.get(values.get("compression", "lzw"))
        if compression is not None:
            kwargs["compression"] = compression
    elif spec.key == "bmp":
        pass

    pil.save(buffer, target, **kwargs)
    return buffer.getvalue()


_QUALITY = ParamSpec("quality", "质量", "int", 92, 1, 100)
_OPTIMIZE = ParamSpec("optimize", "优化编码", "bool", True)
_PROGRESSIVE = ParamSpec("progressive", "渐进式", "bool", False)
_SUBSAMPLING_PARAM = ParamSpec(
    "subsampling",
    "色度采样",
    "choice",
    "4:2:0",
    choices=(("4:4:4", "4:4:4（最清晰）"), ("4:2:2", "4:2:2"), ("4:2:0", "4:2:0（最小）")),
)
_METHOD = ParamSpec("method", "压缩强度", "int", 4, 0, 6)
_EXACT = ParamSpec("exact", "保留透明区域 RGB", "bool", False)
_DEPTH = ParamSpec(
    "depth",
    "位深",
    "choice",
    "auto",
    choices=(("auto", "跟随图像"), ("8", "8 位"), ("16", "16 位")),
)


def _register_builtins() -> None:
    # Qt's encoders are always present, so the app keeps lossy JPEG/WebP and
    # lossless PNG/TIFF/BMP without any optional package.
    register_encoder(
        EncoderSpec(
            "jpeg",
            "JPEG",
            ".jpg",
            "jpeg",
            (
                ModeSpec(
                    LOSSY,
                    "有损压缩",
                    (_QUALITY, _PROGRESSIVE, _OPTIMIZE),
                ),
            ),
            "qt",
            keeps_alpha=False,
        )
    )
    register_encoder(
        EncoderSpec(
            "webp",
            "WebP",
            ".webp",
            "webp",
            (ModeSpec(LOSSY, "有损压缩", (_QUALITY,)),),
            "qt",
        )
    )
    register_encoder(
        EncoderSpec(
            "png",
            "PNG",
            ".png",
            "png",
            (
                ModeSpec(
                    LOSSLESS,
                    "无损压缩",
                    (
                        ParamSpec("compression", "压缩级别", "int", 6, 0, 9),
                        _OPTIMIZE,
                        _DEPTH,
                    ),
                ),
            ),
            "qt",
        )
    )
    register_encoder(
        EncoderSpec(
            "tiff",
            "TIFF",
            ".tif",
            "tiff",
            (ModeSpec(LOSSLESS, "无损压缩", (_DEPTH,)),),
            "qt",
        )
    )
    register_encoder(
        EncoderSpec(
            "bmp",
            "BMP",
            ".bmp",
            "bmp",
            (ModeSpec(LOSSLESS, "无损压缩"),),
            "qt",
            keeps_alpha=False,
        )
    )

    # Pillow upgrades the same formats with finer controls. It is only used
    # when installed; the Qt versions above stay as the fallback.
    register_encoder(
        EncoderSpec(
            "jpeg",
            "JPEG",
            ".jpg",
            "jpeg",
            (
                ModeSpec(
                    LOSSY,
                    "有损压缩",
                    (_QUALITY, _PROGRESSIVE, _OPTIMIZE, _SUBSAMPLING_PARAM),
                ),
            ),
            "pillow",
            module="PIL",
            hint="pip install .[formats]",
            priority=10,
            keeps_alpha=False,
        )
    )
    register_encoder(
        EncoderSpec(
            "webp",
            "WebP",
            ".webp",
            "webp",
            (
                ModeSpec(LOSSY, "有损压缩", (_QUALITY, _METHOD, _EXACT)),
                ModeSpec(LOSSLESS, "无损压缩", (_METHOD, _EXACT)),
            ),
            "pillow",
            module="PIL",
            hint="pip install .[formats]",
            priority=10,
        )
    )
    register_encoder(
        EncoderSpec(
            "png",
            "PNG",
            ".png",
            "png",
            (
                ModeSpec(
                    LOSSLESS,
                    "无损压缩",
                    (
                        ParamSpec("compression", "压缩级别", "int", 6, 0, 9),
                        _OPTIMIZE,
                        _DEPTH,
                    ),
                ),
            ),
            "pillow",
            module="PIL",
            hint="pip install .[formats]",
            priority=10,
        )
    )
    register_encoder(
        EncoderSpec(
            "tiff",
            "TIFF",
            ".tif",
            "tiff",
            (
                ModeSpec(
                    LOSSLESS,
                    "无损压缩",
                    (
                        ParamSpec(
                            "compression",
                            "压缩算法",
                            "choice",
                            "lzw",
                            choices=(
                                ("lzw", "LZW"),
                                ("deflate", "Deflate"),
                                ("none", "不压缩"),
                            ),
                        ),
                        _DEPTH,
                    ),
                ),
            ),
            "pillow",
            module="PIL",
            hint="pip install .[formats]",
            priority=10,
        )
    )


_register_builtins()
