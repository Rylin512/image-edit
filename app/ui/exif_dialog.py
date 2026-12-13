"""EXIF dialog: read-only camera facts plus the fields worth editing.

Editing happens on a copy of the document's metadata. The window turns the
result into an undo command, and the document writes the block into the file
the next time it is saved.
"""

from __future__ import annotations

import math

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from app.core.exif import DATE_PATTERN, TEXT_FIELDS, ExifMetadata

DIALOG_WIDTH = 440
_HINT_STYLE = "color: #96a0b3; font-size: 11px;"


class ExifDialog(QDialog):
    """Show the camera facts and let the user edit the descriptive fields."""

    def __init__(self, metadata: ExifMetadata | None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._metadata = metadata.copy() if metadata is not None else ExifMetadata()
        self.setWindowTitle("EXIF 信息")
        self.setMinimumWidth(DIALOG_WIDTH)

        self._editors: dict[str, QLineEdit | QPlainTextEdit] = {}
        self._latitude = QLineEdit(self)
        self._longitude = QLineEdit(self)
        self._altitude = QLineEdit(self)

        tabs = QTabWidget(self)
        tabs.addTab(self._build_edit_tab(), "可编辑")
        info_page = QWidget(self)
        self._info_layout = QFormLayout(info_page)
        self._info_layout.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        tabs.addTab(info_page, "拍摄信息")

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            self,
        )
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("确定")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        buttons.accepted.connect(self._validate_and_accept)
        buttons.rejected.connect(self.reject)

        clear = QPushButton("清除全部 EXIF", self)
        clear.clicked.connect(self._clear_metadata)
        actions = QHBoxLayout()
        actions.addWidget(clear)
        actions.addStretch(1)
        actions.addWidget(buttons)

        layout = QVBoxLayout(self)
        layout.addWidget(tabs)
        layout.addLayout(actions)

        self._populate()
        self._refresh_info()

    # -- public API ------------------------------------------------------
    @property
    def metadata(self) -> ExifMetadata:
        """The edited block; only meaningful after the dialog is accepted."""
        result = self._metadata.copy()
        for field_ in TEXT_FIELDS:
            result.set_text(field_.key, self._editor_text(field_.key))
        result.set_latitude(_optional_float(self._latitude.text(), -90.0, 90.0))
        result.set_longitude(_optional_float(self._longitude.text(), -180.0, 180.0))
        result.set_altitude(_optional_float(self._altitude.text(), -10000.0, 10000.0))
        return result

    # -- construction ----------------------------------------------------
    def _build_edit_tab(self) -> QWidget:
        page = QWidget(self)
        form = QFormLayout(page)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)

        for field_ in TEXT_FIELDS:
            if field_.comment:
                editor: QLineEdit | QPlainTextEdit = QPlainTextEdit(page)
                editor.setFixedHeight(72)
            else:
                editor = QLineEdit(page)
                editor.setPlaceholderText(field_.placeholder)
            self._editors[field_.key] = editor
            form.addRow(field_.label, editor)

        self._latitude.setPlaceholderText("例如 31.230416，留空不写入")
        self._longitude.setPlaceholderText("例如 -121.473701，留空不写入")
        self._altitude.setPlaceholderText("单位：米，留空不写入")
        form.addRow("GPS 纬度", self._latitude)
        form.addRow("GPS 经度", self._longitude)
        form.addRow("GPS 海拔", self._altitude)

        hint = QLabel(
            "留空会删除对应字段。确定后需要保存图片，EXIF 才会写入文件"
            "（JPEG / PNG / WebP；TIFF 与 BMP 暂不支持写入）。",
            page,
        )
        hint.setWordWrap(True)
        hint.setStyleSheet(_HINT_STYLE)
        form.addRow("", hint)
        return page

    # -- state -----------------------------------------------------------
    def _populate(self) -> None:
        for field_ in TEXT_FIELDS:
            text = self._metadata.get_text(field_.key)
            editor = self._editors[field_.key]
            if isinstance(editor, QPlainTextEdit):
                editor.setPlainText(text)
            else:
                editor.setText(text)
        self._latitude.setText(_format_number(self._metadata.latitude, 6))
        self._longitude.setText(_format_number(self._metadata.longitude, 6))
        self._altitude.setText(_format_number(self._metadata.altitude, 2))

    def _refresh_info(self) -> None:
        while self._info_layout.count():
            item = self._info_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

        rows = self._metadata.technical_rows()
        if not rows:
            empty = QLabel("这张图片没有可读取的 EXIF 信息")
            empty.setWordWrap(True)
            self._info_layout.addRow(empty)
            return
        for label, value in rows:
            view = QLabel(value)
            view.setWordWrap(True)
            view.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            self._info_layout.addRow(label, view)

    def _clear_metadata(self) -> None:
        self._metadata.clear()
        self._populate()
        self._refresh_info()

    def _editor_text(self, key: str) -> str:
        editor = self._editors[key]
        if isinstance(editor, QPlainTextEdit):
            return editor.toPlainText()
        return editor.text()

    # -- acceptance ------------------------------------------------------
    def _validate_and_accept(self) -> None:
        for key in ("date_time", "date_original"):
            text = self._editor_text(key).strip()
            if text and not DATE_PATTERN.match(text):
                QMessageBox.warning(
                    self,
                    "日期格式",
                    "日期请写成 YYYY:MM:DD HH:MM:SS，例如 2026:11:29 18:40:00。",
                )
                return

        for label, editor, limit in (
            ("纬度", self._latitude, 90.0),
            ("经度", self._longitude, 180.0),
        ):
            text = editor.text().strip()
            if not text:
                continue
            try:
                value = float(text)
            except ValueError:
                QMessageBox.warning(self, "GPS 数值", f"{label}需要是数字，留空则不写入。")
                return
            # float() happily parses "nan" and "inf"; NaN also slips past the
            # range check below because every comparison with it is false, so
            # it would be written into the file as a coordinate.
            if not math.isfinite(value):
                QMessageBox.warning(self, "GPS 数值", f"{label}需要是有限数字，留空则不写入。")
                return
            if abs(value) > limit:
                QMessageBox.warning(self, "GPS 数值", f"{label}必须在 ±{limit:g} 以内。")
                return

        altitude = self._altitude.text().strip()
        if altitude:
            try:
                height = float(altitude)
            except ValueError:
                QMessageBox.warning(self, "GPS 数值", "海拔需要是数字，留空则不写入。")
                return
            if not math.isfinite(height):
                QMessageBox.warning(self, "GPS 数值", "海拔需要是有限数字，留空则不写入。")
                return
        self.accept()


def _format_number(value: float | None, decimals: int) -> str:
    if value is None:
        return ""
    text = f"{value:.{decimals}f}".rstrip("0").rstrip(".")
    return text or "0"


def _optional_float(text: str, minimum: float, maximum: float) -> float | None:
    text = text.strip()
    if not text:
        return None
    try:
        value = float(text)
    except ValueError:
        return None
    # A non-finite value would otherwise survive the clamp and reach the file.
    if not math.isfinite(value):
        return None
    return max(minimum, min(maximum, value))
