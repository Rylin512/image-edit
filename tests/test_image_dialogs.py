from __future__ import annotations

from PySide6.QtCore import QSize

from app.ui.image_dialogs import (
    AdjustDialog,
    CaptionDialog,
    ExportDialog,
    ResizeDialog,
)


def test_resize_dialog_links_both_spin_boxes(qapp) -> None:
    dialog = ResizeDialog(QSize(400, 200))

    dialog._width.setValue(200)

    assert dialog.target_size == QSize(200, 100)


def test_resize_dialog_can_unlock_the_ratio(qapp) -> None:
    dialog = ResizeDialog(QSize(400, 200))
    dialog._lock.setChecked(False)

    dialog._width.setValue(300)

    assert dialog.target_size == QSize(300, 200)


def test_adjust_dialog_resets_to_neutral(qapp) -> None:
    dialog = AdjustDialog()
    dialog._brightness.setValue(40)
    dialog._contrast.setValue(-30)

    dialog._reset()

    assert (dialog.brightness, dialog.contrast) == (0, 0)


def test_adjust_dialog_exposes_four_sliders(qapp) -> None:
    dialog = AdjustDialog()
    seen: list[tuple[int, int, int, int]] = []
    dialog.valuesChanged.connect(lambda *values: seen.append(values))

    dialog._saturation.setValue(30)
    dialog._vibrance.setValue(-20)

    assert dialog.values == (0, 0, 30, -20)
    assert seen[-1] == (0, 0, 30, -20)

    dialog._reset()

    assert dialog.values == (0, 0, 0, 0)


def test_caption_dialog_defaults_to_an_automatic_size(qapp) -> None:
    dialog = CaptionDialog()

    assert dialog.font_size is None
    assert dialog.position == "bottom"


def test_caption_dialog_trims_the_typed_text(qapp) -> None:
    dialog = CaptionDialog()
    dialog._text.setText("  秋天  ")

    assert dialog.caption == "秋天"


def test_caption_dialog_can_choose_the_top(qapp) -> None:
    dialog = CaptionDialog()
    dialog._position.setCurrentIndex(2)

    assert dialog.position == "top"


def test_export_dialog_converts_the_unit_to_bytes(qapp) -> None:
    dialog = ExportDialog()

    assert dialog.target_bytes == 2 * 1024 * 1024

    dialog._unit.setCurrentIndex(0)
    assert dialog.target_bytes == 2 * 1024
