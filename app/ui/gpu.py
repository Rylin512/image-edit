"""Opt-in OpenGL viewport for the canvas.

Qt paints a ``QGraphicsView`` through its viewport widget. Handing that widget
to ``QOpenGLWidget`` moves the compositing of the zoomed, tinted picture onto
the GPU, which is what makes smooth panning and zooming cheaper on large
images. The image pipeline itself stays on the CPU.

The feature is never assumed to work: it is opt-in, and any environment that
cannot host a context keeps the default software viewport.
"""

from __future__ import annotations

import logging

from PySide6.QtGui import QGuiApplication, QOpenGLContext
from PySide6.QtWidgets import QWidget

logger = logging.getLogger(__name__)

# Headless platforms used by the test suite and CI cannot host a GL context.
SOFTWARE_PLATFORMS = frozenset({"offscreen", "minimal", "vnc", "webgl"})


def is_supported() -> bool:
    """True when this Qt platform plug-in can create an OpenGL context."""
    if QGuiApplication.platformName() in SOFTWARE_PLATFORMS:
        return False
    try:
        context = QOpenGLContext()
        if not context.create():
            logger.info("OpenGL context creation failed")
            return False
    except Exception:  # pragma: no cover - driver specific
        logger.exception("OpenGL context probe failed")
        return False
    return True


def create_viewport() -> QWidget | None:
    """Return an OpenGL viewport widget, or None when it is unavailable."""
    if not is_supported():
        return None
    try:
        from PySide6.QtOpenGLWidgets import QOpenGLWidget
    except ImportError:  # pragma: no cover - module ships with PySide6
        logger.info("PySide6.QtOpenGLWidgets is unavailable")
        return None
    try:
        return QOpenGLWidget()
    except Exception:  # pragma: no cover - driver specific
        logger.exception("Could not create the OpenGL viewport")
        return None
