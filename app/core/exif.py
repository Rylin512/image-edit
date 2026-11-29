"""Read, edit and embed EXIF metadata without a third-party dependency.

Qt only exposes the orientation tag through ``QImageReader`` and ``QImageWriter``
never writes EXIF at all. This module parses the TIFF-structured EXIF block
itself, keeps unknown tags byte-for-byte, and splices the block back into JPEG,
PNG and WebP files after Qt has saved the pixels. TIFF and BMP are read-only
here: rewriting those containers would mean re-encoding the image.

The model is intentionally small. IFD0, the Exif sub-IFD, the GPS sub-IFD and
the Interop sub-IFD round-trip; IFD1 (the embedded thumbnail) is dropped because
the pixels Qt hands us have usually been edited since the thumbnail was made.
"""

from __future__ import annotations

import logging
import os
import re
import struct
import zlib
from dataclasses import dataclass, field
from pathlib import Path

logger = logging.getLogger(__name__)

EXIF_PREFIX = b"Exif\x00\x00"
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
EXIF_WRITABLE_SUFFIXES = frozenset({".jpg", ".jpeg", ".png", ".webp"})

# EXIF/TIFF value types. See the TIFF 6.0 specification, section 2.
TYPE_BYTE = 1
TYPE_ASCII = 2
TYPE_SHORT = 3
TYPE_LONG = 4
TYPE_RATIONAL = 5
TYPE_SBYTE = 6
TYPE_UNDEFINED = 7
TYPE_SSHORT = 8
TYPE_SLONG = 9
TYPE_SRATIONAL = 10
TYPE_FLOAT = 11
TYPE_DOUBLE = 12

_TYPE_SIZES = {
    TYPE_BYTE: 1,
    TYPE_ASCII: 1,
    TYPE_SHORT: 2,
    TYPE_LONG: 4,
    TYPE_RATIONAL: 8,
    TYPE_SBYTE: 1,
    TYPE_UNDEFINED: 1,
    TYPE_SSHORT: 2,
    TYPE_SLONG: 4,
    TYPE_SRATIONAL: 8,
    TYPE_FLOAT: 4,
    TYPE_DOUBLE: 8,
}

# IFD0 tags.
TAG_IMAGE_DESCRIPTION = 0x010E
TAG_MAKE = 0x010F
TAG_MODEL = 0x0110
TAG_ORIENTATION = 0x0112
TAG_SOFTWARE = 0x0131
TAG_DATE_TIME = 0x0132
TAG_ARTIST = 0x013B
TAG_COPYRIGHT = 0x8298
TAG_EXIF_IFD = 0x8769
TAG_GPS_IFD = 0x8825

# A TIFF file *is* a TIFF structure, so its IFD0 also holds layout tags such as
# StripOffsets. Only these descriptive tags belong in an EXIF block that might
# later be embedded into a PNG or JPEG.
_TIFF_IFD0_TAGS = frozenset(
    {
        TAG_IMAGE_DESCRIPTION,
        TAG_MAKE,
        TAG_MODEL,
        TAG_ORIENTATION,
        TAG_SOFTWARE,
        TAG_DATE_TIME,
        TAG_ARTIST,
        TAG_COPYRIGHT,
    }
)

# Exif sub-IFD tags.
TAG_EXPOSURE_TIME = 0x829A
TAG_FNUMBER = 0x829D
TAG_ISO = 0x8827
TAG_DATETIME_ORIGINAL = 0x9003
TAG_EXPOSURE_BIAS = 0x9204
TAG_FLASH = 0x9209
TAG_FOCAL_LENGTH = 0x920A
TAG_USER_COMMENT = 0x9286
TAG_COLOR_SPACE = 0xA001
TAG_PIXEL_X = 0xA002
TAG_PIXEL_Y = 0xA003
TAG_INTEROP_IFD = 0xA005
TAG_WHITE_BALANCE = 0xA403
TAG_FOCAL_35MM = 0xA405
TAG_LENS_SPECIFICATION = 0xA432
TAG_LENS_MODEL = 0xA434

# GPS sub-IFD tags.
TAG_GPS_LATITUDE_REF = 0x0001
TAG_GPS_LATITUDE = 0x0002
TAG_GPS_LONGITUDE_REF = 0x0003
TAG_GPS_LONGITUDE = 0x0004
TAG_GPS_ALTITUDE_REF = 0x0005
TAG_GPS_ALTITUDE = 0x0006

# The dialog validates date fields with this before accepting.
DATE_PATTERN = re.compile(r"\d{4}:\d{2}:\d{2} \d{2}:\d{2}:\d{2}\Z")
_COMMENT_ASCII = b"ASCII\x00\x00\x00"
_COMMENT_UNICODE = b"UNICODE\x00"
_GPS_EPSILON = 1e-6


