"""Image decoding registry with optional, pluggable format support.

Qt covers the everyday formats. RAW files and newer containers come from
optional modules (rawpy, Pillow and its plugins) and are registered lazily, so
the base application stays dependency-free. Third-party code can add more
formats by calling :func:`register_decoder` with a :class:`Decoder`.

A decoder returns upright pixels and reports whether it applied the metadata
orientation, which lets :class:`~app.core.document.ImageDocument` decide
whether the EXIF orientation tag still describes the stored pixels.
"""

from __future__ import annotations

import importlib.util
import logging
from contextlib import suppress
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Callable

from PySide6.QtGui import QImage, QImageIOHandler, QImageReader

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class DecodeResult:
    """Decoded pixels plus the information the document needs to stay upright."""

    image: QImage
    orientation_applied: bool = False
    decoder: str = "qt"
    error: str = ""


DecoderLoader = Callable[..., DecodeResult]


@dataclass(frozen=True)
class Decoder:
    """A format plugin: which suffixes it handles and how to decode them."""

    key: str
    label: str
    suffixes: frozenset[str]
    load: DecoderLoader
    module: str = ""
    hint: str = ""
    priority: int = 0


_DECODERS: dict[str, Decoder] = {}

# Qt's handler names mapped to the extensions users actually see.
_QT_SUFFIXES = {
    "png": (".png",),
    "jpeg": (".jpg", ".jpeg"),
    "jpg": (".jpg", ".jpeg"),
    "bmp": (".bmp",),
    "gif": (".gif",),
    "webp": (".webp",),
    "tiff": (".tif", ".tiff"),
    "tif": (".tif", ".tiff"),
    "ico": (".ico",),
    "cur": (".cur",),
    "pbm": (".pbm",),
    "pgm": (".pgm",),
    "ppm": (".ppm",),
    "pnm": (".pnm",),
    "xbm": (".xbm",),
    "xpm": (".xpm",),
    "wbmp": (".wbmp",),
    "tga": (".tga",),
    "svg": (".svg",),
    "svgz": (".svgz",),
    "jp2": (".jp2",),
    "j2k": (".j2k",),
    "heic": (".heic",),
    "heif": (".heif",),
    "avif": (".avif",),
}

# Vendor RAW formats supported by libraw/rawpy. Kept broad on purpose: an
# unsupported camera still produces a readable error instead of a silent miss.
RAW_SUFFIXES = frozenset(
    {
        ".3fr",
        ".ari",
        ".arw",
        ".bay",
        ".cr2",
        ".cr3",
        ".crw",
        ".dcr",
        ".dcs",
        ".dng",
        ".drf",
        ".eip",
        ".erf",
        ".fff",
        ".iiq",
        ".k25",
        ".kdc",
        ".mdc",
        ".mef",
        ".mos",
        ".mrw",
        ".nef",
        ".nrw",
        ".orf",
        ".pef",
        ".pxn",
        ".raf",
        ".raw",
        ".rw2",
        ".rwl",
        ".sr2",
        ".srf",
        ".srw",
        ".x3f",
    }
)

# Formats Pillow reads but Qt usually does not. HEIF/JXL go through their own
# plugins and are registered separately below.
PILLOW_SUFFIXES = frozenset(
    {".avif", ".dds", ".jp2", ".j2k", ".jpf", ".jpx", ".pcx", ".psd", ".rgb", ".sgi"}
)
HEIF_SUFFIXES = frozenset({".heic", ".heif"})
JXL_SUFFIXES = frozenset({".jxl"})


@lru_cache(maxsize=None)
def module_available(name: str) -> bool:
    """Whether an optional module is installed, without importing it."""
    if not name:
        return True
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


def decoder_available(decoder: Decoder) -> bool:
    return module_available(decoder.module)


def register_decoder(decoder: Decoder) -> None:
    """Add or replace a format plugin. Later calls with the same key win."""
    _DECODERS[decoder.key] = decoder


def unregister_decoder(key: str) -> None:
    _DECODERS.pop(key, None)


