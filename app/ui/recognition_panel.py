"""Small floating panel for the face and cut-out tools.

The panel is a child of the canvas viewport, sits in the bottom-left corner and
only appears while a recognition session runs. Every knob is applied through a
callback, so the window owns the state and the panel stays dumb.
"""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QVBoxLayout,
    QWidget,
)

PANEL_WIDTH = 264


class RecognitionPanel(QWidget):
    """Mode picker plus the sliders of whichever tool is active."""

    modeRequested = Signal(str)  # "faces-auto", "faces-manual", "subject-auto"
    seedToggled = Signal(bool)
    thresholdChanged = Signal(float)
    featherChanged = Signal(int)
    invertToggled = Signal(bool)

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("recognition_panel")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setFixedWidth(PANEL_WIDTH)

        self._title = QLabel("识别", self)
        self._title.setObjectName("recognition_title")

        self._auto = QPushButton("自动识别", self)
        self._manual = QPushButton("手动框选", self)
        self._auto.clicked.connect(lambda: self.modeRequested.emit("auto"))
        self._manual.clicked.connect(lambda: self.modeRequested.emit("manual"))

        self._auto_button = self._push("自动抠图", lambda: self.modeRequested.emit("subject"))
        self._face_button = self._push("重新检测人脸", lambda: self.modeRequested.emit("faces"))
        self._seed = QCheckBox("点击补选前景 / 底色", self)
        self._seed.setToolTip("点主体补上，按住 Ctrl 点击背景剔除")
        self._seed.toggled.connect(self.seedToggled.emit)

        self._threshold_label = QLabel("阈值 50%", self)
        self._threshold = QSlider(Qt.Orientation.Horizontal, self)
        self._threshold.setRange(20, 85)
        self._threshold.setValue(50)
        self._threshold.valueChanged.connect(self._on_threshold)

        self._feather_label = QLabel("羽化 0 px", self)
        self._feather = QSlider(Qt.Orientation.Horizontal, self)
        self._feather.setRange(0, 6)
        self._feather.valueChanged.connect(self._on_feather)

        self._invert = QCheckBox("反向（保留背景）", self)
        self._invert.toggled.connect(self.invertToggled.emit)

        self._hint = QLabel("", self)
        self._hint.setWordWrap(True)
        self._hint.setObjectName("recognition_hint")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(6)
        layout.addWidget(self._title)
        row = QHBoxLayout()
        row.setSpacing(6)
        row.addWidget(self._auto)
        row.addWidget(self._manual)
        layout.addLayout(row)
        layout.addWidget(self._auto_button)
        layout.addWidget(self._face_button)
        layout.addWidget(self._threshold_label)
        layout.addWidget(self._threshold)
        layout.addWidget(self._feather_label)
        layout.addWidget(self._feather)
        layout.addWidget(self._invert)
        layout.addWidget(self._seed)
        layout.addWidget(self._hint)
        self.hide()

    def _push(self, text: str, slot: Callable[[], None]) -> QPushButton:
        button = QPushButton(text, self)
        button.clicked.connect(slot)
        return button

    # -- state -----------------------------------------------------------
    def show_mode(self, mode: str) -> None:
        """``faces`` or ``subject``; shows only the controls that apply."""
        faces = mode == "faces"
        self._title.setText("人脸识别" if faces else "自动抠图")
        self._auto.setVisible(faces)
        self._manual.setVisible(faces)
        self._face_button.setVisible(faces)
        self._auto_button.setVisible(not faces)
        self._threshold_label.setVisible(not faces)
        self._threshold.setVisible(not faces)
        self._feather_label.setVisible(not faces)
        self._feather.setVisible(not faces)
        self._invert.setVisible(not faces)
        self._seed.setVisible(not faces)
        self.adjustSize()

    def set_hint(self, text: str) -> None:
        self._hint.setText(text)
        self.adjustSize()

    def set_threshold(self, value: float) -> None:
        # Clamp to the slider's own range first: a value outside it makes
        # setValue() silently clamp while the label would show the raw number,
        # so the two widgets disagreed about the current threshold.
        percent = min(self._threshold.maximum(), max(self._threshold.minimum(), round(value * 100)))
        self._threshold.blockSignals(True)
        self._threshold.setValue(percent)
        self._threshold.blockSignals(False)
        self._threshold_label.setText(f"阈值 {percent}%")

    def set_values(self, threshold: float, feather: int, invert: bool) -> None:
        self.set_threshold(threshold)
        # Clamp for the same reason as the threshold: setValue() silently
        # clamps, so the label would otherwise report a value the slider is not
        # showing.
        feather = min(self._feather.maximum(), max(self._feather.minimum(), feather))
        self._feather.blockSignals(True)
        self._feather.setValue(feather)
        self._feather.blockSignals(False)
        self._feather_label.setText(f"羽化 {feather} px")
        self._invert.blockSignals(True)
        self._invert.setChecked(invert)
        self._invert.blockSignals(False)

    def _on_threshold(self, value: int) -> None:
        self._threshold_label.setText(f"阈值 {value}%")
        self.thresholdChanged.emit(value / 100.0)

    def _on_feather(self, value: int) -> None:
        self._feather_label.setText(f"羽化 {value} px")
        self.featherChanged.emit(value)