@dataclass(frozen=True)
class TextField:
    """One user-editable EXIF string field."""

    key: str
    label: str
    tag: int
    exif_ifd: bool = False
    comment: bool = False
    placeholder: str = ""


TEXT_FIELDS: tuple[TextField, ...] = (
    TextField("description", "图像描述", TAG_IMAGE_DESCRIPTION),
    TextField("artist", "作者", TAG_ARTIST),
    TextField("copyright", "版权", TAG_COPYRIGHT),
    TextField("software", "软件", TAG_SOFTWARE),
    TextField("date_time", "修改时间", TAG_DATE_TIME, placeholder="YYYY:MM:DD HH:MM:SS"),
    TextField(
        "date_original",
        "拍摄时间",
        TAG_DATETIME_ORIGINAL,
        exif_ifd=True,
        placeholder="YYYY:MM:DD HH:MM:SS",
    ),
    TextField("user_comment", "用户注释", TAG_USER_COMMENT, exif_ifd=True, comment=True),
)
_FIELDS_BY_KEY = {field_.key: field_ for field_ in TEXT_FIELDS}


@dataclass(frozen=True)
class Entry:
    """A raw TIFF entry: the value payload is kept exactly as stored."""

    type: int
    count: int
    data: bytes


@dataclass
class _Ifd:
    entries: dict[int, Entry] = field(default_factory=dict)


