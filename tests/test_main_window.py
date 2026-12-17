from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtCore import QMimeData, QPoint, QPointF, QRect, Qt, QUrl
from PySide6.QtGui import QColor, QDragEnterEvent, QDropEvent, QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QDialog, QFileDialog, QMessageBox, QPushButton, QToolButton

from app.core.exif import ExifMetadata
from app.ui.crop import CropOverlay
from app.ui.main_window import PREVIEW_COARSE, MainWindow


def invert(image: QImage) -> QImage:
    image.invertPixels()
    return image


def test_window_starts_empty(window: MainWindow) -> None:
    assert window.document.is_empty
    assert window.windowTitle() == "Image Edit"
    assert not window.actions.action("file.save").isEnabled()
    assert not window.actions.action("view.zoom_in").isEnabled()
    assert not window.actions.action("image.rotate_right").isEnabled()
    assert not window.actions.action("image.crop.free").isEnabled()
    assert not window.actions.action("image.crop.16_9").isEnabled()
    crop_menu_button = window.findChild(QToolButton, "crop_menu_button")
    assert crop_menu_button is not None
    assert not crop_menu_button.isEnabled()


def test_load_path_updates_window(window: MainWindow, sample_image_path: Path) -> None:
    assert window.load_path(sample_image_path)

    assert not window.document.is_empty
    assert window.document.path == sample_image_path
    assert window.windowTitle().startswith("sample.png")
    assert window.canvas.has_image
    assert window.actions.action("file.save").isEnabled()
    assert window.actions.action("view.fit").isEnabled()
    assert window.actions.action("image.rotate_right").isEnabled()
    assert window.actions.action("image.crop.free").isEnabled()
    assert window.actions.action("image.crop.16_9").isEnabled()
    crop_menu_button = window.findChild(QToolButton, "crop_menu_button")
    assert crop_menu_button is not None
    assert crop_menu_button.isEnabled()


def test_free_and_ratio_crops_share_one_submenu(window: MainWindow) -> None:
    crop_menu = window.actions.menu("image.crop")

    labels = [action.text() for action in crop_menu.actions() if not action.isSeparator()]
    assert labels[0] == "自由裁剪(&F)"
    assert labels[1:] == [
        "1:1 方形",
        "4:3 横向",
        "3:4 竖向",
        "3:2 横向",
        "2:3 竖向",
        "16:9 宽屏",
        "9:16 竖屏",
    ]
    button = window.findChild(QToolButton, "crop_menu_button")
    assert button is not None
    toolbar_menu = button.menu()
    assert toolbar_menu is not None
    assert [
        action.text() for action in toolbar_menu.actions() if not action.isSeparator()
    ] == labels


def test_rotate_action_is_undoable(window: MainWindow, sample_image_path: Path) -> None:
    assert window.load_path(sample_image_path)

    window.actions.action("image.rotate_right").trigger()

    assert (window.document.image.width(), window.document.image.height()) == (32, 48)
    assert window.document.is_modified
    window.undo_stack.undo()
    assert (window.document.image.width(), window.document.image.height()) == (48, 32)


def test_square_crop_action_locks_the_ratio_and_applies(
    window: MainWindow, sample_image_path: Path, qapp
) -> None:
    assert window.load_path(sample_image_path)
    window.show()
    qapp.processEvents()

    window.actions.action("image.crop.1_1").trigger()
    qapp.processEvents()

    assert window.canvas.is_cropping
    assert window.canvas.crop_rect() == QRect(8, 0, 32, 32)

    overlay = window.canvas.findChild(CropOverlay)
    assert overlay is not None
    handle = window.canvas.image_to_view(QPointF(40.0, 32.0)).toPoint()
    target = handle - QPoint(8, 4)
    QTest.mousePress(overlay, Qt.MouseButton.LeftButton, pos=handle)
    QTest.mouseMove(overlay, target, delay=10)
    QTest.mouseRelease(overlay, Qt.MouseButton.LeftButton, pos=target)

    rect = window.canvas.crop_rect()
    assert rect.width() == rect.height()
    assert 0 < rect.width() < 32

    window.canvas.accept_crop()
    assert (window.document.image.width(), window.document.image.height()) == (
        rect.width(),
        rect.height(),
    )
    assert window.document.is_modified
    window.undo_stack.undo()
    assert (window.document.image.width(), window.document.image.height()) == (48, 32)