def decoder_for(path: str | Path) -> Decoder | None:
    """The highest-priority decoder that claims this suffix."""
    suffix = Path(path).suffix.lower()
    matches = [decoder for decoder in _DECODERS.values() if suffix in decoder.suffixes]
    if not matches:
        return None
    matches.sort(key=lambda decoder: (decoder_available(decoder), decoder.priority))
    return matches[-1]


@lru_cache(maxsize=None)
def qt_suffixes() -> frozenset[str]:
    suffixes: set[str] = set()
    for raw_format in QImageReader.supportedImageFormats():
        name = bytes(raw_format).decode("ascii", "ignore").lower()
        suffixes.update(_QT_SUFFIXES.get(name, ()))
    return frozenset(suffixes)


def known_suffixes() -> frozenset[str]:
    """Every suffix we can attempt, including plugins that are not installed."""
    suffixes = set(qt_suffixes())
    for decoder in _DECODERS.values():
        suffixes.update(decoder.suffixes)
    return frozenset(suffixes)


def supported_suffixes() -> frozenset[str]:
    """Suffixes the current installation can actually open."""
    suffixes = set(qt_suffixes())
    for decoder in _DECODERS.values():
        if decoder_available(decoder):
            suffixes.update(decoder.suffixes)
    return frozenset(suffixes)


def _load_with_options(decoder: Decoder, target: Path, raw_options) -> DecodeResult:
    if decoder.key == "raw" and raw_options is not None:
        return decoder.load(target, raw_options)
    return decoder.load(target)


def open_filter() -> str:
    """A Qt name filter listing Qt's formats and the installed plugins."""
    available = supported_suffixes()
    if not available:
        return "所有文件 (*)"

    groups = ["图片文件 (" + " ".join(f"*{suffix}" for suffix in sorted(available)) + ")"]
    common = (
        ("PNG 图片", (".png",)),
        ("JPEG 图片", (".jpg", ".jpeg")),
        ("WebP 图片", (".webp",)),
        ("TIFF 图片", (".tif", ".tiff")),
        ("BMP 图片", (".bmp",)),
        ("GIF 图片", (".gif",)),
    )
    for label, suffixes in common:
        present = [suffix for suffix in suffixes if suffix in available]
        if present:
            groups.append(f"{label} ({' '.join(f'*{suffix}' for suffix in present)})")

    for decoder in sorted(_DECODERS.values(), key=lambda item: item.priority, reverse=True):
        if not decoder_available(decoder):
            continue
        present = sorted(decoder.suffixes & available)
        if present:
            groups.append(f"{decoder.label} ({' '.join(f'*{suffix}' for suffix in present)})")
    groups.append("所有文件 (*)")
    return ";;".join(groups)


def is_raw_path(path: str | Path) -> bool:
    return Path(path).suffix.lower() in RAW_SUFFIXES


def load_image(path: str | Path, *, raw_options=None) -> DecodeResult:
    """Decode ``path`` with a registered plugin or fall back to Qt."""
    target = Path(path)
    decoder = decoder_for(target)
    if decoder is not None:
        if not decoder_available(decoder):
            # Some Qt builds can read the container natively; only complain
            # when neither the plugin nor Qt can handle the suffix.
            if target.suffix.lower() in qt_suffixes():
                return _load_with_qt(target)
            return DecodeResult(
                QImage(),
                error=(
                    f"打开 {target.suffix.upper()} 需要可选组件 {decoder.module}。\n"
                    f"安装方法：{decoder.hint or f'pip install {decoder.module}'}"
                ),
            )
        try:
            result = _load_with_options(decoder, target, raw_options)
        except Exception as exc:  # optional backends raise their own types
            logger.exception("Decoder %s failed on %s", decoder.key, target)
            if target.suffix.lower() in qt_suffixes():
                fallback = _load_with_qt(target)
                if not fallback.image.isNull():
                    return fallback
            return DecodeResult(QImage(), error=f"{decoder.label} 解码失败：{exc}")
        if result.image.isNull():
            return DecodeResult(QImage(), error=result.error or "解码结果为空")
        return result
    return _load_with_qt(target)