class ExifMetadata:
    """Parsed EXIF data that can be edited and serialised again."""

    def __init__(self, byteorder: str = "<") -> None:
        self.byteorder = byteorder
        self.ifd0 = _Ifd()
        self.exif = _Ifd()
        self.gps = _Ifd()
        self.interop = _Ifd()
        self._raw: bytes | None = None
        self._dirty = False

    # -- state -----------------------------------------------------------
    @property
    def is_empty(self) -> bool:
        return not any(ifd.entries for ifd in (self.ifd0, self.exif, self.gps, self.interop))

    def copy(self) -> ExifMetadata:
        clone = ExifMetadata(self.byteorder)
        clone.ifd0 = _Ifd(dict(self.ifd0.entries))
        clone.exif = _Ifd(dict(self.exif.entries))
        clone.gps = _Ifd(dict(self.gps.entries))
        clone.interop = _Ifd(dict(self.interop.entries))
        clone._raw = self._raw
        clone._dirty = self._dirty
        return clone

    def clear(self) -> None:
        """Drop every known IFD, including the camera and GPS data."""
        if self.is_empty:
            return
        self.ifd0.entries.clear()
        self.exif.entries.clear()
        self.gps.entries.clear()
        self.interop.entries.clear()
        self._touch()

    def _touch(self) -> None:
        self._dirty = True

    # -- text fields -----------------------------------------------------
    def get_text(self, key: str) -> str:
        field_ = _FIELDS_BY_KEY[key]
        ifd = self.exif if field_.exif_ifd else self.ifd0
        entry = ifd.entries.get(field_.tag)
        if entry is None:
            return ""
        if field_.comment:
            return _decode_user_comment(entry, self.byteorder)
        return _decode_text(entry)

    def set_text(self, key: str, value: str) -> None:
        field_ = _FIELDS_BY_KEY[key]
        ifd = self.exif if field_.exif_ifd else self.ifd0
        value = value.strip()
        if self.get_text(key) == value:
            return
        if not value:
            if ifd.entries.pop(field_.tag, None) is not None:
                self._touch()
            return
        if field_.comment:
            entry = _user_comment_entry(value, self.byteorder)
        else:
            # The spec says ASCII, but UTF-8 is what modern viewers expect for
            # names and descriptions that are not Latin.
            entry = _ascii_entry(value)
        ifd.entries[field_.tag] = entry
        self._touch()

    # -- GPS -------------------------------------------------------------
    @property
    def latitude(self) -> float | None:
        return _signed_coordinate(
            self.gps.entries, self.byteorder, TAG_GPS_LATITUDE_REF, TAG_GPS_LATITUDE
        )

    @property
    def longitude(self) -> float | None:
        return _signed_coordinate(
            self.gps.entries, self.byteorder, TAG_GPS_LONGITUDE_REF, TAG_GPS_LONGITUDE
        )

    @property
    def altitude(self) -> float | None:
        entry = self.gps.entries.get(TAG_GPS_ALTITUDE)
        if entry is None:
            return None
        values = _read_rationals(entry, self.byteorder)
        if not values:
            return None
        ref = self.gps.entries.get(TAG_GPS_ALTITUDE_REF)
        below = ref is not None and _integer_value(ref, self.byteorder) not in (None, 0)
        return -values[0] if below else values[0]

    def set_latitude(self, value: float | None) -> None:
        self._set_coordinate(TAG_GPS_LATITUDE_REF, TAG_GPS_LATITUDE, value, "N", "S")

    def set_longitude(self, value: float | None) -> None:
        self._set_coordinate(TAG_GPS_LONGITUDE_REF, TAG_GPS_LONGITUDE, value, "E", "W")

    def set_altitude(self, value: float | None) -> None:
        current = self.altitude
        if value is None:
            if current is None:
                return
            self.gps.entries.pop(TAG_GPS_ALTITUDE, None)
            self.gps.entries.pop(TAG_GPS_ALTITUDE_REF, None)
            self._touch()
            return
        if current is not None and abs(current - value) < _GPS_EPSILON:
            return
        below = value < 0
        self.gps.entries[TAG_GPS_ALTITUDE_REF] = _byte_entry(1 if below else 0)
        scaled = int(round(abs(value) * 100))
        self.gps.entries[TAG_GPS_ALTITUDE] = _rational_entry([(scaled, 100)], self.byteorder)
        self._touch()

    def _set_coordinate(
        self,
        ref_tag: int,
        value_tag: int,
        value: float | None,
        positive: str,
        negative: str,
    ) -> None:
        current = _signed_coordinate(self.gps.entries, self.byteorder, ref_tag, value_tag)
        if value is None:
            if current is None:
                return
            self.gps.entries.pop(value_tag, None)
            self.gps.entries.pop(ref_tag, None)
            self._touch()
            return
        if current is not None and abs(current - value) < _GPS_EPSILON:
            return
        self.gps.entries[ref_tag] = _ascii_entry(positive if value >= 0 else negative)
        self.gps.entries[value_tag] = _coordinate_entry(value, self.byteorder)
        self._touch()

    # -- derived fixes ---------------------------------------------------
    def normalize_orientation(self) -> None:
        """Declare the pixels upright after a reader applied the rotation tag."""
        entry = self.ifd0.entries.get(TAG_ORIENTATION)
        if entry is None:
            return
        if _integer_value(entry, self.byteorder) == 1:
            return
        self.ifd0.entries[TAG_ORIENTATION] = _short_entry(1, self.byteorder)
        self._touch()

    def update_pixel_dimensions(self, width: int, height: int) -> None:
        if self.is_empty:
            return
        current = (
            _integer_value(self.exif.entries.get(TAG_PIXEL_X), self.byteorder),
            _integer_value(self.exif.entries.get(TAG_PIXEL_Y), self.byteorder),
        )
        if current == (width, height):
            return
        self.exif.entries[TAG_PIXEL_X] = _long_entry(width, self.byteorder)
        self.exif.entries[TAG_PIXEL_Y] = _long_entry(height, self.byteorder)
        self._touch()

    # -- display ---------------------------------------------------------
    def technical_rows(self) -> list[tuple[str, str]]:
        """Readable camera facts for the dialog's information tab."""
        rows: list[tuple[str, str]] = []
        make = _text_value(self.ifd0.entries.get(TAG_MAKE))
        model = _text_value(self.ifd0.entries.get(TAG_MODEL))
        _add_row(rows, "相机", " ".join(part for part in (make, model) if part))

        lens = _text_value(self.exif.entries.get(TAG_LENS_MODEL))
        if not lens:
            lens = _format_lens_spec(self.exif.entries.get(TAG_LENS_SPECIFICATION), self.byteorder)
        _add_row(rows, "镜头", lens)

        _add_row(rows, "拍摄时间", _text_value(self.exif.entries.get(TAG_DATETIME_ORIGINAL)))
        _add_row(
            rows,
            "曝光时间",
            _format_exposure(_first_rational(self.exif.entries, TAG_EXPOSURE_TIME, self)),
        )
        _add_row(
            rows,
            "光圈",
            _format_aperture(_first_rational(self.exif.entries, TAG_FNUMBER, self)),
        )

        iso = _integer_value(self.exif.entries.get(TAG_ISO), self.byteorder)
        _add_row(rows, "ISO", f"ISO {iso}" if iso else "")

        focal = _first_rational(self.exif.entries, TAG_FOCAL_LENGTH, self)
        _add_row(rows, "焦距", f"{focal:g} mm" if focal else "")

        focal_35 = _integer_value(self.exif.entries.get(TAG_FOCAL_35MM), self.byteorder)
        _add_row(rows, "等效焦距", f"{focal_35} mm" if focal_35 else "")

        bias = _first_rational(self.exif.entries, TAG_EXPOSURE_BIAS, self, signed=True)
        _add_row(rows, "曝光补偿", f"{bias:+g} EV" if bias is not None else "")

        flash = _integer_value(self.exif.entries.get(TAG_FLASH), self.byteorder)
        if flash is not None:
            _add_row(rows, "闪光灯", "已闪光" if flash & 1 else "未闪光")

        white_balance = _integer_value(self.exif.entries.get(TAG_WHITE_BALANCE), self.byteorder)
        if white_balance is not None:
            _add_row(rows, "白平衡", "手动" if white_balance == 1 else "自动")

        color_space = _integer_value(self.exif.entries.get(TAG_COLOR_SPACE), self.byteorder)
        _add_row(rows, "色彩空间", _COLOUR_SPACES.get(color_space, ""))  # type: ignore[arg-type]

        width = _integer_value(self.exif.entries.get(TAG_PIXEL_X), self.byteorder)
        height = _integer_value(self.exif.entries.get(TAG_PIXEL_Y), self.byteorder)
        if width and height:
            _add_row(rows, "像素尺寸", f"{width} × {height}")

        _add_row(rows, "位置", self._format_position())
        return rows

    def _format_position(self) -> str:
        latitude, longitude = self.latitude, self.longitude
        if latitude is None or longitude is None:
            return ""
        parts = [
            _format_coordinate(latitude, "N", "S"),
            _format_coordinate(longitude, "E", "W"),
        ]
        altitude = self.altitude
        if altitude is not None:
            parts.append(f"{altitude:.1f} m")
        return ", ".join(parts)

    # -- serialisation ---------------------------------------------------
    def to_bytes(self) -> bytes:
        """The TIFF block, reused verbatim until something is edited."""
        if self.is_empty:
            return b""
        if self._raw is not None and not self._dirty:
            return self._raw
        return self._serialize()

    def _serialize(self) -> bytes:
        bo = self.byteorder
        ifd0_entries = dict(self.ifd0.entries)
        exif_entries = dict(self.exif.entries)
        gps_entries = dict(self.gps.entries)
        interop_entries = dict(self.interop.entries)

        if interop_entries:
            exif_entries[TAG_INTEROP_IFD] = _long_entry(0, bo)
        if exif_entries:
            ifd0_entries[TAG_EXIF_IFD] = _long_entry(0, bo)
        if gps_entries:
            ifd0_entries[TAG_GPS_IFD] = _long_entry(0, bo)

        # Sizes depend only on tag types and payload lengths, never on the
        # offset values, so the placeholders above are enough to lay the file
        # out before the real pointers are known.
        ifd0_offset = 8
        exif_offset = ifd0_offset + len(_encode_ifd(ifd0_entries, bo, ifd0_offset, 0))
        gps_offset = exif_offset + (
            len(_encode_ifd(exif_entries, bo, exif_offset, 0)) if exif_entries else 0
        )
        interop_offset = gps_offset + (
            len(_encode_ifd(gps_entries, bo, gps_offset, 0)) if gps_entries else 0
        )

        if interop_entries:
            exif_entries[TAG_INTEROP_IFD] = _long_entry(interop_offset, bo)
        if exif_entries:
            ifd0_entries[TAG_EXIF_IFD] = _long_entry(exif_offset, bo)
        if gps_entries:
            ifd0_entries[TAG_GPS_IFD] = _long_entry(gps_offset, bo)

        marker = b"II" if bo == "<" else b"MM"
        blob = bytearray(marker + struct.pack(bo + "HI", 42, ifd0_offset))
        blob += _encode_ifd(ifd0_entries, bo, ifd0_offset, 0)
        if exif_entries:
            blob += _encode_ifd(exif_entries, bo, exif_offset, 0)
        if gps_entries:
            blob += _encode_ifd(gps_entries, bo, gps_offset, 0)
        if interop_entries:
            blob += _encode_ifd(interop_entries, bo, interop_offset, 0)
        return bytes(blob)