def test_crop_signal_applies_an_undoable_crop(window: MainWindow, sample_image_path: Path) -> None:
    assert window.load_path(sample_image_path)

    window.canvas.cropAccepted.emit(QRect(10, 5, 20, 15))

    assert (window.document.image.width(), window.document.image.height()) == (20, 15)
    assert window.document.is_modified
    window.undo_stack.undo()
    assert (window.document.image.width(), window.document.image.height()) == (48, 32)


def test_crop_that_covers_the_whole_image_is_a_no_op(
    window: MainWindow, sample_image_path: Path
) -> None:
    assert window.load_path(sample_image_path)

    window.canvas.cropAccepted.emit(QRect(0, 0, 48, 32))

    assert not window.document.is_modified
    assert window.undo_stack.count() == 0


def test_operation_marks_modified_and_undo_cleans_it(
    window: MainWindow, sample_image_path: Path
) -> None:
    assert window.load_path(sample_image_path)

    assert window.apply_operation("反色", invert) is not None
    assert window.document.is_modified
    assert window.windowTitle().startswith("sample.png *")

    window.undo_stack.undo()
    assert not window.document.is_modified
    assert "*" not in window.windowTitle()


def test_save_to_writes_file(window: MainWindow, sample_image_path: Path, tmp_path: Path) -> None:
    assert window.load_path(sample_image_path)
    target = tmp_path / "output.png"

    assert window.save_to(target)
    assert target.is_file()
    assert window.document.path == target
    assert not window.document.is_modified
    assert window.windowTitle().startswith("output.png")


def test_save_to_rejects_unsupported_format(
    window: MainWindow, sample_image_path: Path, tmp_path: Path, monkeypatch
) -> None:
    assert window.load_path(sample_image_path)
    target = tmp_path / "output.txt"
    warnings: list[tuple] = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: warnings.append(args))

    assert not window.save_to(target)
    assert warnings
    assert not target.exists()


def test_undo_history_is_bounded(window: MainWindow) -> None:
    assert window.undo_stack.undoLimit() == MainWindow.UNDO_LIMIT


def test_load_path_asks_before_discarding_changes(
    window: MainWindow, sample_image_path: Path, tmp_path: Path, monkeypatch
) -> None:
    assert window.load_path(sample_image_path)
    assert window.apply_operation("反色", invert) is not None
    assert window.document.is_modified
    other = tmp_path / "other.png"
    assert window.document.image.save(str(other))

    monkeypatch.setattr(window, "_confirm_discard", lambda: False)
    assert not window.load_path(other)
    assert window.document.path == sample_image_path


def test_load_path_remembers_last_directory(
    window: MainWindow, sample_image_path: Path, settings
) -> None:
    assert window.load_path(sample_image_path)
    assert settings.value("files/last_directory", type=str) == str(sample_image_path.parent)


def test_dropped_path_finds_a_supported_local_file(
    window: MainWindow, sample_image_path: Path
) -> None:
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(sample_image_path))])
    event = QDragEnterEvent(
        QPoint(10, 10),
        Qt.DropAction.CopyAction,
        mime,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )

    assert window._dropped_path(event) == sample_image_path


def test_drop_loads_a_supported_image(window: MainWindow, sample_image_path: Path) -> None:
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(sample_image_path))])
    event = QDropEvent(
        QPointF(10, 10),
        Qt.DropAction.CopyAction,
        mime,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )

    window.dropEvent(event)
    assert event.isAccepted()
    assert window.document.path == sample_image_path


def test_close_with_unsaved_changes_can_be_cancelled(
    window: MainWindow, sample_image_path: Path, monkeypatch, qapp
) -> None:
    assert window.load_path(sample_image_path)
    assert window.apply_operation("反色", invert) is not None
    window.show()
    qapp.processEvents()
    monkeypatch.setattr(
        QMessageBox,
        "question",
        lambda *args, **kwargs: QMessageBox.StandardButton.Cancel,
    )

    assert not window.close()
    assert window.document.is_modified


