"""File dialog filters, extension helpers and small filesystem utilities."""

from __future__ import annotations

import os
import re
from pathlib import Path

# Saving through QImageWriter/ImageDocument only covers these Qt formats.
IMAGE_SAVE_FILTER = (
    "PNG 图片 (*.png);;"
    "JPEG 图片 (*.jpg *.jpeg);;"
    "WebP 图片 (*.webp);;"
    "BMP 图片 (*.bmp);;"
    "TIFF 图片 (*.tif *.tiff)"
)

_SUFFIX_PATTERN = re.compile(r"\*(\.[0-9A-Za-z]+)")
_SAVE_FORMATS = {
    ".png": "png",
    ".jpg": "jpeg",
    ".jpeg": "jpeg",
    ".webp": "webp",
    ".bmp": "bmp",
    ".tif": "tiff",
    ".tiff": "tiff",
}


def image_open_filter() -> str:
    """The open dialog filter, including whatever format plugins are installed.

    Imported inside the function: ``app.core.formats`` pulls in Qt and is also
    imported by :mod:`app.core.document`, so a top-level import here would make
    the two modules depend on each other's partially initialised state.
    """
    from app.core.formats import open_filter

    return open_filter()


def suffix_from_filter(selected_filter: str) -> str:
    """Return the first extension named by a Qt name filter, defaulting to PNG."""
    match = _SUFFIX_PATTERN.search(selected_filter)
    return match.group(1).lower() if match else ".png"


def is_supported_image(path: str | Path) -> bool:
    """True when the extension belongs to any known reader, installed or not.

    Uninstalled plugins still get accepted here so dropping a RAW file shows an
    actionable "install rawpy" message instead of being ignored silently.
    """
    from app.core.formats import known_suffixes

    return Path(path).suffix.lower() in known_suffixes()


def save_format_for_path(path: str | Path) -> str | None:
    """Return the Qt image format for a save path, or None if unsupported."""
    return _SAVE_FORMATS.get(Path(path).suffix.lower())


def can_write_in_place(path: str | Path) -> bool:
    """True when ``path`` is a format this app can overwrite by saving.

    RAW containers and other decode-only formats open fine but cannot be
    rewritten, so the window sends those saves to "save as" instead.
    """
    target = Path(path)
    if not target.is_file():
        return False
    return save_format_for_path(target) is not None and os.access(target, os.W_OK)


def format_size(size: int) -> str:
    """Human-readable byte count for status messages."""
    if size < 1024:
        return f"{size} B"
    if size < 1024 * 1024:
        return f"{size / 1024:.1f} KB"
    return f"{size / (1024 * 1024):.2f} MB"


def write_bytes_atomically(path: str | Path, data: bytes) -> None:
    """Write ``data`` through a same-directory temporary file and rename it."""
    target = Path(path)
    temporary = target.with_name(f".{target.name}.tmp")
    try:
        temporary.write_bytes(data)
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)