_COLOUR_SPACES = {1: "sRGB", 2: "Adobe RGB", 0xFFFF: "未校准"}


# -- parsing -------------------------------------------------------------
def _parse(tiff: bytes) -> ExifMetadata:
    if len(tiff) < 8:
        raise ValueError("EXIF block is too short")
    if tiff[:2] == b"II":
        bo = "<"
    elif tiff[:2] == b"MM":
        bo = ">"
    else:
        raise ValueError("Unknown EXIF byte order")
    if struct.unpack_from(bo + "H", tiff, 2)[0] != 42:
        raise ValueError("Not a TIFF header")

    metadata = ExifMetadata(bo)
    ifd0_offset = struct.unpack_from(bo + "I", tiff, 4)[0]
    metadata.ifd0.entries, _ = _read_ifd(tiff, ifd0_offset, bo)

    exif_offset = _entry_uint(metadata.ifd0.entries.pop(TAG_EXIF_IFD, None), bo)
    gps_offset = _entry_uint(metadata.ifd0.entries.pop(TAG_GPS_IFD, None), bo)
    if exif_offset:
        metadata.exif.entries, _ = _read_ifd(tiff, exif_offset, bo)
        interop_offset = _entry_uint(metadata.exif.entries.pop(TAG_INTEROP_IFD, None), bo)
        if interop_offset:
            metadata.interop.entries, _ = _read_ifd(tiff, interop_offset, bo)
    if gps_offset:
        metadata.gps.entries, _ = _read_ifd(tiff, gps_offset, bo)

    metadata._raw = tiff
    return metadata


