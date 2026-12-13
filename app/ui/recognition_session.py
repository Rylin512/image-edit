"""Face and cut-out sessions for the main window.

Kept in one mixin so the window does not grow another few hundred lines: every
method here drives the recognition overlay and panel, and every pixel operation
goes through :meth:`MainWindow.apply_operation`, so undo works exactly like the
rest of the app.

Workflow
--------
Faces      detect → boxes → click to toggle, drag to add → Enter crops.
Cut-out    segment → mask preview → threshold / invert retune live → Enter
           keeps the subject and makes everything else transparent. The manual
           entry draws a box first and segments only inside it.
"""

from __future__ import annotations

import logging

import numpy as np
from PySide6.QtCore import QEvent, QRect, QSize, Qt
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QApplication

from app.core import cutout
from app.core.cutout import Mask, SegmentOptions
from app.core.faces import detect_faces, union_rect
from app.core.image_ops import crop_image
from app.ui.recognition_panel import RecognitionPanel

logger = logging.getLogger(__name__)

MASK_PREVIEW_LIMIT = 720


class RecognitionMixin:
    """Methods mixed into ``MainWindow``; uses its canvas, document and pipeline."""

    # -- construction ----------------------------------------------------
    def _build_recognition_panel(self) -> None:
        self._recognition_kind: str | None = None  # "faces" | "subject"
        self._cutout_mask: np.ndarray | None = None
        self._cutout_coverage = 0.0
        self._cutout_source: QImage | None = None
        self._cutout_rect: QRect | None = None
        self._cutout_alpha: np.ndarray | None = None
        self._cutout_options = SegmentOptions()
        self._cutout_feather = 0
        self._recognition_panel: RecognitionPanel | None = None
        self._ensure_recognition_panel()

    def _ensure_recognition_panel(self) -> RecognitionPanel | None:
        """Create the panel, or replace it if Qt destroyed the old one.

        The panel is a child of the canvas. Rebuilding the viewport (the OpenGL
        toggle) never touches it, but a canvas rebuild or a widget deletion can,
        so every access goes through this guard instead of a raw attribute.
        """
        panel = self._recognition_panel
        if panel is not None:
            try:
                panel.objectName()
            except RuntimeError:
                panel = None
        if panel is None:
            panel = RecognitionPanel(self._canvas)
            panel.modeRequested.connect(self._on_recognition_panel_mode)
            panel.thresholdChanged.connect(self._on_cutout_threshold)
            panel.featherChanged.connect(self._on_cutout_feather)
            panel.invertToggled.connect(self._on_cutout_invert)
            panel.seedToggled.connect(self._canvas.recognition_overlay.set_picking_seed)
            self._recognition_panel = panel
            # The panel floats over the canvas, so it has to be repositioned on
            # every viewport resize rather than only when it first appears.
            self._canvas.viewport().installEventFilter(self)
        return panel

    def _layout_recognition_panel(self) -> None:
        panel = self._ensure_recognition_panel()
        if panel is None or not panel.isVisible():
            return
        margin = 14
        viewport = self._canvas.viewport()
        # Clamp to the viewport so a narrow or short window cannot push the
        # panel off-screen; it used to be placed below the visible area whenever
        # the window was shorter than the panel.
        x = margin
        y = max(margin, viewport.height() - panel.height() - 72)
        panel.move(x, y)

    def eventFilter(self, watched, event) -> bool:  # noqa: N802 - Qt naming
        if watched is self._canvas.viewport() and event.type() == QEvent.Type.Resize:
            self._layout_recognition_panel()
        return super().eventFilter(watched, event)

    def _show_recognition_panel(self) -> None:
        panel = self._ensure_recognition_panel()
        if panel is None:
            return
        panel.raise_()
        panel.show()
        self._layout_recognition_panel()

    def _hide_recognition_panel(self) -> None:
        panel = self._ensure_recognition_panel()
        if panel is not None:
            panel.hide()

    # -- entry points ----------------------------------------------------
    def _begin_face_auto(self) -> None:
        if not self._require_image():
            return
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            faces = detect_faces(self._document.image)
        except Exception:
            # Every backend can fail on a damaged bitmap or a broken model
            # install. Failing silently made the menu entry look dead.
            logger.exception("face detection failed")
            self.statusBar().showMessage("人脸识别失败，请重试或换一张照片", 6000)
            return
        finally:
            QApplication.restoreOverrideCursor()

        self._prepare_recognition("faces")
        panel = self._ensure_recognition_panel()
        if panel is None:
            return
        panel.show_mode("faces")
        panel.set_hint("点击切换选中；在图上拖动可补一个框")
        self._canvas.begin_faces(
            faces,
            accept_label="裁切所选人脸",
            hint="点击选中或取消，拖动补框，Enter 裁切",
        )
        self._show_recognition_panel()
        if faces:
            self.statusBar().showMessage(f"找到 {len(faces)} 张人脸", 5000)
        else:
            self.statusBar().showMessage("没有找到人脸，可以直接在图上拖框", 6000)

    def _begin_face_manual(self) -> None:
        if not self._require_image():
            return
        self._prepare_recognition("faces")
        panel = self._ensure_recognition_panel()
        if panel is None:
            return
        panel.show_mode("faces")
        panel.set_hint("在图片上拖出一个框，Enter 裁切")
        self._canvas.begin_faces(
            [],
            accept_label="裁切所选人脸",
            hint="在图片上拖出一个框，Enter 裁切",
        )
        self._show_recognition_panel()

    def _begin_cutout_auto(self) -> None:
        if not self._require_image():
            return
        self._prepare_recognition("subject")
        self._cutout_source = self._document.image
        self._cutout_rect = None
        self._cutout_alpha = None
        self._cutout_options = SegmentOptions(invert=self._cutout_options.invert)
        self._run_cutout()

    def _begin_cutout_manual(self) -> None:
        if not self._require_image():
            return
        self._prepare_recognition("subject")
        self._cutout_source = None
        self._cutout_rect = None
        self._cutout_mask = None
        self._cutout_coverage = 0.0
        self._cutout_alpha = None
        panel = self._ensure_recognition_panel()
        if panel is None:
            return
        panel.show_mode("subject")
        panel.set_hint("先拖动框出主体所在范围")
        self._canvas.begin_subject(
            None,
            accept_label="应用抠图",
            hint="拖动框出主体范围，松手后自动分离前景",
        )
        self._show_recognition_panel()

    def _prepare_recognition(self, kind: str) -> None:
        self._cancel_adjust_dialog()
        self._cancel_text_session()
        self._recognition_kind = kind

    def _require_image(self) -> bool:
        if self._document.is_empty:
            self.statusBar().showMessage("请先打开一张图片", 3000)
            return False
        return True

    # -- panel callbacks -------------------------------------------------
    def _on_recognition_panel_mode(self, mode: str) -> None:
        if mode == "auto":
            self._begin_cutout_auto()
        elif mode == "manual":
            self._begin_face_manual()
        elif mode == "subject":
            self._begin_cutout_auto()
        elif mode == "faces":
            self._begin_face_auto()

    def _on_cutout_threshold(self, threshold: float) -> None:
        self._cutout_options = SegmentOptions(
            threshold=threshold,
            invert=self._cutout_options.invert,
            smooth=self._cutout_options.smooth,
        )
        if self._has_cutout_run():
            self._run_cutout()

    def _on_cutout_feather(self, feather: int) -> None:
        self._cutout_feather = feather
        # Feather softens the mask edge, so the tinted preview has to follow or
        # moving the slider looks like it did nothing until the cut is applied.
        if self._has_cutout_run():
            overlay = self._canvas.recognition_overlay
            if overlay is not None:
                overlay.set_mask(self._mask_preview(), self._cutout_coverage)

    def _on_cutout_invert(self, invert: bool) -> None:
        self._cutout_options = SegmentOptions(
            threshold=self._cutout_options.threshold,
            invert=invert,
            smooth=self._cutout_options.smooth,
        )
        if self._has_cutout_run():
            self._run_cutout()

    def _has_cutout_run(self) -> bool:
        """True once a segmentation exists; sliders must not invent one."""
        return self._cutout_mask is not None

    # -- segmentation ----------------------------------------------------
    def _run_cutout(self) -> None:
        source = self._cutout_source or self._document.image
        rect = self._cutout_rect
        sample = source.copy(rect) if rect is not None else source

        # The model's saliency map does not depend on the threshold, so it is
        # computed once and reused while the slider moves. Only retuning the
        # options (threshold / invert) re-enters this method after a first run.
        alpha = self._cutout_alpha
        try:
            if alpha is None:
                QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
                try:
                    mask = cutout.segment_subject(sample, self._cutout_options)
                    alpha = cutout.salient_map(sample)
                finally:
                    QApplication.restoreOverrideCursor()
            else:
                mask = cutout.segment_from_alpha(alpha, self._cutout_options)
        except Exception:
            # A failed segmentation used to leave the window unchanged with no
            # message at all, so the button looked broken. Report it and drop the
            # session instead of showing a half-built overlay.
            logger.exception("cut-out segmentation failed")
            self.statusBar().showMessage("自动抠图失败，请重试或换一张照片", 6000)
            self._finish_recognition()
            return
        self._cutout_alpha = alpha

        self._cutout_mask = mask.data
        self._cutout_coverage = mask.coverage
        panel = self._ensure_recognition_panel()
        hint = "拖动阈值微调，Enter 应用"
        if panel is not None:
            panel.show_mode("subject")
            panel.set_values(
                self._cutout_options.threshold, self._cutout_feather, self._cutout_options.invert
            )
            panel.set_hint(hint)
        preview = self._mask_preview()
        if self._canvas.is_recognising:
            overlay = self._canvas.recognition_overlay
            # A session carried over from face mode still holds its boxes; this
            # path updates the mask in place, so clear them here rather than
            # leaving stale rectangles painted over the cut-out preview.
            overlay.set_faces([])
            overlay.set_mask(preview, mask.coverage)
            overlay.set_hint(hint)
        else:
            self._canvas.begin_subject(
                preview,
                coverage=mask.coverage,
                accept_label="应用抠图",
                hint=hint,
            )
            self._show_recognition_panel()
        if mask.empty:
            self.statusBar().showMessage("没有找到明显主体，可以手动框选", 6000)
        else:
            self.statusBar().showMessage(f"主体约占画面 {mask.coverage * 100:.0f}%", 4000)

    def _mask_preview(self) -> QImage | None:
        """A tinted mask preview at document resolution, one pixel per pixel.

        The overlay stretches this preview over the document bounds, so any
        size mismatch shows up as a misaligned highlight. Drawing a
        down-scaled preview at the document origin placed it at the top-left
        corner instead of over the subject, so the preview is built at
        document resolution and only the tinting work is done small.
        """
        mask = self._cutout_mask
        if mask is None:
            return None
        height, width = mask.shape
        target = self._cutout_rect or QRect(
            0, 0, self._document.image.width(), self._document.image.height()
        )

        # Thin the mask down to the preview limit before building the RGBA
        # array; the tint is a flat colour, so sampling the mask is enough and
        # it keeps a 12 MP cut from allocating a 48 MB array.
        scale = min(1.0, MASK_PREVIEW_LIMIT / max(width, height))
        if scale < 1.0:
            rows = np.clip(
                (np.arange(max(1, round(height * scale))) / scale).astype(int), 0, height - 1
            )
            cols = np.clip(
                (np.arange(max(1, round(width * scale))) / scale).astype(int), 0, width - 1
            )
            small = mask[np.ix_(rows, cols)].astype(np.float32) / 255.0
        else:
            small = mask.astype(np.float32) / 255.0

        # Mirror the feather the commit will apply, scaled down with the mask so
        # the soft edge looks the same at preview size as at full size.
        if self._cutout_feather > 0:
            small = cutout._feather(small, max(1, round(self._cutout_feather * scale)))

        rgba = np.zeros((*small.shape, 4), dtype=np.uint8)
        rgba[..., 0] = 70
        rgba[..., 1] = 170
        rgba[..., 2] = 255
        rgba[..., 3] = np.clip(small * 190.0, 0, 255).astype(np.uint8)
        tint = QImage(
            rgba.data,
            small.shape[1],
            small.shape[0],
            small.shape[1] * 4,
            QImage.Format.Format_RGBA8888,
        ).copy()

        full = QImage(self._document.image.size(), QImage.Format.Format_ARGB32)
        full.fill(Qt.GlobalColor.transparent)
        painter = QPainter(full)
        # Stretch into the box the mask covers, so the highlight always matches
        # the pixels the cut keeps regardless of the preview's own size.
        painter.drawImage(QRect(target.topLeft(), QSize(target.width(), target.height())), tint)
        painter.end()
        return full

    # -- signals ---------------------------------------------------------
    def _on_recognition_accepted(self) -> None:
        # The teardown must run even when the apply path raises: otherwise the
        # canvas stays in recognition mode, the overlay keeps swallowing clicks
        # and the menu looks frozen until another file is opened.
        try:
            if self._recognition_kind == "faces":
                self._apply_face_crop()
            elif self._recognition_kind == "subject":
                self._apply_subject_cutout()
        except Exception:
            logger.exception("applying the recognition result failed")
            self.statusBar().showMessage("应用失败，请重试或换一种方式", 6000)
        finally:
            self._finish_recognition()

    def _on_recognition_cancelled(self) -> None:
        self._finish_recognition()

    def _on_recognition_box(self, rect) -> None:
        """The user drew a box in subject mode: segment inside it."""
        if self._recognition_kind != "subject" or rect is None:
            return
        box = rect.toAlignedRect().intersected(self._document.image.rect())
        if box.width() < 3 or box.height() < 3:
            # An empty or near-empty box has no interior to segment, and
            # QImage.copy() on an empty rect returns the whole image, which
            # silently turned a stray click into a full-frame cut-out.
            return
        self._cutout_rect = box
        self._cutout_source = self._document.image
        # A different box means a different crop, so the cached saliency map no
        # longer applies.
        self._cutout_alpha = None
        self._run_cutout()

    def _on_recognition_seed(self, x: int, y: int, foreground: bool) -> None:
        # Manual seed refinement is intentionally left out for now: the
        # threshold and the box cover the same cases without another UI state.
        self.statusBar().showMessage("请用阈值滑杆微调选区", 3000)

    def _finish_recognition(self) -> None:
        self._recognition_kind = None
        self._cutout_mask = None
        self._cutout_coverage = 0.0
        self._cutout_alpha = None
        self._cutout_source = None
        self._cutout_rect = None
        self._canvas.end_recognition()
        self._hide_recognition_panel()

    def _cancel_recognition_session(self) -> None:
        if self._recognition_kind is not None or self._canvas.is_recognising:
            # Clear the overlay first so the next session starts from a clean
            # slate even if it begins in the same event-loop turn.
            self._canvas.end_recognition()
            self._finish_recognition()

    # -- commits ---------------------------------------------------------
    def _apply_face_crop(self) -> None:
        overlay = self._canvas.recognition_overlay
        faces = overlay.selected_faces
        manual = overlay.manual_box
        image = self._document.image
        if manual is not None:
            target = manual.toAlignedRect().intersected(image.rect())
        elif faces:
            target = union_rect(faces, image, padding=0.35)
        else:
            return
        if target.width() < 8 or target.height() < 8:
            self.statusBar().showMessage("选区太小", 3000)
            return
        if target == image.rect():
            self.statusBar().showMessage("整张图都被选中，没有可裁的部分", 3000)
            return
        label = f"裁切人脸（{len(faces)} 张）" if faces else "裁切人脸"
        if self.apply_operation(label, lambda source: crop_image(source, target)) is not None:
            self.statusBar().showMessage(f"已裁切为 {target.width()} × {target.height()}", 4000)

    def _apply_subject_cutout(self) -> None:
        mask = self._cutout_mask
        if mask is None:
            self.statusBar().showMessage("还没有抠图结果", 3000)
            return
        height, width = mask.shape
        offset = self._cutout_rect
        image = self._document.image
        inside = offset is not None
        if inside:
            # Clamp the paste rect to the document. A box drawn while the view
            # was scrolled can extend past the image edge, and the slice below
            # then raises a broadcast error that aborts the whole confirm.
            x0 = max(0, min(offset.x(), image.width()))
            y0 = max(0, min(offset.y(), image.height()))
            x1 = max(x0, min(offset.x() + width, image.width()))
            y1 = max(y0, min(offset.y() + height, image.height()))
            inside = x1 > x0 and y1 > y0
        if not inside:
            full = mask
        else:
            # Box mode segments inside the box only. Outside the box nothing was
            # analysed, so it must not be treated as background: keep it opaque.
            # A caller who wants the box to act as a crop gets that from
            # 裁切, not from 抠图.
            full = np.full((image.height(), image.width()), 255, dtype=np.uint8)
            full[y0:y1, x0:x1] = mask[
                y0 - offset.y() : y1 - offset.y(), x0 - offset.x() : x1 - offset.x()
            ]
        result = Mask(
            data=full,
            coverage=float((full > 0).mean()),
            coverage_rect=QRect(0, 0, full.shape[1], full.shape[0]),
        )
        # The mask already reflects ``invert``: segment_subject applied it, so an
        # empty foreground is the only state worth blocking.
        kept = int((full > 0).sum())
        if kept <= 0:
            self.statusBar().showMessage("抠图结果为空，请调整阈值", 4000)
            return
        feather = self._cutout_feather
        if (
            self.apply_operation(
                "抠出主体",
                lambda source: cutout.apply_mask(source, result, feather=feather),
            )
            is not None
        ):
            self.statusBar().showMessage("已抠出主体，背景变为透明", 4000)
