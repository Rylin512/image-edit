from __future__ import annotations

from pathlib import Path

from app.utils.files import (
    format_size,
    image_open_filter,
    is_supported_image,
    save_format_for_path,
    suffix_from_filter,
    write_bytes_atomically,
)


def test_suffix_from_filter() -> None:
    assert suffix_from_filter("PNG 图片 (*.png)") == ".png"
    assert suffix_from_filter("JPEG 图片 (*.jpg *.jpeg)") == ".jpg"
    assert suffix_from_filter("WebP 图片 (*.webp)") == ".webp"
    assert suffix_from_filter("未知过滤器") == ".png"


def test_is_supported_image() -> None:
    assert is_supported_image("photo.PNG")
    assert is_supported_image("photo.jpeg")
    assert is_supported_image("photo.webp")
    assert is_supported_image("photo.CR2")
    assert is_supported_image("photo.dng")
    assert is_supported_image("photo.heic")
    assert not is_supported_image("notes.txt")
    assert not is_supported_image("archive.zip")


def test_save_format_for_path() -> None:
    assert save_format_for_path("photo.png") == "png"
    assert save_format_for_path(Path("photo.JPG")) == "jpeg"
    assert save_format_for_path("photo.jpeg") == "jpeg"
    assert save_format_for_path("photo.tif") == "tiff"
    assert save_format_for_path("notes.txt") is None
    assert save_format_for_path("no_extension") is None
    assert save_format_for_path("photo.cr2") is None


def test_open_filter_lists_known_formats() -> None:
    text = image_open_filter()

    assert "*.png" in text
    assert "所有文件 (*)" in text


def test_format_size() -> None:
    assert format_size(512) == "512 B"
    assert format_size(1536) == "1.5 KB"
    assert format_size(3 * 1024 * 1024) == "3.00 MB"


def test_write_bytes_atomically_replaces_the_file(tmp_path: Path) -> None:
    target = tmp_path / "out.bin"
    target.write_bytes(b"old")

    write_bytes_atomically(target, b"new")

    assert target.read_bytes() == b"new"
    assert not list(tmp_path.glob(".out.bin.tmp*"))