def _read_ifd(tiff: bytes, offset: int, bo: str) -> tuple[dict[int, Entry], int]:
    if offset <= 0 or offset + 2 > len(tiff):
        raise ValueError("IFD offset is outside the EXIF block")
    count = struct.unpack_from(bo + "H", tiff, offset)[0]
    entries: dict[int, Entry] = {}
    position = offset + 2
    for _ in range(count):
        if position + 12 > len(tiff):
            break
        tag, value_type, value_count = struct.unpack_from(bo + "HHI", tiff, position)
        position += 12
        unit = _TYPE_SIZES.get(value_type)
        if unit is None or value_count == 0:
            continue
        total = unit * value_count
        if total > 4:
            value_offset = struct.unpack_from(bo + "I", tiff, position - 4)[0]
            if value_offset + total > len(tiff):
                continue
            payload = tiff[value_offset : value_offset + total]
        else:
            payload = tiff[position - 4 : position - 4 + total]
        entries[tag] = Entry(value_type, value_count, bytes(payload))
    next_position = offset + 2 + 12 * count
    next_offset = 0
    if next_position + 4 <= len(tiff):
        next_offset = struct.unpack_from(bo + "I", tiff, next_position)[0]
    return entries, next_offset


def parse_exif(tiff: bytes) -> ExifMetadata | None:
    """Parse a raw TIFF/EXIF block, returning None when it is malformed."""
    try:
        return _parse(tiff)
    except (ValueError, struct.error, IndexError):
        logger.warning("Ignoring malformed EXIF data")
        return None


# -- entry helpers -------------------------------------------------------
def _ascii_entry(text: str) -> Entry:
    data = text.encode("utf-8") + b"\x00"
    return Entry(TYPE_ASCII, len(data), data)


def _byte_entry(value: int) -> Entry:
    return Entry(TYPE_BYTE, 1, bytes((value & 0xFF,)))


def _short_entry(value: int, bo: str) -> Entry:
    return Entry(TYPE_SHORT, 1, struct.pack(bo + "H", value & 0xFFFF))


def _long_entry(value: int, bo: str) -> Entry:
    return Entry(TYPE_LONG, 1, struct.pack(bo + "I", value))


def _rational_entry(values: list[tuple[int, int]], bo: str) -> Entry:
    data = b"".join(
        struct.pack(bo + "II", numerator, denominator) for numerator, denominator in values
    )
    return Entry(TYPE_RATIONAL, len(values), data)


def _user_comment_entry(text: str, bo: str) -> Entry:
    codec = "utf-16-le" if bo == "<" else "utf-16-be"
    data = _COMMENT_UNICODE + text.encode(codec)
    return Entry(TYPE_UNDEFINED, len(data), data)


def _coordinate_entry(value: float, bo: str) -> Entry:
    scaled = int(round(abs(value) * 3600 * 10000))
    degrees, rest = divmod(scaled, 3600 * 10000)
    minutes, seconds = divmod(rest, 60 * 10000)
    return _rational_entry([(degrees, 1), (minutes, 1), (seconds, 10000)], bo)


def _decode_text(entry: Entry) -> str:
    raw = entry.data.split(b"\x00", 1)[0]
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("latin-1")


def _text_value(entry: Entry | None) -> str:
    return _decode_text(entry) if entry is not None else ""


def _decode_user_comment(entry: Entry, bo: str) -> str:
    raw = entry.data
    if raw.startswith(_COMMENT_UNICODE):
        codec = "utf-16-le" if bo == "<" else "utf-16-be"
        text = raw[8:].decode(codec, "replace")
    else:
        text = (
            raw[8:].decode("utf-8", "replace")
            if raw.startswith(_COMMENT_ASCII)
            else raw.decode("utf-8", "replace")
        )
    return text.split("\x00", 1)[0].strip()


def _integer_value(entry: Entry | None, bo: str) -> int | None:
    if entry is None:
        return None
    if entry.type in (TYPE_BYTE, TYPE_UNDEFINED):
        return entry.data[0] if entry.data else None
    if entry.type == TYPE_SHORT and len(entry.data) >= 2:
        return struct.unpack_from(bo + "H", entry.data)[0]
    if entry.type == TYPE_LONG and len(entry.data) >= 4:
        return struct.unpack_from(bo + "I", entry.data)[0]
    return None