def test_save_as_warns_before_dropping_alpha(
    window: MainWindow, tmp_path: Path, monkeypatch
) -> None:
    image = QImage(16, 16, QImage.Format.Format_ARGB32)
    image.fill(QColor(255, 0, 0, 128))
    source = tmp_path / "alpha.png"
    assert image.save(str(source))
    assert window.load_path(source)
    target = tmp_path / "alpha.jpg"
    monkeypatch.setattr(
        QFileDialog,
        "getSaveFileName",
        lambda *args, **kwargs: (str(target), "JPEG 图片 (*.jpg *.jpeg)"),
    )
    questions: list[tuple] = []

    def ask(*args, **kwargs):
        questions.append(args)
        return QMessageBox.StandardButton.Cancel

    monkeypatch.setattr(QMessageBox, "question", ask)

    assert not window.save_as()
    assert questions
    assert not target.exists()
    assert window.document.path == source


NEW_ACTIONS = (
    "image.resize",
    "image.adjust",
    "image.grayscale",
    "image.invert",
    "image.denoise.mean",
    "image.denoise.gaussian",
    "image.denoise.median",
    "image.equalize",
    "image.auto",
    "image.mosaic",
    "image.text",
    "image.exif",
    "file.export_size",
    "file.compress",
    "view.histogram",
)


def test_new_actions_follow_the_image_state(window: MainWindow, sample_image_path: Path) -> None:
    for key in NEW_ACTIONS:
        assert not window.actions.action(key).isEnabled()

    assert window.load_path(sample_image_path)

    for key in NEW_ACTIONS:
        assert window.actions.action(key).isEnabled()


def test_grayscale_and_invert_are_undoable(window: MainWindow, sample_image_path: Path) -> None:
    assert window.load_path(sample_image_path)
    before = window.document.image.pixelColor(0, 0)

    window.actions.action("image.grayscale").trigger()

    gray = window.document.image.pixelColor(0, 0)
    assert gray.red() == gray.green() == gray.blue()
    assert window.document.is_modified

    window.undo_stack.undo()
    assert window.document.image.pixelColor(0, 0).getRgb() == before.getRgb()

    window.actions.action("image.invert").trigger()
    inverted = window.document.image.pixelColor(0, 0)
    assert (inverted.red(), inverted.green(), inverted.blue()) == (31, 206, 206)


def test_denoise_submenu_holds_the_three_modes(window: MainWindow) -> None:
    labels = [
        action.text()
        for action in window.actions.menu("image.denoise").actions()
        if not action.isSeparator()
    ]

    assert labels == ["均值降噪", "高斯降噪", "中值降噪"]


def test_median_denoise_removes_a_speck_and_is_undoable(window: MainWindow, tmp_path: Path) -> None:
    image = QImage(9, 9, QImage.Format.Format_RGB32)
    image.fill(QColor(80, 80, 80))
    image.setPixelColor(4, 4, QColor(255, 255, 255))
    source = tmp_path / "speck.png"
    assert image.save(str(source))
    assert window.load_path(source)

    window.actions.action("image.denoise.median").trigger()

    assert window.document.image.pixelColor(4, 4).getRgb()[:3] == (80, 80, 80)
    assert window.document.is_modified
    window.undo_stack.undo()
    assert window.document.image.pixelColor(4, 4).getRgb()[:3] == (255, 255, 255)


def test_equalize_action_brightens_a_flat_photo(window: MainWindow, tmp_path: Path) -> None:
    image = QImage(8, 8, QImage.Format.Format_RGB32)
    image.fill(QColor(30, 30, 30))
    image.setPixelColor(0, 0, QColor(200, 200, 200))
    source = tmp_path / "dark.png"
    assert image.save(str(source))
    assert window.load_path(source)

    window.actions.action("image.equalize").trigger()

    assert window.document.image.pixelColor(0, 0).red() == 255


