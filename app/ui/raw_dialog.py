"""RAW decode settings: white balance, exposure, demosaic and profiles."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from app.core.raw import (
    DEMOSAIC_ALGORITHMS,
    WHITE_BALANCE_MODES,
    CameraProfile,
    RawOptions,
    load_profile_file,
    matching_profile,
)

DIALOG_WIDTH = 460
_HINT_STYLE = "color: #96a0b3; font-size: 11px;"


class RawDialog(QDialog):
    """Collect the libraw options before a RAW file is decoded."""

    def __init__(
        self,
        options: RawOptions | None = None,
        profiles: list[CameraProfile] | None = None,
        camera_hint: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._profiles = list(profiles or [])
        current = (options or RawOptions()).normalised()
        if current.profile is not None and current.profile not in self._profiles:
            self._profiles.insert(0, current.profile)
        self.setWindowTitle("RAW 解码设置")
        self.setMinimumWidth(DIALOG_WIDTH)

        self._white_balance = QComboBox(self)
        for value, label in WHITE_BALANCE_MODES:
            self._white_balance.addItem(label, value)
        index = self._white_balance.findData(current.white_balance)
        self._white_balance.setCurrentIndex(max(0, index))

        self._exposure = QDoubleSpinBox(self)
        self._exposure.setRange(-5.0, 5.0)
        self._exposure.setSingleStep(0.1)
        self._exposure.setDecimals(1)
        self._exposure.setSuffix(" EV")
        self._exposure.setValue(current.exposure)

        self._demosaic = QComboBox(self)
        for value, label in DEMOSAIC_ALGORITHMS:
            self._demosaic.addItem(label, value)
        index = self._demosaic.findData(current.demosaic)
        self._demosaic.setCurrentIndex(max(0, index))

        self._profile = QComboBox(self)
        self._profile.addItem("相机内置（libraw 矩阵）", None)
        for profile in self._profiles:
            self._profile.addItem(profile.name, profile)
        selected = current.profile
        if selected is None:
            selected = matching_profile(self._profiles, camera_hint)
        if selected is not None:
            index = self._profile.findData(selected)
            if index >= 0:
                self._profile.setCurrentIndex(index)

        load_button = QPushButton("加载配置文件…", self)
        load_button.clicked.connect(self._load_profile)
        profile_row = QHBoxLayout()
        profile_row.addWidget(self._profile, 1)
        profile_row.addWidget(load_button)

        hint = QLabel(
            "相机配置是 JSON 文件（3×3 线性 sRGB 矩阵 + 可选曝光），"
            "放在用户数据目录的 camera_profiles 文件夹即可自动出现在这里；"
            "它不是完整的 DCP/ICC 引擎。",
            self,
        )
        hint.setWordWrap(True)
        hint.setStyleSheet(_HINT_STYLE)

        form = QFormLayout()
        form.addRow("白平衡", self._white_balance)
        form.addRow("曝光", self._exposure)
        form.addRow("去马赛克", self._demosaic)
        form.addRow("相机配置", profile_row)
        form.addRow("", hint)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            self,
        )
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("解码")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(buttons)

    @property
    def options(self) -> RawOptions:
        profile = self._profile.currentData()
        return RawOptions(
            white_balance=str(self._white_balance.currentData()),
            exposure=self._exposure.value(),
            demosaic=str(self._demosaic.currentData()),
            profile=profile if isinstance(profile, CameraProfile) else None,
        ).normalised()

    def _load_profile(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "加载相机配置", "", "相机配置 (*.json);;所有文件 (*)"
        )
        if not path:
            return
        try:
            profile = load_profile_file(path)
        except (OSError, ValueError, TypeError) as exc:
            QMessageBox.warning(self, "配置无法加载", str(exc))
            return
        if profile not in self._profiles:
            self._profiles.append(profile)
            self._profile.addItem(profile.name, profile)
        index = self._profile.findData(profile)
        if index >= 0:
            self._profile.setCurrentIndex(index)