def _entry_uint(entry: Entry | None, bo: str) -> int | None:
    if entry is None or entry.type != TYPE_LONG or len(entry.data) < 4:
        return None
    return struct.unpack_from(bo + "I", entry.data)[0]


def _read_rationals(entry: Entry, bo: str, *, signed: bool = False) -> list[float]:
    if entry.type not in (TYPE_RATIONAL, TYPE_SRATIONAL):
        return []
    fmt = bo + ("ii" if signed else "II")
    values: list[float] = []
    for index in range(entry.count):
        start = index * 8
        if start + 8 > len(entry.data):
            break
        numerator, denominator = struct.unpack_from(fmt, entry.data, start)
        values.append(numerator / denominator if denominator else 0.0)
    return values


def _first_rational(
    entries: dict[int, Entry],
    tag: int,
    metadata: ExifMetadata,
    *,
    signed: bool = False,
) -> float | None:
    entry = entries.get(tag)
    if entry is None:
        return None
    values = _read_rationals(entry, metadata.byteorder, signed=signed)
    return values[0] if values else None


def _signed_coordinate(
    entries: dict[int, Entry], bo: str, ref_tag: int, value_tag: int
) -> float | None:
    entry = entries.get(value_tag)
    if entry is None:
        return None
    values = _read_rationals(entry, bo)
    if not values:
        return None
    degrees = values[0]
    if len(values) > 1:
        degrees += values[1] / 60
    if len(values) > 2:
        degrees += values[2] / 3600
    ref = _text_value(entries.get(ref_tag)).upper()
    return -degrees if ref in {"S", "W"} else degrees


# -- formatting ----------------------------------------------------------
def _format_exposure(seconds: float | None) -> str:
    if seconds is None or seconds <= 0:
        return ""
    if seconds < 1:
        return f"1/{round(1 / seconds)} 秒"
    return f"{seconds:g} 秒"


def _format_aperture(fnumber: float | None) -> str:
    return f"f/{fnumber:g}" if fnumber else ""


def _format_coordinate(value: float, positive: str, negative: str) -> str:
    return f"{abs(value):.6f}° {positive if value >= 0 else negative}"


def _format_lens_spec(entry: Entry | None, bo: str) -> str:
    if entry is None:
        return ""
    values = _read_rationals(entry, bo)
    if len(values) < 4 or not all(values):
        return ""
    if values[0] == values[1] and values[2] == values[3]:
        return f"{values[0]:g} mm f/{values[2]:g}"
    return f"{values[0]:g}-{values[1]:g} mm f/{values[2]:g}-{values[3]:g}"


def _add_row(rows: list[tuple[str, str]], label: str, value: str) -> None:
    if value:
        rows.append((label, value))


# -- encoding the block --------------------------------------------------
def _encode_ifd(entries: dict[int, Entry], bo: str, base: int, next_ifd: int) -> bytes:
    """Serialise one IFD; ``base`` is its absolute offset in the EXIF block."""
    ordered = sorted(entries.items())
    table_size = 2 + 12 * len(ordered) + 4
    out = bytearray(struct.pack(bo + "H", len(ordered)))
    overflow = bytearray()
    for tag, entry in ordered:
        out += struct.pack(bo + "HHI", tag, entry.type, entry.count)
        if len(entry.data) <= 4:
            out += entry.data.ljust(4, b"\x00")
        else:
            out += struct.pack(bo + "I", base + table_size + len(overflow))
            overflow += entry.data
            if len(overflow) & 1:
                overflow += b"\x00"
    out += struct.pack(bo + "I", next_ifd)
    out += overflow
    return bytes(out)


# -- container handling --------------------------------------------------
def _jpeg_segments(raw: bytes) -> tuple[list[bytes], bytes] | None:
    """Split a JPEG into its pre-SOS segments and the SOS-to-EOI tail."""
    if not raw.startswith(b"\xff\xd8"):
        return None
    segments: list[bytes] = []
    position = 2
    while position < len(raw):
        start = position
        if raw[position] != 0xFF:
            return None
        while position < len(raw) and raw[position] == 0xFF:
            position += 1
        if position >= len(raw):
            return None
        marker = raw[position]
        position += 1
        if marker == 0xDA:
            return segments, raw[start:]
        if marker == 0xD9 or 0xD0 <= marker <= 0xD8 or marker == 0x01:
            segments.append(raw[start:position])
            continue
        if position + 2 > len(raw):
            return None
        length = struct.unpack_from(">H", raw, position)[0]
        if length < 2:
            return None
        end = position + length
        if end > len(raw):
            return None
        segments.append(raw[start:end])
        position = end
    return None


