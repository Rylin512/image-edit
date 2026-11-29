from __future__ import annotations

import json

from PySide6.QtWidgets import QFileDialog

from app.core.raw import CameraProfile
from app.ui.raw_dialog import RawDialog


def test_dialog_returns_the_default_options(qapp) -> None:
    dialog = RawDialog()

    options = dialog.options

    assert options.white_balance == "camera"
    assert options.exposure == 0.0
    assert options.demosaic == "AHD"
    assert options.profile is None


def test_dialog_edits_white_balance_and_exposure(qapp) -> None:
    dialog = RawDialog()
    dialog._white_balance.setCurrentIndex(dialog._white_balance.findData("auto"))
    dialog._exposure.setValue(1.5)
    dialog._demosaic.setCurrentIndex(dialog._demosaic.findData("DCB"))

    options = dialog.options

    assert options.white_balance == "auto"
    assert options.exposure == 1.5
    assert options.demosaic == "DCB"


def test_dialog_selects_a_profile_by_camera_hint(qapp) -> None:
    profile = CameraProfile("Canon look", camera="Canon EOS R5")

    dialog = RawDialog(profiles=[profile], camera_hint="Canon EOS R5")

    assert dialog.options.profile == profile


def test_dialog_can_load_a_profile_file(qapp, tmp_path, monkeypatch) -> None:
    path = tmp_path / "look.json"
    path.write_text(json.dumps({"name": "Loaded look"}), encoding="utf-8")
    monkeypatch.setattr(
        QFileDialog,
        "getOpenFileName",
        lambda *args, **kwargs: (str(path), ""),
    )
    dialog = RawDialog()

    dialog._load_profile()

    assert dialog.options.profile is not None
    assert dialog.options.profile.name == "Loaded look"