def test_histogram_toggle_shows_the_overlay_in_the_top_right(
    window: MainWindow, sample_image_path: Path, qapp
) -> None:
    assert window.load_path(sample_image_path)
    window.resize(900, 700)
    window.show()
    qapp.processEvents()
    action = window.actions.action("view.histogram")

    action.trigger()

    overlay = window.canvas.histogram
    assert action.isChecked()
    assert overlay.isVisible()
    assert overlay.geometry().top() == 14
    assert overlay.geometry().right() < window.canvas.width()

    action.trigger()

    assert not action.isChecked()
    assert not overlay.isVisible()


def test_histogram_can_be_pre_enabled_from_settings(settings, qapp) -> None:
    settings.setValue("view/histogram", True)
    window = MainWindow(settings=settings)
    try:
        assert window.actions.action("view.histogram").isChecked()
    finally:
        window.document.set_modified(False)
        window.close()


def test_colour_values_apply_as_one_undo_step(window: MainWindow, sample_image_path: Path) -> None:
    assert window.load_path(sample_image_path)
    before = window.document.image.pixelColor(0, 0).getRgb()
    depth = window.undo_stack.count()

    window._apply_color_values((20, 0, 40, 30))

    assert window.undo_stack.count() == depth + 1
    assert window.document.image.pixelColor(0, 0).getRgb() != before
    assert window.document.is_modified

    window.undo_stack.undo()

    assert window.document.image.pixelColor(0, 0).getRgb() == before


def test_preview_source_scales_large_images(window: MainWindow) -> None:
    image = QImage(4000, 3000, QImage.Format.Format_RGB32)
    image.fill(QColor("#336699"))
    window.document.replace_image(image, modified=False)

    preview = window._preview_source("coarse")

    assert preview.width() == PREVIEW_COARSE
    assert preview.height() == round(3000 * PREVIEW_COARSE / 4000)


def test_preview_source_keeps_small_images_as_they_are(window: MainWindow) -> None:
    image = QImage(800, 600, QImage.Format.Format_RGB32)
    image.fill(QColor("#336699"))
    window.document.replace_image(image, modified=False)

    preview = window._preview_source("coarse")

    assert preview.size() == image.size()
    assert preview.pixelColor(0, 0).getRgb() == image.pixelColor(0, 0).getRgb()


def test_preview_keeps_16_bit_precision(window: MainWindow) -> None:
    from app.core import depth

    image = QImage(4000, 3000, QImage.Format.Format_RGB32)
    image.fill(QColor("#336699"))
    window.document.replace_image(image, modified=False)

    preview = window._preview_source("coarse")

    assert depth.is_deep(preview)
    assert preview.width() == PREVIEW_COARSE


def test_preview_keeps_the_zoom_level(window: MainWindow, sample_image_path: Path) -> None:
    assert window.load_path(sample_image_path)
    window.resize(900, 700)
    window.show()
    window.canvas.zoom_in()
    window.canvas.finish_animations()
    zoom = window.canvas.zoom_factor
    centre = window.canvas.center

    window._adjust_colors()
    window._adjust_dialog._saturation.setValue(60)
    window._render_preview("coarse")

    assert window.canvas.zoom_factor == pytest.approx(zoom)
    assert window.canvas.center == centre
    window._cancel_adjust_dialog()


def test_adjust_dialog_is_modeless(window: MainWindow, sample_image_path: Path) -> None:
    assert window.load_path(sample_image_path)

    window._adjust_colors()

    assert window._adjust_dialog is not None
    assert not window._adjust_dialog.isModal()
    window._cancel_adjust_dialog()


def test_preview_keeps_zoom_and_document_size_for_large_images(
    window: MainWindow,
) -> None:
    image = QImage(4000, 3000, QImage.Format.Format_RGB32)
    image.fill(QColor("#336699"))
    window.document.replace_image(image, modified=False)
    window.resize(900, 700)
    window.show()
    window.canvas.set_image(image, reset_view=True)
    window.canvas.zoom_in()
    window.canvas.finish_animations()
    zoom = window.canvas.zoom_factor

    window._adjust_colors()
    window._adjust_dialog._saturation.setValue(40)
    window._render_preview("coarse")

    # A downscaled preview must still occupy the document's logical size.
    assert window.canvas.display_size.toSize() == image.size()
    assert window.canvas.zoom_factor == pytest.approx(zoom)
    window._cancel_adjust_dialog()