def _is_exif_app1(segment: bytes) -> bool:
    return segment[:2] == b"\xff\xe1" and segment[4:10] == EXIF_PREFIX


def _jpeg_block(raw: bytes) -> bytes | None:
    split = _jpeg_segments(raw)
    if split is None:
        return None
    for segment in split[0]:
        if _is_exif_app1(segment) and len(segment) >= 10:
            return segment[10:]
    return None


def _jpeg_with_exif(raw: bytes, tiff: bytes) -> bytes | None:
    payload = EXIF_PREFIX + tiff
    if len(payload) + 2 > 0xFFFF:
        logger.warning("EXIF block is too large for a JPEG APP1 segment")
        return None
    split = _jpeg_segments(raw)
    if split is None:
        return None
    segments, tail = split
    kept = [segment for segment in segments if not _is_exif_app1(segment)]
    # Keep APP0/JFIF first, as old decoders expect, then the new EXIF segment.
    insert_at = 0
    while insert_at < len(kept) and kept[insert_at][:2] == b"\xff\xe0":
        insert_at += 1
    segment = b"\xff\xe1" + struct.pack(">H", len(payload) + 2) + payload
    body = b"".join(kept[:insert_at]) + segment + b"".join(kept[insert_at:]) + tail
    return b"\xff\xd8" + body


def _png_chunk(chunk_type: bytes, payload: bytes) -> bytes:
    crc = zlib.crc32(chunk_type + payload) & 0xFFFFFFFF
    return struct.pack(">I", len(payload)) + chunk_type + payload + struct.pack(">I", crc)


def _png_chunks(raw: bytes) -> list[tuple[bytes, bytes]] | None:
    if not raw.startswith(PNG_SIGNATURE):
        return None
    chunks: list[tuple[bytes, bytes]] = []
    position = len(PNG_SIGNATURE)
    while position + 8 <= len(raw):
        length = struct.unpack_from(">I", raw, position)[0]
        chunk_type = raw[position + 4 : position + 8]
        end = position + 12 + length
        if end > len(raw):
            return None
        chunks.append((chunk_type, raw[position:end]))
        position = end
        if chunk_type == b"IEND":
            break
    return chunks


def _png_block(raw: bytes) -> bytes | None:
    chunks = _png_chunks(raw)
    if chunks is None:
        return None
    for chunk_type, blob in chunks:
        if chunk_type == b"eXIf":
            payload = blob[8:-4]
            return payload[6:] if payload.startswith(EXIF_PREFIX) else payload
    return None


def _png_with_exif(raw: bytes, tiff: bytes) -> bytes | None:
    chunks = _png_chunks(raw)
    if chunks is None:
        return None
    new_chunk = _png_chunk(b"eXIf", tiff)
    out = bytearray(PNG_SIGNATURE)
    inserted = False
    for chunk_type, blob in chunks:
        if chunk_type == b"eXIf":
            continue
        if not inserted and chunk_type != b"IHDR":
            out += new_chunk
            inserted = True
        out += blob
    if not inserted:
        out += new_chunk
    return bytes(out)


def _riff_chunk(fourcc: bytes, payload: bytes) -> bytes:
    chunk = fourcc + struct.pack("<I", len(payload)) + payload
    return chunk + b"\x00" if len(payload) & 1 else chunk


def _webp_chunks(raw: bytes) -> list[tuple[bytes, bytes]] | None:
    if raw[:4] != b"RIFF" or raw[8:12] != b"WEBP":
        return None
    chunks: list[tuple[bytes, bytes]] = []
    position = 12
    while position + 8 <= len(raw):
        fourcc = raw[position : position + 4]
        length = struct.unpack_from("<I", raw, position + 4)[0]
        end = position + 8 + length
        if end > len(raw):
            return None
        padded_end = min(end + (length & 1), len(raw))
        # Keep the pad byte so concatenating chunks rebuilds the RIFF layout.
        chunks.append((fourcc, raw[position:padded_end]))
        position = padded_end
    return chunks


def _webp_block(raw: bytes) -> bytes | None:
    chunks = _webp_chunks(raw)
    if chunks is None:
        return None
    for fourcc, blob in chunks:
        if fourcc == b"EXIF":
            length = struct.unpack_from("<I", blob, 4)[0]
            payload = blob[8 : 8 + length]
            return payload[6:] if payload.startswith(EXIF_PREFIX) else payload
    return None


