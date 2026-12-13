from __future__ import annotations

from app.ui.main_window import MainWindow


def test_phash_tool_is_always_available(window: MainWindow) -> None:
    assert window.actions.action("image.phash").isEnabled()