def test_slider_changes_preview_the_canvas_only(
    window: MainWindow, sample_image_path: Path
) -> None:
    assert window.load_path(sample_image_path)
    original = window.document.image

    window._adjust_colors()
    window._adjust_dialog._brightness.setValue(30)
    window._render_preview("coarse")

    preview = window.canvas.current_image()
    assert preview.pixelColor(0, 0).getRgb() != original.pixelColor(0, 0).getRgb()
    assert not window.document.is_modified

    window._cancel_adjust_dialog()

    assert (
        window.canvas.current_image().pixelColor(0, 0).getRgb()
        == original.pixelColor(0, 0).getRgb()
    )


def test_accepting_the_dialog_commits_one_step(window: MainWindow, sample_image_path: Path) -> None:
    assert window.load_path(sample_image_path)
    before = window.document.image.pixelColor(0, 0).getRgb()
    depth = window.undo_stack.count()

    window._adjust_colors()
    window._adjust_dialog._saturation.setValue(50)
    window._adjust_dialog.accept()

    assert window.undo_stack.count() == depth + 1
    assert window.document.image.pixelColor(0, 0).getRgb() != before

    window.undo_stack.undo()

    assert window.document.image.pixelColor(0, 0).getRgb() == before


def test_previews_never_change_zoom_or_picture_size_at_any_zoom(window: MainWindow) -> None:
    """Regression guard: previews must be invisible to the camera at every zoom."""
    image = QImage(4000, 3000, QImage.Format.Format_RGB32)
    image.fill(QColor("#336699"))
    window.document.replace_image(image, modified=False)
    window.resize(900, 700)
    window.show()
    window.canvas.set_image(image, reset_view=True)
    window.canvas.finish_animations()

    window._adjust_colors()
    dialog = window._adjust_dialog
    try:
        for zoom_step in range(4):
            zoom = window.canvas.zoom_factor
            centre = window.canvas.center
            for values in ((20, 0, 0, 0), (0, 0, 60, 0), (10, 15, 40, 40)):
                dialog._brightness.setValue(values[0])
                dialog._contrast.setValue(values[1])
                dialog._saturation.setValue(values[2])
                dialog._vibrance.setValue(values[3])
                window._render_preview("coarse")
                window._render_preview("fine")

                assert window.canvas.display_size.toSize() == image.size()
                assert window.canvas.zoom_factor == pytest.approx(zoom)
                assert window.canvas.center == centre

            window.canvas.zoom_in()
            window.canvas.finish_animations()
    finally:
        window._cancel_adjust_dialog()


def test_opengl_toggle_falls_back_to_software(window: MainWindow, sample_image_path: Path) -> None:
    assert window.load_path(sample_image_path)
    action = window.actions.action("view.opengl")
    assert not action.isChecked()

    action.trigger()

    # Headless test platform: the request is refused and the canvas stays usable.
    assert not action.isChecked()
    assert window.canvas.has_image
    assert window.canvas.current_image().size() == window.document.image.size()


def test_gpu_viewport_is_rejected_when_unsupported(window: MainWindow) -> None:
    assert not window.canvas.set_gpu_viewport(True)
    assert window.canvas.set_gpu_viewport(False) is True


def test_overlays_can_be_rebuilt(window: MainWindow, sample_image_path: Path) -> None:
    assert window.load_path(sample_image_path)

    window.canvas._create_overlays()

    assert window.canvas.findChild(QPushButton, "empty_open_button") is not None


def test_opengl_setting_falls_back_to_software(settings, qapp) -> None:
    settings.setValue("view/opengl", True)
    window = MainWindow(settings=settings)
    try:
        assert not window.actions.action("view.opengl").isChecked()
    finally:
        window.document.set_modified(False)
        window.close()


