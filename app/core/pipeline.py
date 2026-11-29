"""Chooses between the GPU and CPU implementations of each operation.

The public surface mirrors :mod:`app.core.image_ops` and
:mod:`app.core.filters`, so callers (undo commands, dialogs, tests) do not care
which path runs. The software functions stay the single source of truth: they
are always available, and they take over whenever the GPU is missing or a
shader fails at runtime.
"""

from __future__ import annotations

import logging

from PySide6.QtGui import QImage

from app.core import depth, filters, image_ops
from app.core.gpu_pipeline import GpuPipeline
from app.core.image_ops import MOSAIC_BLOCK

logger = logging.getLogger(__name__)


class ImagePipeline:
    """Routes heavy image work to the GPU when one is usable."""

    def __init__(self, prefer_gpu: bool = True) -> None:
        self._gpu = GpuPipeline.create() if prefer_gpu else None
        self._gpu_enabled = self._gpu is not None
        if prefer_gpu and self._gpu is None:
            logger.info("GPU pipeline unavailable; using the software pipeline")

    @property
    def gpu_available(self) -> bool:
        return self._gpu is not None

    @property
    def gpu_active(self) -> bool:
        return self._gpu_enabled

    def set_gpu_enabled(self, enabled: bool) -> bool:
        """Turn the GPU path on or off; returns the state now in force."""
        self._gpu_enabled = bool(enabled) and self._gpu is not None
        return self._gpu_enabled

    # -- dispatching -----------------------------------------------------
    def _call(self, gpu_method, cpu_method, *args, deep_ok: bool = True, **kwargs):
        if args and depth.is_deep(args[0]) and not deep_ok:
            return cpu_method(*args, **kwargs)
        if self._gpu_enabled and self._gpu is not None:
            try:
                return gpu_method(self._gpu, *args, **kwargs)
            except Exception:  # pragma: no cover - driver specific
                logger.exception("GPU operation failed; falling back to the CPU")
                self._gpu_enabled = False
        return cpu_method(*args, **kwargs)

    # -- colour ----------------------------------------------------------
    def adjust_colors(
        self,
        image: QImage,
        brightness: int = 0,
        contrast: int = 0,
        saturation: int = 0,
        vibrance: int = 0,
    ) -> QImage:
        return self._call(
            GpuPipeline.adjust_colors,
            image_ops.adjust_colors,
            image,
            brightness,
            contrast,
            saturation,
            vibrance,
        )

    def to_grayscale(self, image: QImage) -> QImage:
        return self._call(GpuPipeline.to_grayscale, image_ops.to_grayscale, image)

    def invert_colors(self, image: QImage) -> QImage:
        return self._call(GpuPipeline.invert_colors, image_ops.invert_colors, image)

    def equalize(self, image: QImage) -> QImage:
        # The GPU path uses a 256-entry LUT, so high-depth equalisation stays CPU.
        return self._call(
            GpuPipeline.equalize,
            image_ops.equalize,
            image,
            deep_ok=False,
        )

    def auto_enhance(self, image: QImage) -> QImage:
        """One click: read the histogram, then run the sliders it implies."""
        advice = image_ops.suggest_adjustment(image)
        return self.adjust_colors(image, *advice.values())

    # -- denoise ---------------------------------------------------------
    def box_blur(self, image: QImage, radius: int = 1) -> QImage:
        return self._call(GpuPipeline.box_blur, filters.box_blur, image, radius)

    def gaussian_blur(self, image: QImage, radius: int = 1, passes: int = 3) -> QImage:
        return self._call(GpuPipeline.gaussian_blur, filters.gaussian_blur, image, radius, passes)

    def median_blur(self, image: QImage) -> QImage:
        return self._call(GpuPipeline.median_blur, filters.median_blur, image)

    # -- compositing -----------------------------------------------------
    def pixelate_region(self, image: QImage, rect, block: int = MOSAIC_BLOCK) -> QImage:
        return self._call(
            GpuPipeline.pixelate_region,
            image_ops.pixelate_region,
            image,
            rect,
            block,
        )
