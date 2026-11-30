from __future__ import annotations

import struct
import zlib
from pathlib import Path

import pytest

from app.core.exif import (
    EXIF_PREFIX,
    TAG_FNUMBER,
    TAG_ISO,
    TAG_MAKE,
    TAG_MODEL,
    TAG_ORIENTATION,
    TYPE_SHORT,
    Entry,
    ExifMetadata,
    _ascii_entry,
    _long_entry,
    _rational_entry,
    _short_entry,
    embed_exif,
    parse_exif,
    read_exif,
    supports_exif_write,
)

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def _metadata(byteorder: str = "<") -> ExifMetadata:
    metadata = ExifMetadata(byteorder)
    metadata.set_text("description", "河边日落")
    metadata.set_text("artist", "张三")
    metadata.set_text("copyright", "© 2026")
    metadata.set_text("date_original", "2026:11:29 18:40:00")
    metadata.set_text("user_comment", "Lightroom 导出")
    metadata.set_latitude(31.230416)
    metadata.set_longitude(-121.473701)
    metadata.set_altitude(12.5)
    return metadata


def _jpeg_bytes(app1: bytes | None = None) -> bytes:
    segments = b"\xff\xe0" + struct.pack(">H", 7) + b"JFIF\x00"
    if app1 is not None:
        segments += b"\xff\xe1" + struct.pack(">H", len(app1) + 2) + app1
    return b"\xff\xd8" + segments + b"\xff\xda\x00\x02" + b"scan"


def _png_chunk(chunk_type: bytes, payload: bytes) -> bytes:
    crc = zlib.crc32(chunk_type + payload) & 0xFFFFFFFF
    return struct.pack(">I", len(payload)) + chunk_type + payload + struct.pack(">I", crc)


def _png_bytes() -> bytes:
    ihdr = _png_chunk(b"IHDR", struct.pack(">IIBBBBB", 4, 3, 8, 2, 0, 0, 0))
    return PNG_SIGNATURE + ihdr + _png_chunk(b"IDAT", b"data") + _png_chunk(b"IEND", b"")


def _vp8l_chunk(width: int, height: int, alpha: bool = False) -> bytes:
    bits = (width - 1) | ((height - 1) << 14) | ((1 if alpha else 0) << 28)
    payload = b"\x2f" + struct.pack("<I", bits) + b"\x00\x00\x00\x00"
    chunk = b"VP8L" + struct.pack("<I", len(payload)) + payload
    return chunk + (b"\x00" if len(payload) & 1 else b"")


def _webp_bytes(with_header: bool = False, alpha: bool = False) -> bytes:
    chunks = _vp8l_chunk(640, 480, alpha)
    if with_header:
        vp8x = (
            b"VP8X"
            + struct.pack("<I", 10)
            + bytes((0x10 if alpha else 0, 0, 0, 0))
            + (639).to_bytes(3, "little")
            + (479).to_bytes(3, "little")
        )
        chunks = vp8x + chunks
    body = b"WEBP" + chunks
    return b"RIFF" + struct.pack("<I", len(body)) + body


@pytest.mark.parametrize("byteorder", ["<", ">"])
def test_text_and_gps_round_trip(byteorder: str) -> None:
    source = _metadata(byteorder)

    parsed = parse_exif(source.to_bytes())

    assert parsed is not None
    for key in ("description", "artist", "copyright", "date_original", "user_comment"):
        assert parsed.get_text(key) == source.get_text(key)
    assert parsed.latitude == pytest.approx(31.230416, abs=1e-6)
    assert parsed.longitude == pytest.approx(-121.473701, abs=1e-6)
    assert parsed.altitude == pytest.approx(12.5, abs=1e-6)


def test_untouched_block_is_reused_verbatim() -> None:
    original = _metadata().to_bytes()
    parsed = parse_exif(original)

    assert parsed is not None
    assert parsed.to_bytes() == original

    parsed.set_text("artist", "李四")

    assert parsed.to_bytes() != original
    assert parse_exif(parsed.to_bytes()).get_text("artist") == "李四"


def test_setting_the_same_values_is_a_no_op() -> None:
    original = _metadata().to_bytes()
    parsed = parse_exif(original)

    parsed.set_text("artist", "张三")
    parsed.set_latitude(31.230416)

    assert parsed.to_bytes() == original


def test_gps_fields_can_be_removed() -> None:
    metadata = _metadata()

    metadata.set_latitude(None)
    metadata.set_longitude(None)
    metadata.set_altitude(None)

    parsed = parse_exif(metadata.to_bytes())
    assert parsed is not None
    assert parsed.latitude is None
    assert parsed.longitude is None
    assert parsed.altitude is None


def test_clear_drops_the_whole_block() -> None:
    metadata = _metadata()

    metadata.clear()

    assert metadata.is_empty
    assert metadata.to_bytes() == b""


def test_orientation_is_normalised_once() -> None:
    metadata = _metadata()
    metadata.ifd0.entries[TAG_ORIENTATION] = Entry(TYPE_SHORT, 1, struct.pack("<H", 6))
    dirty = metadata.to_bytes()

    metadata.normalize_orientation()

    entry = metadata.ifd0.entries[TAG_ORIENTATION]
    assert struct.unpack("<H", entry.data)[0] == 1
    assert metadata.to_bytes() != dirty

    metadata.normalize_orientation()
    assert struct.unpack("<H", metadata.ifd0.entries[TAG_ORIENTATION].data)[0] == 1


