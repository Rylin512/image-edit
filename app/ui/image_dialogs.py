"""Small modal dialogs for resizing and the colour adjustments.

Both dialogs only collect parameters. The image work stays in
:mod:`app.core.image_ops` so it remains testable without a widget.
"""

from __future__ import annotations

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSlider,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from app.core.image_ops import CAPTION_POSITIONS

# Keeps a typo from asking Qt to allocate a multi-gigabyte image buffer.
MAX_DIMENSION = 20000
DIALOG_WIDTH = 340


def _buttons(dialog: QDialog) -> QDialogButtonBox:
    box = QDialogButtonBox(
        QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
        dialog,
    )
    box.button(QDialogButtonBox.StandardButton.Ok).setText("确定")
    box.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
    box.accepted.connect(dialog.accept)
    box.rejected.connect(dialog.reject)
    return box


class ResizeDialog(QDialog):
    """Ask for a target pixel size, optionally locked to the current ratio."""

    def __init__(self, size: QSize, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("调整尺寸")
        self.setMinimumWidth(DIALOG_WIDTH)
        self._source = QSize(size)
        self._syncing = False

        hint = QLabel(f"当前尺寸 {size.width()} × {size.height()} 像素", self)

        self._width = self._spin_box(size.width())
        self._height = self._spin_box(size.height())
        self._lock = QCheckBox("保持宽高比", self)
        self._lock.setChecked(True)

        form = QFormLayout()
        form.addRow("宽度", self._width)
        form.addRow("高度", self._height)
        form.addRow("", self._lock)

        layout = QVBoxLayout(self)
        layout.addWidget(hint)
        layout.addLayout(form)
        layout.addWidget(_buttons(self))

        self._width.valueChanged.connect(self._on_width_changed)
        self._height.valueChanged.connect(self._on_height_changed)

    @property
    def target_size(self) -> QSize:
        return QSize(self._width.value(), self._height.value())

    def _spin_box(self, value: int) -> QSpinBox:
        box = QSpinBox(self)
        box.setRange(1, MAX_DIMENSION)
        box.setSuffix(" px")
        box.setValue(value)
        box.setAlignment(Qt.AlignmentFlag.AlignRight)
        return box

    def _on_width_changed(self, width: int) -> None:
        self._link(
            width,
            source=self._source.width(),
            other=self._source.height(),
            target=self._height,
        )

    def _on_height_changed(self, height: int) -> None:
        self._link(
            height,
            source=self._source.height(),
            other=self._source.width(),
            target=self._width,
        )

    def _link(self, value: int, *, source: int, other: int, target: QSpinBox) -> None:
        """Derive the other side from the source ratio while the lock is on."""
        if self._syncing or not self._lock.isChecked() or source <= 0:
            return
        self._syncing = True
        target.setValue(max(1, min(MAX_DIMENSION, round(value * other / source))))
        self._syncing = False


class AdjustDialog(QDialog):
    """Collect the four colour sliders in the -100..100 range."""

    valuesChanged = Signal(int, int, int, int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("亮度 / 对比度 / 饱和度")
        self.setMinimumWidth(DIALOG_WIDTH)

        form = QFormLayout()
        self._brightness = self._add_row(form, "亮度")
        self._contrast = self._add_row(form, "对比度")
        self._saturation = self._add_row(form, "饱和度")
        self._vibrance = self._add_row(form, "自然饱和度")

        for slider in (self._brightness, self._contrast, self._saturation, self._vibrance):
            slider.valueChanged.connect(self._emit_values)

        reset = QPushButton("重置", self)
        reset.clicked.connect(self._reset)
        actions = QHBoxLayout()
        actions.addWidget(reset)
        actions.addStretch(1)

        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addLayout(actions)
        layout.addWidget(_buttons(self))

    @property
    def brightness(self) -> int:
        return self._brightness.value()

    @property
    def contrast(self) -> int:
        return self._contrast.value()

    @property
    def saturation(self) -> int:
        return self._saturation.value()

    @property
    def vibrance(self) -> int:
        return self._vibrance.value()

    @property
    def values(self) -> tuple[int, int, int, int]:
        return (self.brightness, self.contrast, self.saturation, self.vibrance)

    def _emit_values(self) -> None:
        self.valuesChanged.emit(*self.values)

    def _add_row(self, form: QFormLayout, title: str) -> QSlider:
        slider = QSlider(Qt.Orientation.Horizontal, self)
        slider.setRange(-100, 100)
        slider.setValue(0)
        slider.setAccessibleName(title)

        value = QLabel("0", self)
        value.setMinimumWidth(34)
        value.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        slider.valueChanged.connect(lambda current, label=value: label.setText(str(current)))

        row = QHBoxLayout()
        row.addWidget(slider, 1)
        row.addWidget(value)
        form.addRow(title, row)
        return slider

    def _reset(self) -> None:
        for slider in (self._brightness, self._contrast, self._saturation, self._vibrance):
            slider.setValue(0)


_HINT_STYLE = "color: #96a0b3; font-size: 11px;"


def _hint(text: str, parent: QWidget) -> QLabel:
    label = QLabel(text, parent)
    label.setWordWrap(True)
    label.setStyleSheet(_HINT_STYLE)
    return label


class CaptionDialog(QDialog):
    """Ask for a caption, how big it should be and where it sits."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("加文字")
        self.setMinimumWidth(DIALOG_WIDTH)

        self._text = QLineEdit(self)
        self._text.setPlaceholderText("输入想写在图片上的文字")
        self._text.setMaxLength(120)

        self._size = QSpinBox(self)
        self._size.setRange(0, 400)
        self._size.setSpecialValueText("自动")
        self._size.setValue(0)
        self._size.setSuffix(" px")
        self._size.setAlignment(Qt.AlignmentFlag.AlignRight)

        self._position = QComboBox(self)
        for label, value in (("底部", "bottom"), ("居中", "center"), ("顶部", "top")):
            self._position.addItem(label, value)

        form = QFormLayout()
        form.addRow("文字", self._text)
        form.addRow("字号", self._size)
        form.addRow("位置", self._position)
        form.addRow("", _hint("会自动加一圈深色描边，白字压在亮背景上也看得清", self))

        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(_buttons(self))
        self._text.setFocus()

    @property
    def caption(self) -> str:
        return self._text.text().strip()

    @property
    def font_size(self) -> int | None:
        """``None`` lets :func:`add_caption` scale the text from the image height."""
        return self._size.value() or None

    @property
    def position(self) -> str:
        data = self._position.currentData()
        return data if isinstance(data, str) and data in CAPTION_POSITIONS else "bottom"


class ExportDialog(QDialog):
    """Ask for the file size the user actually needs to hit."""

    UNITS: tuple[tuple[str, int], ...] = (("KB", 1024), ("MB", 1024 * 1024))

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("导出为指定大小")
        self.setMinimumWidth(DIALOG_WIDTH)

        self._amount = QSpinBox(self)
        self._amount.setRange(1, 20000)
        self._amount.setValue(2)
        self._amount.setAlignment(Qt.AlignmentFlag.AlignRight)

        self._unit = QComboBox(self)
        for label, factor in self.UNITS:
            self._unit.addItem(label, factor)
        self._unit.setCurrentIndex(1)

        row = QHBoxLayout()
        row.addWidget(self._amount, 1)
        row.addWidget(self._unit)

        form = QFormLayout()
        form.addRow("目标大小", row)
        form.addRow("", _hint("固定导出为 JPEG；压不到这个大小时会提示先缩小尺寸", self))

        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(_buttons(self))

    @property
    def target_bytes(self) -> int:
        factor = self._unit.currentData()
        return self._amount.value() * int(factor or 1024)
