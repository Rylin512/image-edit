from __future__ import annotations

from app.ui import gpu


def test_headless_platforms_report_no_opengl(qapp) -> None:
    # The suite runs with QT_QPA_PLATFORM=offscreen, which cannot host a context.
    assert not gpu.is_supported()


def test_viewport_creation_returns_none_when_unsupported(qapp) -> None:
    assert gpu.create_viewport() is None