def test_pixel_dimensions_are_updated_on_demand() -> None:
    metadata = _metadata()

    metadata.update_pixel_dimensions(4000, 3000)

    rows = dict(parse_exif(metadata.to_bytes()).technical_rows())
    assert rows["像素尺寸"] == "4000 × 3000"


def test_technical_rows_read_camera_facts() -> None:
    metadata = _metadata()
    metadata.ifd0.entries[TAG_MAKE] = _ascii_entry("Canon")
    metadata.ifd0.entries[TAG_MODEL] = _ascii_entry("EOS R6")
    metadata.exif.entries[TAG_FNUMBER] = _rational_entry([(28, 10)], "<")
    metadata.exif.entries[TAG_ISO] = _short_entry(400, "<")

    rows = dict(metadata.technical_rows())

    assert rows["相机"] == "Canon EOS R6"
    assert rows["光圈"] == "f/2.8"
    assert rows["ISO"] == "ISO 400"
    assert "31.230416° N" in rows["位置"]


@pytest.mark.parametrize("data", [b"", b"garbage", b"II*\x00", b"NOPE1234"])
def test_malformed_blocks_are_ignored(data: bytes) -> None:
    assert parse_exif(data) is None


def test_jpeg_embed_replaces_the_old_exif(tmp_path: Path) -> None:
    old = ExifMetadata()
    old.set_text("artist", "旧作者")
    path = tmp_path / "photo.jpg"
    path.write_bytes(_jpeg_bytes(EXIF_PREFIX + old.to_bytes()))

    assert embed_exif(path, _metadata())

    raw = path.read_bytes()
    assert raw.startswith(b"\xff\xd8\xff\xe0")
    assert raw.count(EXIF_PREFIX) == 1
    assert raw.endswith(b"\xff\xda\x00\x02scan")
    assert read_exif(path).get_text("artist") == "张三"


def test_png_embed_inserts_one_chunk_before_idat(tmp_path: Path) -> None:
    path = tmp_path / "photo.png"
    path.write_bytes(_png_bytes())

    assert embed_exif(path, _metadata())
    assert embed_exif(path, _metadata())

    raw = path.read_bytes()
    assert raw.count(b"eXIf") == 1
    assert raw.index(b"eXIf") < raw.index(b"IDAT")
    assert read_exif(path).get_text("description") == "河边日落"


def test_webp_embed_adds_the_extended_header(tmp_path: Path) -> None:
    path = tmp_path / "photo.webp"
    path.write_bytes(_webp_bytes())

    assert embed_exif(path, _metadata())

    raw = path.read_bytes()
    assert raw[8:12] == b"WEBP"
    assert raw.count(b"VP8X") == 1
    flags = raw[raw.index(b"VP8X") + 8]
    assert flags & 0x08
    canvas = raw[raw.index(b"VP8X") + 12 : raw.index(b"VP8X") + 18]
    assert canvas == (639).to_bytes(3, "little") + (479).to_bytes(3, "little")
    assert read_exif(path).get_text("copyright") == "© 2026"


def test_webp_embed_reuses_an_existing_header(tmp_path: Path) -> None:
    path = tmp_path / "photo.webp"
    path.write_bytes(_webp_bytes(with_header=True, alpha=True))

    assert embed_exif(path, _metadata())

    raw = path.read_bytes()
    assert raw.count(b"VP8X") == 1
    flags = raw[raw.index(b"VP8X") + 8]
    assert flags & 0x10
    assert flags & 0x08


def test_embed_leaves_unsupported_formats_alone(tmp_path: Path) -> None:
    path = tmp_path / "photo.tiff"
    path.write_bytes(b"II*\x00")
    original = path.read_bytes()

    assert not supports_exif_write(path)
    assert not embed_exif(path, _metadata())
    assert path.read_bytes() == original


def test_embed_with_empty_metadata_does_not_touch_the_file(tmp_path: Path) -> None:
    path = tmp_path / "photo.jpg"
    path.write_bytes(_jpeg_bytes())
    original = path.read_bytes()

    assert embed_exif(path, None)
    assert embed_exif(path, ExifMetadata())
    assert path.read_bytes() == original


def test_oversized_exif_is_rejected(tmp_path: Path) -> None:
    metadata = ExifMetadata()
    metadata.set_text("user_comment", "笔" * 40000)
    path = tmp_path / "photo.jpg"
    path.write_bytes(_jpeg_bytes())
    original = path.read_bytes()

    assert not embed_exif(path, metadata)
    assert path.read_bytes() == original


def test_tiff_source_drops_layout_tags(tmp_path: Path) -> None:
    source = _metadata()
    source.ifd0.entries[0x0111] = _long_entry(1234, "<")  # StripOffsets
    path = tmp_path / "photo.tif"
    path.write_bytes(source.to_bytes())

    stored = read_exif(path)

    assert stored is not None
    assert stored.get_text("artist") == "张三"
    assert 0x0111 not in stored.ifd0.entries
    assert parse_exif(stored.to_bytes()).get_text("artist") == "张三"


def test_read_exif_returns_none_for_other_files(tmp_path: Path) -> None:
    path = tmp_path / "notes.txt"
    path.write_bytes(b"hello")

    assert read_exif(path) is None
    assert read_exif(tmp_path / "missing.png") is None