def test_mosaic_selection_pixelates_instead_of_cropping(
    window: MainWindow, sample_image_path: Path
) -> None:
    assert window.load_path(sample_image_path)

    window._start_selection("mosaic", None, "选择区域")
    window.canvas.cropAccepted.emit(QRect(4, 4, 20, 16))

    assert window.undo_stack.count() == 1
    assert window.undo_stack.undoText() == "打码"
    assert (window.document.image.width(), window.document.image.height()) == (48, 32)


def test_the_selection_goes_back_to_cropping_after_a_mosaic(
    window: MainWindow, sample_image_path: Path
) -> None:
    assert window.load_path(sample_image_path)
    window._start_selection("mosaic", None, "选择区域")
    window.canvas.cropAccepted.emit(QRect(4, 4, 20, 16))

    window.canvas.cropAccepted.emit(QRect(0, 0, 10, 10))

    assert (window.document.image.width(), window.document.image.height()) == (10, 10)
    assert window.undo_stack.undoText() == "裁剪"


def test_exif_dialog_result_becomes_an_undo_step(
    window: MainWindow, sample_image_path: Path, monkeypatch
) -> None:
    assert window.load_path(sample_image_path)
    metadata = ExifMetadata()
    metadata.set_text("artist", "张三")

    class FakeDialog:
        def __init__(self, current, parent=None) -> None:
            pass

        def exec(self):
            return QDialog.DialogCode.Accepted

        @property
        def metadata(self):
            return metadata

    monkeypatch.setattr("app.ui.main_window.ExifDialog", FakeDialog)

    window._edit_exif()

    assert window.undo_stack.count() == 1
    assert window.undo_stack.undoText() == "编辑 EXIF"
    assert window.document.exif is not None
    assert window.document.exif.get_text("artist") == "张三"
    assert window.document.is_modified

    window.undo_stack.undo()
    assert window.document.exif is None


def test_compress_export_writes_a_copy(
    window: MainWindow, sample_image_path: Path, tmp_path: Path, monkeypatch
) -> None:
    from app.core.codecs import default_params, encoder_for

    assert window.load_path(sample_image_path)
    encoder = encoder_for("jpeg")
    assert encoder is not None
    target = tmp_path / "compressed"

    class FakeCompressDialog:
        def __init__(self, image, original_size=0, parent=None) -> None:
            pass

        def exec(self):
            return QDialog.DialogCode.Accepted

        def current_encoder(self):
            return encoder

        def current_mode(self):
            return "lossy"

        def current_params(self):
            return default_params(encoder, "lossy")

        def keep_exif(self):
            return False

    monkeypatch.setattr("app.ui.main_window.CompressDialog", FakeCompressDialog)
    monkeypatch.setattr(
        QFileDialog,
        "getSaveFileName",
        lambda *args, **kwargs: (str(target), ""),
    )
    warnings: list[tuple] = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: warnings.append(args))

    window._compress_export()

    assert not warnings, warnings

    written = target.with_suffix(".jpg")
    assert written.is_file()
    saved = QImage()
    assert saved.load(str(written))
    assert saved.size() == window.document.image.size()
    assert window.undo_stack.count() == 0
    assert "已导出" in window.statusBar().currentMessage()


def test_save_on_a_read_only_source_falls_back_to_save_as(
    window: MainWindow, tmp_path: Path, monkeypatch
) -> None:
    from app.core.formats import Decoder, DecodeResult, register_decoder, unregister_decoder

    def decode(target):
        return DecodeResult(
            QImage(4, 3, QImage.Format.Format_RGB32),
            decoder="fake-raw",
        )

    # A real rawpy install opens the modal RAW-options dialog here; stub it so
    # the test exercises the fake decoder without blocking on user input.
    monkeypatch.setattr(window, "_choose_raw_options", lambda target: (None, True))

    register_decoder(Decoder("fake-raw", "假 RAW", frozenset({".cr2"}), decode, priority=100))
    try:
        source = tmp_path / "photo.cr2"
        source.write_bytes(b"fake raw payload")
        assert window.load_path(source)
    finally:
        unregister_decoder("fake-raw")

    called: list[bool] = []
    monkeypatch.setattr(window, "save_as", lambda: called.append(True) or True)

    assert window.save()
    assert called == [True]


