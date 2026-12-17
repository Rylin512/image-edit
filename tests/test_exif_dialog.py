from __future__ import annotations

import pytest
from PySide6.QtWidgets import QDialog, QMessageBox

from app.core.exif import ExifMetadata
from app.ui.exif_dialog import ExifDialog


def _metadata() -> ExifMetadata:
    metadata = ExifMetadata()
    metadata.set_text("artist", "张三")
    metadata.set_text("date_original", "2026:11:29 18:40:00")
    metadata.set_latitude(31.230416)
    metadata.set_altitude(12.5)
    return metadata


def test_dialog_populates_the_editable_fields(qapp) -> None:
    dialog = ExifDialog(_metadata())

    assert dialog._editors["artist"].text() == "张三"
    assert dialog._editors["date_original"].text() == "2026:11:29 18:40:00"
    assert dialog._latitude.text() == "31.230416"
    assert dialog._altitude.text() == "12.5"


def test_dialog_returns_the_edited_metadata(qapp) -> None:
    dialog = ExifDialog(_metadata())

    dialog._editors["artist"].setText("李四")
    dialog._latitude.setText("-33.8688")
    result = dialog.metadata

    assert result.get_text("artist") == "李四"
    assert result.latitude == pytest.approx(-33.8688, abs=1e-6)
    assert result.get_text("date_original") == "2026:11:29 18:40:00"


def test_clearing_empties_every_field(qapp) -> None:
    dialog = ExifDialog(_metadata())

    dialog._clear_metadata()

    assert dialog.metadata.is_empty
    assert dialog._editors["artist"].text() == ""
    assert dialog._latitude.text() == ""


def test_invalid_dates_block_acceptance(qapp, monkeypatch) -> None:
    warnings: list[tuple] = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args, **kwargs: warnings.append(args))
    dialog = ExifDialog(_metadata())

    dialog._editors["date_original"].setText("2026-11-29")
    dialog._validate_and_accept()

    assert warnings
    assert dialog.result() != QDialog.DialogCode.Accepted


def test_out_of_range_gps_blocks_acceptance(qapp, monkeypatch) -> None:
    warnings: list[tuple] = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args, **kwargs: warnings.append(args))
    dialog = ExifDialog(_metadata())

    dialog._latitude.setText("120")
    dialog._validate_and_accept()

    assert warnings
    assert dialog.result() != QDialog.DialogCode.Accepted


def test_valid_values_are_accepted(qapp) -> None:
    dialog = ExifDialog(_metadata())

    dialog._validate_and_accept()

    assert dialog.result() == QDialog.DialogCode.Accepted


@pytest.mark.parametrize("text", ["nan", "NaN", "inf", "-inf", "1e400"])
def test_non_finite_gps_is_rejected(qapp, monkeypatch, text: str) -> None:
    """float() parses "nan"; every comparison with NaN is false, so the range
    check let it through and it was written into the file as a coordinate."""
    warnings: list[tuple] = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args, **kwargs: warnings.append(args))
    dialog = ExifDialog(_metadata())

    dialog._latitude.setText(text)
    dialog._validate_and_accept()

    assert warnings
    assert dialog.result() != QDialog.DialogCode.Accepted


@pytest.mark.parametrize("text", ["nan", "inf", "1e400", "abc"])
def test_optional_float_drops_non_finite_and_unparseable_input(text: str) -> None:
    from app.ui.exif_dialog import _optional_float

    assert _optional_float(text, -90.0, 90.0) is None


def test_optional_float_clamps_a_finite_value() -> None:
    from app.ui.exif_dialog import _optional_float

    assert _optional_float("120", -90.0, 90.0) == 90.0
    assert _optional_float("  -45.5 ", -90.0, 90.0) == -45.5


def test_dialog_without_metadata_starts_blank(qapp) -> None:
    dialog = ExifDialog(None)

    assert dialog.metadata.is_empty
    assert dialog._editors["artist"].text() == ""
