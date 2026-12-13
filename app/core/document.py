"""The image document shared by the canvas, commands and the main window."""

from __future__ import annotations

import logging
from pathlib import Path

from PySide6.QtCore import QIODevice, QObject, QSaveFile, Signal
from PySide6.QtGui import QImage

from app.core import depth, depth_io, formats
from app.core.exif import ExifMetadata, embed_exif, read_exif, supports_exif_write
from app.utils.files import save_format_for_path, write_bytes_atomically

logger = logging.getLogger(__name__)

JPEG_QUALITY = 92


class ImageDocument(QObject):
    """An image plus its file path and modified state.

    The document never mutates the image in place. Commands receive a copy and
    hand back a new image, which keeps undo snapshots valid.
    """

    imageChanged = Signal()
    pathChanged = Signal(object)
    modifiedChanged = Signal(bool)
    exifChanged = Signal()

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._image = QImage()
        self._path: Path | None = None
        self._modified = False
        self._exif: ExifMetadata | None = None
        self._last_error = ""

    @property
    def image(self) -> QImage:
        return self._image

    @property
    def path(self) -> Path | None:
        return self._path

    @property
    def is_empty(self) -> bool:
        return self._image.isNull()

    @property
    def is_modified(self) -> bool:
        return self._modified

    @property
    def exif(self) -> ExifMetadata | None:
        return self._exif

    @property
    def last_error(self) -> str:
        """Why the last load failed, in a form worth showing to the user."""
        return self._last_error

    @property
    def bit_depth(self) -> int:
        return depth.bit_depth(self._image)

    @property
    def has_transparency(self) -> bool:
        return depth.has_transparency(self._image) if not self._image.isNull() else False

    @property
    def display_name(self) -> str:
        return self._path.name if self._path is not None else "未命名"

    def load(self, path: str | Path, *, raw_options=None) -> bool:
        """Load an image from disk, applying its EXIF orientation if present.

        The document is left untouched when reading fails.
        """
        target = Path(path)
        result = formats.load_image(target, raw_options=raw_options)
        if result.image.isNull():
            self._last_error = result.error or "无法读取图片"
            logger.warning("Could not load image: %s (%s)", target, result.error)
            return False

        metadata = read_exif(target)
        if metadata is not None and result.orientation_applied:
            metadata.normalize_orientation()
        self._last_error = ""
        image = depth.to_working(result.image)
        self._set_path(target)
        self.set_exif(metadata)
        self._set_image(image)
        self.set_modified(False)
        logger.info(
            "Loaded image: %s (%d x %d, %d-bit) via %s",
            target,
            image.width(),
            image.height(),
            depth.bit_depth(image),
            result.decoder,
        )
        return True

    def set_exif(self, metadata: ExifMetadata | None) -> None:
        """Replace the metadata that the next save writes into the file."""
        if metadata is not None and metadata.is_empty:
            metadata = None
        if self._exif is metadata:
            return
        self._exif = metadata
        self.exifChanged.emit()

    def replace_image(self, image: QImage, *, modified: bool = True) -> None:
        """Replace the image, for example from an undo command."""
        if image.isNull():
            raise ValueError("Cannot replace the document with an empty image")
        self._set_image(depth.to_working(image))
        self.set_modified(modified)

    def save(self, path: str | Path | None = None, *, quality: int | None = None) -> bool:
        """Atomically write the current image to ``path`` (or the current path).

        ``quality`` only matters for lossy formats; ``None`` keeps the default
        JPEG quality. The size-targeted export passes the quality that made the
        encoded image fit its budget.
        """
        if self._image.isNull():
            return False

        target = Path(path) if path is not None else self._path
        if target is None:
            return False

        image_format = save_format_for_path(target)
        if image_format is None:
            logger.warning("Unsupported image format: %s", target)
            return False

        if depth.is_deep(self._image) and image_format in {"png", "tiff"}:
            try:
                data = (
                    depth_io.encode_png16(self._image)
                    if image_format == "png"
                    else depth_io.encode_tiff16(self._image)
                )
                write_bytes_atomically(target, data)
            except (OSError, ValueError) as exc:
                logger.warning("Could not save 16-bit image: %s (%s)", target, exc)
                return False
            self._embed_exif(target)
            self._set_path(target)
            self.set_modified(False)
            logger.info("Saved 16-bit image: %s", target)
            return True

        save_image = depth.to_8bit(self._image) if depth.is_deep(self._image) else self._image
        if image_format not in {"png", "tiff", "webp"} and save_image.hasAlphaChannel():
            # JPEG and BMP have no alpha channel. Without compositing, the
            # colour still stored under the transparent pixels of a cut-out
            # reappears as a coloured fringe around the subject.
            from app.core.codecs import _flatten_alpha

            save_image = _flatten_alpha(save_image)
        if quality is None:
            quality = JPEG_QUALITY if image_format in {"jpg", "jpeg"} else -1
        output = QSaveFile(str(target))
        if not output.open(QIODevice.OpenModeFlag.WriteOnly):
            logger.warning(
                "Could not open image for writing: %s (%s)", target, output.errorString()
            )
            return False

        if not save_image.save(output, image_format, quality):
            logger.warning("Could not save image: %s (%s)", target, output.errorString())
            output.cancelWriting()
            return False

        if not output.commit():
            logger.warning("Could not commit image: %s (%s)", target, output.errorString())
            return False

        self._embed_exif(target)
        self._set_path(target)
        self.set_modified(False)
        logger.info("Saved image: %s", target)
        return True

    def _embed_exif(self, target: Path) -> None:
        """Splice the metadata into the file Qt just wrote.

        QImageWriter has no EXIF support, so the block is added to the finished
        container. TIFF and BMP cannot be rewritten this way; the window warns
        about that when the document carries metadata.
        """
        metadata = self._exif
        if metadata is None or metadata.is_empty or not supports_exif_write(target):
            return
        metadata.update_pixel_dimensions(self._image.width(), self._image.height())
        if not embed_exif(target, metadata):
            logger.warning("Could not write EXIF metadata: %s", target)

    def set_modified(self, modified: bool) -> None:
        if self._modified == modified:
            return
        self._modified = modified
        self.modifiedChanged.emit(modified)

    def _set_image(self, image: QImage) -> None:
        self._image = image
        self.imageChanged.emit()

    def _set_path(self, path: Path | None) -> None:
        if self._path == path:
            return
        self._path = path
        self.pathChanged.emit(path)