def test_add_text_opens_a_live_canvas_session(window: MainWindow, sample_image_path: Path) -> None:
    assert window.load_path(sample_image_path)

    window._add_text()

    assert window._text_dialog is not None
    assert window._canvas.is_editing_text
    box = window._canvas.text_box()
    assert box is not None
    assert box.text.strip()

    window._text_dialog.reject()

    assert window._text_dialog is None
    assert not window._canvas.is_editing_text
    assert window.undo_stack.count() == 0


def test_accepting_the_text_dialog_bakes_one_undoable_step(
    window: MainWindow, sample_image_path: Path
) -> None:
    assert window.load_path(sample_image_path)
    window._add_text()
    dialog = window._text_dialog
    assert dialog is not None

    dialog._text.setPlainText("HELLO")
    dialog.accept()

    assert window._text_dialog is None
    assert not window._canvas.is_editing_text
    assert window.undo_stack.count() == 1
    assert window.undo_stack.undoText() == "添加文字"
    assert window.document.is_modified

    window.undo_stack.undo()
    assert not window.undo_stack.canUndo()


def test_open_text_session_is_cancelled_by_an_image_change(
    window: MainWindow, sample_image_path: Path
) -> None:
    assert window.load_path(sample_image_path)
    window._add_text()

    window.actions.action("image.rotate_right").trigger()

    assert window._text_dialog is None
    assert not window._canvas.is_editing_text
    assert window.undo_stack.undoText() == "向右旋转 90°"


def test_one_click_enhance_is_a_single_undoable_step(
    window: MainWindow, sample_image_path: Path
) -> None:
    assert window.load_path(sample_image_path)
    before = window.document.image.pixelColor(0, 0)

    window.actions.action("image.auto").trigger()

    assert window.undo_stack.count() == 1
    assert window.undo_stack.undoText() == "一键美化"
    assert window.document.image.pixelColor(0, 0) != before

    window.undo_stack.undo()
    assert window.document.image.pixelColor(0, 0) == before


def test_mosaic_opens_without_a_selection(
    window: MainWindow, sample_image_path: Path, qapp
) -> None:
    assert window.load_path(sample_image_path)
    window.resize(900, 700)
    window.show()
    qapp.processEvents()

    window._begin_mosaic()

    overlay = window.canvas._crop_overlay
    assert overlay.is_active
    assert overlay.crop_rect().isEmpty()
    assert not overlay._apply_button.isEnabled()
    assert overlay._apply_button.text() == "应用打码"


def test_mosaic_selection_appears_after_dragging(
    window: MainWindow, sample_image_path: Path, qapp
) -> None:
    assert window.load_path(sample_image_path)
    window.resize(900, 700)
    window.show()
    qapp.processEvents()
    window._begin_mosaic()
    overlay = window.canvas._crop_overlay

    # Drag inside the displayed picture (small images are shown at 1:1).
    view = overlay._image_view()
    start = QPoint(int(view.left()) + 3, int(view.top()) + 3)
    end = QPoint(int(view.right()) - 3, int(view.bottom()) - 3)
    QTest.mousePress(overlay, Qt.MouseButton.LeftButton, pos=start)
    QTest.mouseMove(overlay, end)
    QTest.mouseRelease(overlay, Qt.MouseButton.LeftButton, pos=end)

    assert not overlay.crop_rect().isEmpty()
    assert overlay._apply_button.isEnabled()


def test_confirming_an_empty_mosaic_selection_changes_nothing(
    window: MainWindow, sample_image_path: Path, qapp
) -> None:
    assert window.load_path(sample_image_path)
    window.resize(900, 700)
    window.show()
    qapp.processEvents()
    window._begin_mosaic()
    depth = window.undo_stack.count()

    window.canvas._crop_overlay.accept_crop()

    assert window.undo_stack.count() == depth
    assert window.canvas._crop_overlay.is_active
