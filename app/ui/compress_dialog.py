"""Compression export dialog driven by the encoder registry.

The format list, lossy/lossless modes and parameter widgets all come from
:mod:`app.core.codecs`, so adding an encoder automatically grows this dialog.
The estimated size is a real in-memory encode, debounced while sliders move.
"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QImage
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from app.core.codecs import EncoderSpec, ParamSpec, available_encoders, encode_image
from app.core.exif import supports_exif_write
from app.utils.files import format_size

DIALOG_WIDTH = 460
_HINT_STYLE = "color: #96a0b3; font-size: 11px;"


class CompressDialog(QDialog):
    """Pick a format, mode and parameters, with a live size estimate."""

    def __init__(
        self,
        image: QImage,
        original_size: int = 0,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._image = image
        self._original_size = original_size
        self._encoders: list[EncoderSpec] = available_encoders()
        self._editors: dict[str, QWidget] = {}
        self._updating = True
        self.setWindowTitle("压缩导出")
        self.setMinimumWidth(DIALOG_WIDTH)

        self._format = QComboBox(self)
        for encoder in self._encoders:
            self._format.addItem(f"{encoder.label}（{encoder.suffix}）", encoder.key)

        self._mode = QComboBox(self)
        self._mode.setMinimumWidth(150)

        self._params_host = QWidget(self)
        self._params_form = QFormLayout(self._params_host)
        self._params_form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)

        self._estimate = QLabel("计算中…", self)
        self._estimate.setWordWrap(True)
        self._keep_exif = QCheckBox("保留 EXIF 元数据", self)
        self._keep_exif.setChecked(True)

        hint = QLabel(
            "这里导出的是当前画布的一份副本，不会改变原文件或撤销记录。"
            "格式参数由已安装的编码器提供，安装 Pillow 可获得更多选项。",
            self,
        )
        hint.setWordWrap(True)
        hint.setStyleSheet(_HINT_STYLE)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            self,
        )
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("导出…")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        self._ok = buttons.button(QDialogButtonBox.StandardButton.Ok)

        layout = QVBoxLayout(self)
        format_row = QFormLayout()
        format_row.addRow("格式", self._format)
        format_row.addRow("压缩方式", self._mode)
        layout.addLayout(format_row)
        layout.addWidget(self._params_host)
        layout.addWidget(self._estimate)
        layout.addWidget(self._keep_exif)
        layout.addWidget(hint)
        layout.addWidget(buttons)

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(180)
        self._timer.timeout.connect(self._update_estimate)

        self._format.currentIndexChanged.connect(self._on_format_changed)
        self._mode.currentIndexChanged.connect(self._on_mode_changed)
        self._keep_exif.toggled.connect(lambda _checked: self._schedule_estimate())

        self._updating = False
        if self._encoders:
            self._on_format_changed()
        else:
            self._estimate.setText("没有可用的压缩编码器")
            self._ok.setEnabled(False)

    # -- public API ------------------------------------------------------
    def current_encoder(self) -> EncoderSpec | None:
        index = self._format.currentIndex()
        return self._encoders[index] if 0 <= index < len(self._encoders) else None

    def current_mode(self) -> str:
        data = self._mode.currentData()
        return str(data) if data else ""

    def current_params(self) -> dict[str, Any]:
        encoder = self.current_encoder()
        if encoder is None:
            return {}
        mode_spec = encoder.mode(self.current_mode())
        if mode_spec is None:
            return {}
        values: dict[str, Any] = {}
        for param in mode_spec.params:
            editor = self._editors.get(param.key)
            if param.kind == "bool" and isinstance(editor, QCheckBox):
                values[param.key] = editor.isChecked()
            elif param.kind == "int" and isinstance(editor, QSlider):
                values[param.key] = editor.value()
            elif param.kind == "choice" and isinstance(editor, QComboBox):
                values[param.key] = editor.currentData()
        return values

    def keep_exif(self) -> bool:
        return self._keep_exif.isChecked()

    # -- construction ----------------------------------------------------
    def _on_format_changed(self) -> None:
        if self._updating:
            return
        encoder = self.current_encoder()
        self._updating = True
        self._mode.clear()
        if encoder is not None:
            for mode_spec in encoder.modes:
                self._mode.addItem(mode_spec.label, mode_spec.key)
            self._mode.setEnabled(len(encoder.modes) > 1)
            exif_ok = supports_exif_write(f"image{encoder.suffix}")
            self._keep_exif.setEnabled(exif_ok)
            if not exif_ok:
                self._keep_exif.setChecked(False)
        self._updating = False
        self._rebuild_params()
        self._schedule_estimate()

    def _on_mode_changed(self) -> None:
        if not self._updating:
            self._rebuild_params()
            self._schedule_estimate()

    def _rebuild_params(self) -> None:
        self._updating = True
        while self._params_form.rowCount():
            self._params_form.removeRow(0)
        self._editors.clear()

        encoder = self.current_encoder()
        mode_spec = encoder.mode(self.current_mode()) if encoder is not None else None
        if mode_spec is not None:
            for param in mode_spec.params:
                self._add_param(param)
        self._updating = False

    def _add_param(self, param: ParamSpec) -> None:
        if param.kind == "bool":
            editor = QCheckBox(self._params_host)
            editor.setChecked(bool(param.default))
            editor.toggled.connect(lambda _checked: self._schedule_estimate())
            self._editors[param.key] = editor
            self._params_form.addRow(param.label, editor)
            return

        if param.kind == "choice":
            editor = QComboBox(self._params_host)
            for value, label in param.choices:
                editor.addItem(label, value)
            index = editor.findData(param.default)
            editor.setCurrentIndex(index if index >= 0 else 0)
            editor.currentIndexChanged.connect(lambda _index: self._schedule_estimate())
            self._editors[param.key] = editor
            self._params_form.addRow(param.label, editor)
            return

        slider = QSlider(Qt.Orientation.Horizontal, self._params_host)
        slider.setRange(param.minimum, param.maximum)
        slider.setValue(int(param.default))
        value_label = QLabel(f"{int(param.default)}{param.suffix}", self._params_host)
        value_label.setMinimumWidth(48)
        value_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        slider.valueChanged.connect(
            lambda value, spec=param, label=value_label: self._on_int_changed(spec, value, label)
        )
        row = QHBoxLayout()
        row.addWidget(slider, 1)
        row.addWidget(value_label)
        self._editors[param.key] = slider
        self._params_form.addRow(param.label, row)

    def _on_int_changed(self, param: ParamSpec, value: int, label: QLabel) -> None:
        label.setText(f"{value}{param.suffix}")
        self._schedule_estimate()

    # -- estimate --------------------------------------------------------
    def _schedule_estimate(self) -> None:
        if self._updating:
            return
        self._timer.start()

    def _update_estimate(self) -> None:
        encoder = self.current_encoder()
        mode = self.current_mode()
        if encoder is None or not mode:
            self._estimate.setText("没有可用的压缩编码器")
            return
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            data = encode_image(self._image, encoder, mode, self.current_params())
        except Exception as exc:  # a backend may reject an option
            self._estimate.setText(f"无法估算：{exc}")
            return
        finally:
            QApplication.restoreOverrideCursor()

        text = f"预计大小：{format_size(len(data))}"
        if self._original_size > 0:
            difference = self._original_size - len(data)
            if difference >= 0:
                percent = round(difference * 100 / self._original_size)
                text += f" · 原文件 {format_size(self._original_size)}（节省 {percent}%）"
            else:
                text += f" · 比原文件大 {format_size(-difference)}"
        self._estimate.setText(text)

    def accept(self) -> None:
        if self.current_encoder() is None or not self.current_mode():
            return
        super().accept()