def _webp_canvas(chunks: list[tuple[bytes, bytes]]) -> tuple[int, int, bool] | None:
    """Width, height and alpha flag from a simple (non-extended) WebP."""
    for fourcc, blob in chunks:
        payload = blob[8:]
        if fourcc == b"VP8 " and len(payload) >= 10:
            if payload[3:6] == b"\x9d\x01\x2a":
                width = struct.unpack_from("<H", payload, 6)[0] & 0x3FFF
                height = struct.unpack_from("<H", payload, 8)[0] & 0x3FFF
                return width, height, False
        elif fourcc == b"VP8L" and len(payload) >= 5 and payload[0] == 0x2F:
            bits = struct.unpack_from("<I", payload, 1)[0]
            width = (bits & 0x3FFF) + 1
            height = ((bits >> 14) & 0x3FFF) + 1
            return width, height, bool((bits >> 28) & 1)
    return None


def _webp_with_exif(raw: bytes, tiff: bytes) -> bytes | None:
    chunks = _webp_chunks(raw)
    if chunks is None:
        return None
    kept = [(fourcc, blob) for fourcc, blob in chunks if fourcc != b"EXIF"]
    extended = next((blob for fourcc, blob in kept if fourcc == b"VP8X"), None)
    if extended is not None:
        length = struct.unpack_from("<I", extended, 4)[0]
        payload = extended[8 : 8 + length]
        payload = bytes((payload[0] | 0x08,)) + payload[1:]
        kept = [
            (fourcc, _riff_chunk(b"VP8X", payload) if fourcc == b"VP8X" else blob)
            for fourcc, blob in kept
        ]
    else:
        canvas = _webp_canvas(kept)
        if canvas is None:
            logger.warning("Cannot add EXIF to a WebP without readable dimensions")
            return None
        width, height, alpha = canvas
        flags = 0x08 | (0x10 if alpha else 0)
        payload = bytes((flags, 0, 0, 0)) + _uint24(width - 1) + _uint24(height - 1)
        kept.insert(0, (b"VP8X", _riff_chunk(b"VP8X", payload)))
    kept.append((b"EXIF", _riff_chunk(b"EXIF", tiff)))
    body = b"WEBP" + b"".join(blob for _, blob in kept)
    return b"RIFF" + struct.pack("<I", len(body)) + body


def _uint24(value: int) -> bytes:
    return value.to_bytes(3, "little")


# -- public file API -----------------------------------------------------
def _tiff_block(data: bytes) -> bytes | None:
    if data[:2] == b"\xff\xd8":
        return _jpeg_block(data)
    if data[:8] == PNG_SIGNATURE:
        return _png_block(data)
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return _webp_block(data)
    if data[:4] in (b"II*\x00", b"MM\x00*"):
        return data
    return None


def read_exif(path: str | Path) -> ExifMetadata | None:
    """Read EXIF from a JPEG, PNG, WebP or TIFF file."""
    try:
        data = Path(path).read_bytes()
    except OSError:
        return None
    block = _tiff_block(data)
    metadata = parse_exif(block) if block is not None else None
    if metadata is not None and data[:4] in (b"II*\x00", b"MM\x00*"):
        metadata.ifd0.entries = {
            tag: entry for tag, entry in metadata.ifd0.entries.items() if tag in _TIFF_IFD0_TAGS
        }
        # The raw file is a TIFF image, not a standalone EXIF block; rebuilding
        # keeps the layout tags out if this metadata is saved into another form.
        metadata._raw = None
        metadata._dirty = True
    return metadata


def supports_exif_write(path: str | Path) -> bool:
    return Path(path).suffix.lower() in EXIF_WRITABLE_SUFFIXES


def embed_exif(path: str | Path, metadata: ExifMetadata | None) -> bool:
    """Splice ``metadata`` into an already saved JPEG, PNG or WebP file.

    Returns False when the container is unsupported or the file could not be
    rewritten. An empty metadata object means "nothing to write": the container
    was written by Qt just now, so it carries no old EXIF to strip.
    """
    if metadata is None or metadata.is_empty:
        return True
    target = Path(path)
    if not supports_exif_write(target):
        return False
    try:
        raw = target.read_bytes()
    except OSError:
        logger.warning("Could not read %s while embedding EXIF", target)
        return False

    suffix = target.suffix.lower()
    if suffix in {".jpg", ".jpeg"}:
        updated = _jpeg_with_exif(raw, metadata.to_bytes())
    elif suffix == ".png":
        updated = _png_with_exif(raw, metadata.to_bytes())
    else:
        updated = _webp_with_exif(raw, metadata.to_bytes())

    if updated is None:
        logger.warning("Could not embed EXIF into %s", target)
        return False

    temporary = target.with_name(f".{target.name}.exif.tmp")
    try:
        temporary.write_bytes(updated)
        os.replace(temporary, target)
    except OSError:
        logger.warning("Could not write EXIF back to %s", target, exc_info=True)
        temporary.unlink(missing_ok=True)
        return False
    return True
