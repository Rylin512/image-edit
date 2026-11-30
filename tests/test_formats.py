from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtCore import QSize
from PySide6.QtGui import QColor, QImage

from app.core.formats import (
    Decoder,
    DecodeResult,
    decoder_for,
    known_suffixes,
    load_image,
    module_available,
    open_filter,
    qt_suffixes,
    register_decoder,
    supported_suffixes,
    unregister_decoder,
)


def make_image(width: int = 4, height: int = 3) -> QImage:
    image = QImage(width, height, QImage.Format.Format_RGB32)
    image.fill(QColor("#336699"))
    return image


def test_qt_reads_a_png(tmp_path: Path) -> None:
    path = tmp_path / "photo.png"
    assert make_image().save(str(path))

    result = load_image(path)

    assert not result.image.isNull()
    assert result.image.size() == QSize(4, 3)
    assert result.decoder == "qt"
    assert not result.error


def test_missing_file_reports_an_error(tmp_path: Path) -> None:
    result = load_image(tmp_path / "missing.png")

    assert result.image.isNull()
    assert result.error


def test_registered_decoder_is_used(tmp_path: Path) -> None:
    path = tmp_path / "photo.magic"
    path.write_bytes(b"not really an image")
    calls: list[Path] = []

    def load(target: Path) -> DecodeResult:
        calls.append(target)
        return DecodeResult(make_image(2, 5), orientation_applied=True, decoder="fake")

    register_decoder(
        Decoder(
            key="fake-test",
            label="假格式",
            suffixes=frozenset({".magic"}),
            load=load,
            priority=100,
        )
    )
    try:
        result = load_image(path)
    finally:
        unregister_decoder("fake-test")

    assert result.decoder == "fake"
    assert result.image.size() == QSize(2, 5)
    assert result.orientation_applied
    assert calls == [path]


def test_missing_dependency_is_reported(tmp_path: Path) -> None:
    path = tmp_path / "photo.zzz"
    path.write_bytes(b"x")
    register_decoder(
        Decoder(
            key="missing-test",
            label="缺依赖格式",
            suffixes=frozenset({".zzz"}),
            load=lambda target: DecodeResult(make_image()),
            module="image_edit_no_such_module",
            hint="pip install nothing",
            priority=100,
        )
    )
    try:
        result = load_image(path)
    finally:
        unregister_decoder("missing-test")

    assert result.image.isNull()
    assert "image_edit_no_such_module" in result.error
    assert "pip install nothing" in result.error


def test_available_decoder_wins_over_a_missing_one(tmp_path: Path) -> None:
    path = tmp_path / "photo.mix"
    path.write_bytes(b"x")
    register_decoder(
        Decoder(
            "unavailable-test",
            "缺失",
            frozenset({".mix"}),
            lambda target: DecodeResult(make_image(1, 1), decoder="missing"),
            module="image_edit_no_such_module",
            priority=100,
        )
    )
    register_decoder(
        Decoder(
            "available-test",
            "可用",
            frozenset({".mix"}),
            lambda target: DecodeResult(make_image(2, 2), decoder="available"),
            priority=0,
        )
    )
    try:
        chosen = decoder_for(path)
        result = load_image(path)
    finally:
        unregister_decoder("unavailable-test")
        unregister_decoder("available-test")

    assert chosen is not None and chosen.key == "available-test"
    assert result.decoder == "available"


def test_filters_cover_qt_and_known_raw_suffixes() -> None:
    text = open_filter()
    suffixes = known_suffixes()

    assert "*.png" in text
    assert "所有文件 (*)" in text
    assert ".png" in qt_suffixes()
    assert ".cr2" in suffixes
    assert ".dng" in suffixes
    assert ".heic" in suffixes
    if not module_available("rawpy"):
        assert "*.cr2" not in text
        assert ".cr2" not in supported_suffixes()


def test_pillow_decoder_reads_a_jpeg2000_file(tmp_path: Path) -> None:
    pytest.importorskip("PIL")
    from PIL import Image

    path = tmp_path / "photo.jp2"
    try:
        Image.new("RGB", (5, 4), (10, 20, 30)).save(path, "JPEG2000")
    except (OSError, ValueError):
        pytest.skip("this Pillow build has no JPEG 2000 encoder")

    result = load_image(path)

    assert result.decoder == "pillow"
    assert result.image.size() == QSize(5, 4)
    assert result.orientation_applied
