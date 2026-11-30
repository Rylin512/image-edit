"""16-bit PNG and TIFF encoders.

Qt's image writers still hand off 8-bit files for these containers, and Pillow
cannot write 16-bit RGB PNG/TIFF without extra plugins. Both formats are simple
enough to emit here, which keeps the high-depth save path dependency-free and
fully lossless.
"""

from __future__ import annotations

import struct
import zlib

import numpy as np
from PySide6.QtGui import QImage

from app.core import depth as depth_module

_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def _channels(image: QImage) -> tuple[np.ndarray, bool]:
    """RGB(A) uint16 channels plus whether alpha carries real transparency."""
    channels = depth_module.channels16(image)
    has_alpha = bool(np.any(channels[:, :, 3] < 65535))
    return channels if has_alpha else channels[:, :, :3], has_alpha


def _png_chunk(chunk_type: bytes, payload: bytes) -> bytes:
    crc = zlib.crc32(chunk_type + payload) & 0xFFFFFFFF
    return struct.pack(">I", len(payload)) + chunk_type + payload + struct.pack(">I", crc)


def encode_png16(image: QImage, compress_level: int = 6) -> bytes:
    """Lossless 16-bit PNG; RGB when fully opaque, RGBA otherwise."""
    channels, has_alpha = _channels(image)
    height, width = channels.shape[:2]
    color_type = 6 if has_alpha else 2

    samples = channels.astype(">u2", copy=True)
    raw = bytearray()
    for row in samples:
        raw.append(0)  # filter type: None
        raw += row.tobytes()
    compressed = zlib.compress(bytes(raw), max(0, min(9, int(compress_level))))

    header = struct.pack(">IIBBBBB", width, height, 16, color_type, 0, 0, 0)
    return b"".join(
        (
            _PNG_SIGNATURE,
            _png_chunk(b"IHDR", header),
            _png_chunk(b"IDAT", compressed),
            _png_chunk(b"IEND", b""),
        )
    )


def encode_tiff16(image: QImage, compression: str = "deflate", level: int = 6) -> bytes:
    """Little-endian 16-bit TIFF, uncompressed or deflate-compressed."""
    channels, has_alpha = _channels(image)
    height, width = channels.shape[:2]
    samples_per_pixel = 4 if has_alpha else 3

    pixels = channels.astype("<u2", copy=False).tobytes()
    compressed = compression == "deflate"
    if compressed:
        pixels = zlib.compress(pixels, max(0, min(9, int(level))))
    compression_tag = 8 if compressed else 1

    bits = struct.pack("<" + "H" * samples_per_pixel, *([16] * samples_per_pixel))
    entries: list[tuple[int, int, int, int | bytes]] = [
        (256, 4, 1, width),  # ImageWidth
        (257, 4, 1, height),  # ImageLength
        (258, 3, samples_per_pixel, bits),  # BitsPerSample
        (259, 3, 1, compression_tag),  # Compression
        (262, 3, 1, 2),  # PhotometricInterpretation: RGB
        (273, 4, 1, 0),  # StripOffsets, patched below
        (277, 3, 1, samples_per_pixel),  # SamplesPerPixel
        (278, 4, 1, height),  # RowsPerStrip
        (279, 4, 1, len(pixels)),  # StripByteCounts
        (284, 3, 1, 1),  # PlanarConfiguration: chunky
    ]
    if has_alpha:
        entries.append((338, 3, 1, 2))  # ExtraSamples: unassociated alpha
    entries.sort(key=lambda item: item[0])

    ifd_size = 2 + 12 * len(entries) + 4
    external_offset = 8 + ifd_size
    external = bytearray()
    bits_offset = external_offset
    external += bits
    if len(external) & 1:
        external += b"\x00"
    pixel_offset = external_offset + len(external)

    ifd = bytearray(struct.pack("<H", len(entries)))
    for tag, value_type, count, value in entries:
        if tag == 258:
            ifd += struct.pack("<HHII", tag, value_type, count, bits_offset)
        elif tag == 273:
            ifd += struct.pack("<HHII", tag, value_type, count, pixel_offset)
        elif isinstance(value, bytes):
            ifd += struct.pack("<HHI", tag, value_type, count) + value.ljust(4, b"\x00")
        elif value_type == 3:
            ifd += struct.pack("<HHIH", tag, value_type, count, value) + b"\x00\x00"
        else:
            ifd += struct.pack("<HHII", tag, value_type, count, value)
    ifd += struct.pack("<I", 0)

    return b"II" + struct.pack("<HI", 42, 8) + bytes(ifd) + bytes(external) + pixels