def _load_with_qt(target: Path) -> DecodeResult:
    reader = QImageReader(str(target))
    reader.setAutoTransform(True)
    transformed = reader.transformation() != QImageIOHandler.Transformation.TransformationNone
    image = reader.read()
    if image.isNull():
        return DecodeResult(
            QImage(),
            error=reader.errorString() or "Qt 无法识别这个文件",
        )
    return DecodeResult(image, transformed, decoder="qt")


# -- optional backends ---------------------------------------------------
def _activate_pillow_plugins() -> None:
    """Register the openers that ship as separate Pillow plugins."""
    with suppress(ImportError):
        import pillow_heif

        pillow_heif.register_heif_opener()
    with suppress(ImportError):
        import pillow_jxl  # noqa: F401 - importing registers the opener


def _load_pillow(target: Path) -> DecodeResult:
    _activate_pillow_plugins()
    import numpy as np
    from PIL import Image, ImageOps

    with Image.open(target) as source:
        upright = ImageOps.exif_transpose(source) or source
        if upright.mode in {"I;16", "I;16B", "I;16L", "I;16N", "I"}:
            values = np.asarray(upright)
            if values.dtype != np.uint16:
                values = np.clip(values, 0, 65535).astype(np.uint16)
            from app.core.depth import from_rgb16

            rgb16 = np.repeat(values[:, :, None], 3, axis=2)
            return DecodeResult(from_rgb16(rgb16), orientation_applied=True, decoder="pillow")
        has_alpha = upright.mode in {"RGBA", "LA", "PA"} or "transparency" in upright.info
        if has_alpha:
            converted = upright.convert("RGBA")
            image_format = QImage.Format.Format_RGBA8888
        else:
            converted = upright.convert("RGB")
            image_format = QImage.Format.Format_RGB888
        width, height = converted.size
        data = converted.tobytes()
        image = QImage(
            data,
            width,
            height,
            width * (4 if has_alpha else 3),
            image_format,
        ).copy()
    return DecodeResult(image, orientation_applied=True, decoder="pillow")


def _load_raw(target: Path, options=None) -> DecodeResult:
    import rawpy

    from app.core.depth import from_rgb16
    from app.core.raw import CameraProfile, RawOptions

    opts = (options or RawOptions()).normalised()
    kwargs = {
        "use_camera_wb": opts.white_balance == "camera",
        "use_auto_wb": opts.white_balance == "auto",
        "output_color": 1,  # sRGB
        "output_bps": 16,
        "user_flip": -1,  # apply the camera orientation
        "no_auto_bright": opts.no_auto_bright,
    }
    algorithm = getattr(rawpy.DemosaicAlgorithm, opts.demosaic, None)
    if algorithm is not None:
        kwargs["demosaic_algorithm"] = algorithm

    with rawpy.imread(str(target)) as raw:
        rgb = raw.postprocess(**kwargs)
    if opts.exposure:
        rgb = CameraProfile("exposure", exposure=opts.exposure).apply(rgb)
    if opts.profile is not None:
        rgb = opts.profile.apply(rgb)

    return DecodeResult(from_rgb16(rgb), orientation_applied=True, decoder="rawpy")


register_decoder(
    Decoder(
        key="raw",
        label="RAW 照片",
        suffixes=RAW_SUFFIXES,
        load=_load_raw,
        module="rawpy",
        hint="pip install .[raw]",
        priority=30,
    )
)
register_decoder(
    Decoder(
        key="pillow",
        label="Pillow 扩展",
        suffixes=PILLOW_SUFFIXES,
        load=_load_pillow,
        module="PIL",
        hint="pip install .[formats]",
        priority=10,
    )
)
register_decoder(
    Decoder(
        key="heif",
        label="HEIF / HEIC",
        suffixes=HEIF_SUFFIXES,
        load=_load_pillow,
        module="pillow_heif",
        hint="pip install pillow-heif",
        priority=20,
    )
)
register_decoder(
    Decoder(
        key="jxl",
        label="JPEG XL",
        suffixes=JXL_SUFFIXES,
        load=_load_pillow,
        module="pillow_jxl",
        hint="pip install pillow-jxl-plugin",
        priority=20,
    )
)
