"""Main window: document wiring, menus, actions, status bar and persistence."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QByteArray, QRect, QRectF, QSettings, QSize, Qt, QTimer
from PySide6.QtGui import (
    QCloseEvent,
    QDragEnterEvent,
    QDropEvent,
    QIcon,
    QImage,
    QKeySequence,
    QUndoStack,
)
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFileDialog,
    QLabel,
    QMainWindow,
    QMenu,
    QMessageBox,
    QToolBar,
    QToolButton,
)

from app import __version__
from app.core import depth
from app.core.codecs import encode_image, format_filter
from app.core.commands import ImageOperationCommand, apply_exif, apply_image_operation
from app.core.document import ImageDocument
from app.core.exif import embed_exif, read_exif, supports_exif_write
from app.core.formats import is_raw_path, module_available
from app.core.image_ops import (
    TextBox,
    crop_image,
    default_text_box,
    draw_text_box,
    flip_horizontal,
    flip_vertical,
    quality_for_target,
    resize_image,
    rotate_180,
    rotate_left,
    rotate_right,
    suggest_adjustment,
)
from app.core.pipeline import ImagePipeline
from app.core.raw import RawOptions, load_profiles
from app.ui.actions import ActionRegistry
from app.ui.canvas import CanvasView
from app.ui.compress_dialog import CompressDialog
from app.ui.exif_dialog import ExifDialog
from app.ui.icons import make_icon
from app.ui.image_dialogs import AdjustDialog, ExportDialog, ResizeDialog
from app.ui.phash_dialog import PhashDialog
from app.ui.raw_dialog import RawDialog
from app.ui.recognition_session import RecognitionMixin
from app.ui.text_tool import TextToolDialog
from app.ui.theme import enable_dark_title_bar
from app.utils.files import (
    IMAGE_SAVE_FILTER,
    can_write_in_place,
    format_size,
    image_open_filter,
    is_supported_image,
    save_format_for_path,
    suffix_from_filter,
    write_bytes_atomically,
)
from app.utils.paths import resource_path

# Key, menu label, width / height. Keeping the presets in one place lets the
# crop menu and the toolbar drop-down stay in sync.
CROP_RATIOS: tuple[tuple[str, str, float], ...] = (
    ("image.crop.1_1", "1:1 方形", 1.0),
    ("image.crop.4_3", "4:3 横向", 4.0 / 3.0),
    ("image.crop.3_4", "3:4 竖向", 3.0 / 4.0),
    ("image.crop.3_2", "3:2 横向", 3.0 / 2.0),
    ("image.crop.2_3", "2:3 竖向", 2.0 / 3.0),
    ("image.crop.16_9", "16:9 宽屏", 16.0 / 9.0),
    ("image.crop.9_16", "9:16 竖屏", 9.0 / 16.0),
)

# File dialog filter for the size-targeted export.
JPEG_EXPORT_FILTER = "JPEG 图片 (*.jpg *.jpeg)"

# Live previews render on a copy no larger than these limits and are painted
# back at document size through the pixmap's device pixel ratio.
PREVIEW_COARSE = 900
PREVIEW_FINE = 1400
PREVIEW_FINE_MAX = 1800


class MainWindow(RecognitionMixin, QMainWindow):
    """Shell that owns the document, undo stack and canvas."""

    UNDO_LIMIT = 20

    def __init__(self, settings: QSettings | None = None) -> None:
        super().__init__()
        self._settings = settings or QSettings()
        self._document = ImageDocument(self)
        self._undo_stack = QUndoStack(self)
        self._undo_stack.setUndoLimit(self.UNDO_LIMIT)
        self._actions = ActionRegistry(self)
        self._titlebar_themed = False
        self._crop_purpose = "crop"
        self._crop_menu_button: QToolButton | None = None
        self._adjust_dialog: AdjustDialog | None = None
        self._adjust_values: tuple[int, int, int, int] = (0, 0, 0, 0)
        self._text_dialog: TextToolDialog | None = None
        self._last_raw_options = RawOptions()
        self._preview_cache: dict[str, object] = {}
        self._preview_timer = QTimer(self)
        self._preview_timer.setSingleShot(True)
        self._preview_timer.setInterval(16)
        self._preview_timer.timeout.connect(lambda: self._render_preview("coarse"))
        self._refine_timer = QTimer(self)
        self._refine_timer.setSingleShot(True)
        self._refine_timer.setInterval(220)
        self._refine_timer.timeout.connect(lambda: self._render_preview("fine"))

        self.setMinimumSize(760, 500)
        self._canvas = CanvasView(self)
        self.setCentralWidget(self._canvas)
        self.setAcceptDrops(True)
        self._install_icon()

        # Hardware acceleration is the default: the pipeline probes for a GPU
        # and falls back to the pure Python/Qt path when none is usable.
        prefer_gpu = self._settings.value("view/opengl", True, type=bool)
        self._pipeline = ImagePipeline(prefer_gpu=prefer_gpu)

        self._build_actions()
        self._build_menus()
        self._build_toolbar()
        self._build_status_bar()
        self._build_recognition_panel()
        self._connect_signals()
        self._restore_window_state()

        self._update_title()
        self._update_document_labels()
        self._update_action_states()
        self.statusBar().showMessage("就绪", 4000)

    # -- public API used by feature modules and tests --------------------
    @property
    def document(self) -> ImageDocument:
        return self._document

    @property
    def undo_stack(self) -> QUndoStack:
        return self._undo_stack

    @property
    def canvas(self) -> CanvasView:
        return self._canvas

    @property
    def actions(self) -> ActionRegistry:
        return self._actions

    def apply_operation(
        self, text: str, operation: Callable[[QImage], QImage]
    ) -> ImageOperationCommand | None:
        """Run an undoable operation on the current image."""
        command = apply_image_operation(self._document, self._undo_stack, text, operation)
        if command is None:
            self.statusBar().showMessage("请先打开一张图片", 3000)
        return command

    def load_path(self, path: str | Path) -> bool:
        """Load a file into the window, asking before discarding edits."""
        if not self._confirm_discard():
            return False
        return self._load_path_unchecked(path)

    def _load_path_unchecked(self, path: str | Path) -> bool:
        """Load a file after the caller has already handled unsaved changes."""
        self._cancel_adjust_dialog()
        self._cancel_text_session()
        target = Path(path)
        raw_options = None
        if is_raw_path(target) and module_available("rawpy"):
            raw_options, accepted = self._choose_raw_options(target)
            if not accepted:
                return False
        if not self._document.load(target, raw_options=raw_options):
            detail = self._document.last_error
            message = f"无法打开图片：\n{target}"
            if detail:
                message += f"\n\n{detail}"
            QMessageBox.warning(self, "打开失败", message)
            return False

        self._undo_stack.clear()
        self._canvas.reset_view()
        self._canvas.animate_image_in()
        self._canvas.setFocus()
        self._remember_directory(target)
        self.statusBar().showMessage(f"已打开 {target.name}", 5000)
        return True

    def _choose_raw_options(self, target: Path):
        """Ask for decode settings before handing a RAW file to libraw."""
        camera_hint = ""
        metadata = read_exif(target)
        if metadata is not None:
            camera_hint = dict(metadata.technical_rows()).get("相机", "")
        dialog = RawDialog(self._last_raw_options, load_profiles(), camera_hint, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return None, False
        self._last_raw_options = dialog.options
        return self._last_raw_options, True

    def save_to(self, path: str | Path, *, quality: int | None = None) -> bool:
        """Save to an explicit path, reporting failures to the user."""
        if self._document.is_empty:
            return False

        target = Path(path)
        if save_format_for_path(target) is None:
            QMessageBox.warning(
                self,
                "保存失败",
                f"不支持的文件格式：\n{target}\n\n请使用 PNG、JPEG、WebP、BMP 或 TIFF。",
            )
            return False
        if not self._document.save(target, quality=quality):
            QMessageBox.warning(self, "保存失败", f"无法写入文件：\n{target}")
            return False

        self._undo_stack.setClean()
        self._document.set_modified(False)
        self._remember_directory(target)
        message = f"已保存 {target.name}"
        if self._document.exif is not None and not supports_exif_write(target):
            message += "（该格式不写入 EXIF）"
        self.statusBar().showMessage(message, 5000)
        return True

    def save(self) -> bool:
        if self._document.is_empty:
            return False
        if self._document.path is None:
            return self.save_as()
        if not can_write_in_place(self._document.path):
            # RAW containers and read-only files cannot be overwritten; send
            # the user straight to "save as" instead of failing on a warning.
            return self.save_as()
        if not self._confirm_jpeg_alpha(self._document.path):
            return False
        return self.save_to(self._document.path)

    def save_as(self) -> bool:
        if self._document.is_empty:
            return False

        if self._document.path is not None:
            source = self._document.path
            start = (
                source if save_format_for_path(source) is not None else source.with_suffix(".png")
            )
        else:
            start = self._last_directory() / "未命名.png"

        path, selected_filter = QFileDialog.getSaveFileName(
            self, "保存图片", str(start), IMAGE_SAVE_FILTER
        )
        if not path:
            return False

        target = Path(path)
        if not target.suffix:
            target = target.with_suffix(suffix_from_filter(selected_filter))
        if not self._confirm_jpeg_alpha(target):
            return False
        return self.save_to(target)

    def _confirm_jpeg_alpha(self, target: Path) -> bool:
        """Warn before flattening transparency into a JPEG."""
        if target.suffix.lower() not in {".jpg", ".jpeg"}:
            return True
        if not self._document.has_transparency:
            return True

        answer = QMessageBox.question(
            self,
            "JPEG 透明通道",
            "JPEG 不支持透明通道，透明区域会丢失。\n是否仍要保存？",
            QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Save,
        )
        return answer == QMessageBox.StandardButton.Save

    def open_image(self) -> None:
        if not self._confirm_discard():
            return

        path, _ = QFileDialog.getOpenFileName(
            self, "打开图片", str(self._last_directory()), image_open_filter()
        )
        if path:
            self._load_path_unchecked(path)

    # -- construction ----------------------------------------------------
    def _install_icon(self) -> None:
        # Prefer the multi-size ICO: Windows picks a native 16px image for the
        # title bar/taskbar instead of downscaling a single large PNG.
        icon_path = resource_path("app", "resources", "icon.ico")
        if not icon_path.is_file():
            icon_path = resource_path("app", "resources", "icon.png")
        if icon_path.is_file():
            icon = QIcon(str(icon_path))
            self.setWindowIcon(icon)
            app = QApplication.instance()
            if app is not None:
                app.setWindowIcon(icon)

    def _build_actions(self) -> None:
        registry = self._actions

        registry.create(
            "file.open",
            "打开(&O)…",
            slot=self.open_image,
            shortcut=QKeySequence.StandardKey.Open,
            status_tip="打开图片",
            icon_text="打开",
            icon="open",
        )
        registry.create(
            "file.save",
            "保存(&S)",
            slot=self.save,
            shortcut=QKeySequence.StandardKey.Save,
            status_tip="保存图片",
            icon_text="保存",
            icon="save",
        )
        registry.create(
            "file.save_as",
            "另存为(&A)…",
            slot=self.save_as,
            shortcut=QKeySequence.StandardKey.SaveAs,
            status_tip="保存到新文件",
            icon_text="另存为",
            icon="save_as",
        )
        registry.create(
            "file.exit",
            "退出(&Q)",
            slot=self.close,
            shortcut=QKeySequence.StandardKey.Quit,
            status_tip="退出程序",
        )

        undo = self._undo_stack.createUndoAction(self, "撤销")
        undo.setShortcut(QKeySequence.StandardKey.Undo)
        undo.setIconText("撤销")
        undo.setIcon(make_icon("undo"))
        undo.setToolTip("撤销  (Ctrl+Z)")
        registry.register("edit.undo", undo)

        redo = self._undo_stack.createRedoAction(self, "重做")
        redo.setShortcut(QKeySequence.StandardKey.Redo)
        redo.setIconText("重做")
        redo.setIcon(make_icon("redo"))
        redo.setToolTip("重做  (Ctrl+Y)")
        registry.register("edit.redo", redo)

        registry.create(
            "image.rotate_left",
            "向左旋转 90°",
            slot=lambda: self._apply_transform("向左旋转 90°", rotate_left),
            shortcut=QKeySequence("Ctrl+Alt+L"),
            status_tip="将图像逆时针旋转 90°",
            icon_text="左旋",
            icon="rotate_left",
        )
        registry.create(
            "image.rotate_right",
            "向右旋转 90°",
            slot=lambda: self._apply_transform("向右旋转 90°", rotate_right),
            shortcut=QKeySequence("Ctrl+Alt+R"),
            status_tip="将图像顺时针旋转 90°",
            icon_text="右旋",
            icon="rotate_right",
        )
        registry.create(
            "image.rotate_180",
            "旋转 180°",
            slot=lambda: self._apply_transform("旋转 180°", rotate_180),
            status_tip="将图像旋转半圈",
        )
        registry.create(
            "image.flip_horizontal",
            "水平镜像",
            slot=lambda: self._apply_transform("水平镜像", flip_horizontal),
            shortcut=QKeySequence("Ctrl+Alt+H"),
            status_tip="沿垂直轴镜像图像",
            icon_text="水平镜像",
            icon="flip_horizontal",
        )
        registry.create(
            "image.flip_vertical",
            "垂直镜像",
            slot=lambda: self._apply_transform("垂直镜像", flip_vertical),
            shortcut=QKeySequence("Ctrl+Alt+V"),
            status_tip="沿水平轴镜像图像",
            icon_text="垂直镜像",
            icon="flip_vertical",
        )

        registry.create(
            "image.crop.free",
            "自由裁剪(&F)",
            slot=lambda: self._begin_crop(None),
            shortcut="C",
            status_tip="拖动选择裁剪区域",
            icon_text="裁剪",
            icon="crop",
        )
        for key, label, ratio in CROP_RATIOS:
            registry.create(
                key,
                label,
                # QAction.triggered(bool) supplies the checked flag, so consume
                # it explicitly; otherwise it would overwrite the captured ratio
                # and start the crop with an aspect of 0.
                slot=lambda _checked=False, aspect=ratio: self._begin_crop(aspect),
                status_tip=f"按 {label} 比例裁剪",
            )

        registry.create(
            "image.resize",
            "调整尺寸(&R)…",
            slot=self._resize_image,
            shortcut="Ctrl+R",
            status_tip="按像素调整图像尺寸",
        )
        registry.create(
            "image.adjust",
            "色彩调整(&B)…",
            slot=self._adjust_colors,
            shortcut="Ctrl+L",
            status_tip="调整亮度、对比度、饱和度与自然饱和度",
        )
        registry.create(
            "image.grayscale",
            "灰度(&G)",
            slot=lambda: self._apply_transform("灰度", self._pipeline.to_grayscale),
            shortcut="Ctrl+G",
            status_tip="把图像转换为灰度",
        )
        registry.create(
            "image.invert",
            "反色(&I)",
            slot=lambda: self._apply_transform("反色", self._pipeline.invert_colors),
            shortcut="Ctrl+I",
            status_tip="反转图像颜色",
        )
        registry.create(
            "image.denoise.mean",
            "均值降噪",
            slot=lambda: self._apply_filter("均值降噪", self._pipeline.box_blur),
            status_tip="用 3×3 均值邻域抑制噪点",
        )
        registry.create(
            "image.denoise.gaussian",
            "高斯降噪",
            slot=lambda: self._apply_filter("高斯降噪", self._pipeline.gaussian_blur),
            status_tip="用近似高斯核抑制噪点",
        )
        registry.create(
            "image.denoise.median",
            "中值降噪",
            slot=lambda: self._apply_filter("中值降噪", self._pipeline.median_blur),
            status_tip="用 3×3 中值去除椒盐噪点",
        )
        registry.create(
            "image.equalize",
            "均衡化(&E)",
            slot=lambda: self._apply_transform("均衡化", self._pipeline.equalize),
            shortcut="Ctrl+E",
            status_tip="拉伸直方图以增强对比",
        )
        registry.create(
            "image.auto",
            "一键美化(&M)",
            slot=self._auto_enhance,
            shortcut="Ctrl+M",
            status_tip="根据直方图自动判断该往哪个方向调",
            icon_text="一键美化",
            icon="auto",
        )
        registry.create(
            "image.mosaic",
            "打码遮挡(&K)",
            slot=self._begin_mosaic,
            shortcut="M",
            status_tip="框选一块区域，把里面的号码、门牌糊掉",
            icon_text="打码",
            icon="mosaic",
        )
        registry.create(
            "image.text",
            "添加文字(&T)…",
            slot=self._add_text,
            shortcut="T",
            status_tip="在画布上拖动、缩放和旋转文字框",
        )
        registry.create(
            "image.face_auto",
            "自动识别人脸",
            slot=self._begin_face_auto,
            status_tip="检测画面中的人脸，可单选或多选后裁切",
            icon="face",
        )
        registry.create(
            "image.face_manual",
            "手动框选人脸",
            slot=self._begin_face_manual,
            status_tip="自己框出一张脸，交给程序裁切",
            icon="face",
        )
        registry.create(
            "image.cutout_auto",
            "自动抠图",
            slot=self._begin_cutout_auto,
            shortcut="Q",
            status_tip="自动找出主要物体并抠出前景",
            icon_text="抠图",
            icon="cutout",
        )
        registry.create(
            "image.cutout_manual",
            "手动框选抠图",
            slot=self._begin_cutout_manual,
            status_tip="框出主体范围再自动分离前景",
            icon="cutout",
        )
        registry.create(
            "image.exif",
            "EXIF 信息(&X)…",
            slot=self._edit_exif,
            shortcut=QKeySequence("Ctrl+Shift+E"),
            status_tip="查看相机信息，编辑描述、作者、版权与 GPS",
        )
        registry.create(
            "image.phash",
            "相似图检测(&P)…",
            slot=self._open_phash,
            shortcut=QKeySequence("Ctrl+Alt+P"),
            status_tip="比较两张图片的感知哈希，或扫描文件夹查找相似图",
        )
        registry.create(
            "file.export_size",
            "导出为指定大小(&E)…",
            slot=self._export_sized,
            status_tip="压缩到能发出去的文件大小",
        )
        registry.create(
            "file.compress",
            "压缩导出(&C)…",
            slot=self._compress_export,
            status_tip="按格式参数重新压缩并导出副本",
        )

        registry.create(
            "view.zoom_in",
            "放大",
            slot=self._zoom_in,
            shortcut=QKeySequence.StandardKey.ZoomIn,
            status_tip="放大画布",
            icon_text="放大",
            icon="zoom_in",
        )
        registry.create(
            "view.zoom_out",
            "缩小",
            slot=self._zoom_out,
            shortcut=QKeySequence.StandardKey.ZoomOut,
            status_tip="缩小画布",
            icon_text="缩小",
            icon="zoom_out",
        )
        registry.create(
            "view.actual_size",
            "实际大小",
            slot=self._actual_size,
            shortcut=QKeySequence("Ctrl+1"),
            status_tip="按 100% 显示",
            icon="actual",
        )
        registry.create(
            "view.fit",
            "适应窗口",
            slot=self._fit_to_window,
            shortcut=QKeySequence("Ctrl+0"),
            status_tip="缩放以适合窗口",
            icon_text="适应",
            icon="fit",
        )
        histogram = registry.create(
            "view.histogram",
            "直方图(&H)",
            shortcut="Ctrl+H",
            status_tip="在右上角显示 RGB 直方图",
            checkable=True,
        )
        # "toggled" so a restored or programmatic setChecked() also updates the
        # overlay; "triggered" would only fire on real user clicks.
        histogram.toggled.connect(self._toggle_histogram)

        gpu = registry.create(
            "view.opengl",
            "硬件加速显示 (OpenGL)",
            status_tip="用 GPU 合成画布；驱动不支持时自动回退软件渲染",
            checkable=True,
        )
        gpu.toggled.connect(self._toggle_gpu_view)

        registry.create(
            "help.about",
            "关于 Image Edit",
            slot=self._show_about,
            status_tip="关于本程序",
        )

    def _build_menus(self) -> None:
        registry = self._actions
        menubar = self.menuBar()

        registry.create_menu("file", "文件(&F)", menubar)
        registry.add("file", "file.open")
        registry.add("file", "file.save", "file.save_as")
        registry.add("file", "file.export_size", "file.compress")
        registry.add_separator("file")
        registry.add("file", "file.exit")

        registry.create_menu("edit", "编辑(&E)", menubar)
        registry.add("edit", "edit.undo", "edit.redo")

        image_menu = registry.create_menu("image", "图像(&I)", menubar)
        registry.create_submenu("image.rotate", "旋转", image_menu)
        registry.add("image.rotate", "image.rotate_left", "image.rotate_right", "image.rotate_180")
        registry.create_submenu("image.mirror", "镜像", image_menu)
        registry.add("image.mirror", "image.flip_horizontal", "image.flip_vertical")

        registry.create_submenu("image.crop", "裁剪", image_menu)
        registry.add("image.crop", "image.crop.free")
        registry.add_separator("image.crop")
        registry.add("image.crop", *(key for key, _, _ in CROP_RATIOS))

        registry.add_separator("image")
        registry.add("image", "image.resize", "image.adjust")
        registry.add_separator("image")
        registry.add("image", "image.grayscale", "image.invert")
        registry.add_separator("image")
        registry.create_submenu("image.denoise", "降噪", image_menu)
        registry.add(
            "image.denoise",
            "image.denoise.mean",
            "image.denoise.gaussian",
            "image.denoise.median",
        )
        registry.add("image", "image.equalize")
        registry.add_separator("image")
        registry.add("image", "image.auto")
        registry.add_separator("image")
        # Face and cut-out live directly in the menu: they are the headline
        # features, not a hidden submenu.
        registry.add(
            "image",
            "image.face_auto",
            "image.face_manual",
        )
        registry.add_separator("image")
        registry.add(
            "image",
            "image.cutout_auto",
            "image.cutout_manual",
        )
        registry.add_separator("image")
        registry.add("image", "image.mosaic", "image.text", "image.exif")
        registry.add_separator("image")
        registry.add("image", "image.phash")

        registry.create_menu("view", "视图(&V)", menubar)
        registry.add("view", "view.zoom_in", "view.zoom_out")
        registry.add_separator("view")
        registry.add("view", "view.actual_size", "view.fit")
        registry.add_separator("view")
        registry.add("view", "view.histogram")
        registry.add_separator("view")
        registry.add("view", "view.opengl")

        registry.create_menu("help", "帮助(&H)", menubar)
        registry.add("help", "help.about")

    def _build_toolbar(self) -> None:
        toolbar = QToolBar("主工具栏", self)
        toolbar.setObjectName("main_toolbar")
        toolbar.setMovable(False)
        toolbar.setFloatable(False)
        toolbar.setIconSize(QSize(22, 22))
        toolbar.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
        toolbar.setContextMenuPolicy(Qt.ContextMenuPolicy.PreventContextMenu)

        self._actions.add_to_toolbar(toolbar, "file.open", "file.save")
        toolbar.addSeparator()
        self._actions.add_to_toolbar(toolbar, "edit.undo", "edit.redo")
        toolbar.addSeparator()
        self._actions.add_to_toolbar(
            toolbar,
            "image.rotate_left",
            "image.rotate_right",
            "image.flip_horizontal",
            "image.flip_vertical",
        )
        self._add_crop_button(toolbar)
        self._actions.add_to_toolbar(toolbar, "image.auto", "image.mosaic")
        toolbar.addSeparator()
        self._actions.add_to_toolbar(toolbar, "view.zoom_out", "view.zoom_in", "view.fit")
        self.addToolBar(toolbar)

    def _add_crop_button(self, toolbar: QToolBar) -> None:
        """A free-crop button plus a separate ratio menu button.

        Qt's MenuButtonPopup squeezes the icon and menu indicator into one
        native control, which clipped the crop glyph at this toolbar size.
        Two adjacent buttons keep both hit areas clear.
        """
        self._actions.add_to_toolbar(toolbar, "image.crop.free")

        menu = QMenu(self)
        menu.addAction(self._actions.action("image.crop.free"))
        menu.addSeparator()
        for key, _, _ in CROP_RATIOS:
            menu.addAction(self._actions.action(key))

        button = QToolButton(toolbar)
        button.setObjectName("crop_menu_button")
        button.setIcon(make_icon("chevron_down"))
        button.setIconSize(QSize(12, 12))
        button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
        button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        button.setMenu(menu)
        button.setFixedSize(22, 32)
        button.setToolTip("选择常用裁剪比例")
        toolbar.addWidget(button)
        self._crop_menu_button = button

    def _build_status_bar(self) -> None:
        self._cursor_label = QLabel("")
        self._cursor_label.setObjectName("status_cursor")
        self._cursor_label.setMinimumWidth(110)
        self._size_label = QLabel("")
        self._size_label.setObjectName("status_size")
        self._size_label.setMinimumWidth(90)
        self._zoom_label = QLabel("")
        self._zoom_label.setObjectName("status_zoom")
        self._zoom_label.setMinimumWidth(92)
        self._zoom_label.setVisible(False)

        bar = self.statusBar()
        bar.setSizeGripEnabled(False)
        bar.setContentsMargins(6, 0, 6, 0)
        bar.addPermanentWidget(self._cursor_label)
        bar.addPermanentWidget(self._size_label)
        bar.addPermanentWidget(self._zoom_label)

    def _connect_signals(self) -> None:
        self._document.imageChanged.connect(self._on_image_changed)
        self._document.pathChanged.connect(self._update_title)
        self._document.modifiedChanged.connect(self._update_title)
        self._undo_stack.cleanChanged.connect(self._on_clean_changed)
        self._canvas.zoomChanged.connect(self._on_zoom_changed)
        self._canvas.cursorPositionChanged.connect(self._on_cursor_changed)
        self._canvas.openRequested.connect(self.open_image)
        self._canvas.cropAccepted.connect(self._on_crop_accepted)
        self._canvas.cropCancelled.connect(self._on_crop_cancelled)
        self._canvas.textChanged.connect(self._on_text_moved)
        self._canvas.textAccepted.connect(self._on_text_accepted)
        self._canvas.textCancelled.connect(self._on_text_cancelled)
        self._canvas.textEditRequested.connect(self._focus_text_editor)
        self._canvas.recognitionAccepted.connect(self._on_recognition_accepted)
        self._canvas.recognitionCancelled.connect(self._on_recognition_cancelled)
        self._canvas.recognitionSeedPicked.connect(self._on_recognition_seed)
        self._canvas.recognitionBoxDrawn.connect(self._on_recognition_box)

    # -- signal handlers -------------------------------------------------
    def _on_image_changed(self) -> None:
        # A live adjustment refers to the previous pixels; drop it rather than
        # keep previewing against a document that moved underneath it. The same
        # goes for a text frame anchored to the old picture.
        self._cancel_adjust_dialog()
        self._cancel_text_session()
        self._cancel_recognition_session()
        self._canvas.set_image(self._document.image, reset_view=False)
        self._update_document_labels()
        self._update_action_states()
        self._update_title()

    def _on_clean_changed(self, clean: bool) -> None:
        self._document.set_modified(not clean)

    def _on_zoom_changed(self, percent: float) -> None:
        self._zoom_label.setVisible(percent > 0)
        self._zoom_label.setText(f"缩放 {percent:.0f}%" if percent > 0 else "")

    def _on_cursor_changed(self, position) -> None:
        if position is None:
            self._cursor_label.setText("")
            return
        self._cursor_label.setText(f"x {int(position.x())}, y {int(position.y())}")

    # -- view actions ----------------------------------------------------
    def _zoom_in(self) -> None:
        self._canvas.zoom_in()

    def _zoom_out(self) -> None:
        self._canvas.zoom_out()

    def _actual_size(self) -> None:
        self._canvas.actual_size()

    def _fit_to_window(self) -> None:
        self._canvas.fit_to_window()

    # -- image actions ---------------------------------------------------
    def _apply_transform(self, text: str, operation: Callable[[QImage], QImage]) -> None:
        if self.apply_operation(text, operation) is not None:
            self.statusBar().showMessage(f"{text}完成", 2500)

    def _apply_filter(self, text: str, operation: Callable[[QImage], QImage]) -> None:
        """Run a heavier filter, keeping the wait cursor up while it works."""
        if self._document.is_empty:
            self.statusBar().showMessage("请先打开一张图片", 3000)
            return
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            self._apply_transform(text, operation)
        finally:
            QApplication.restoreOverrideCursor()

    def _begin_crop(self, aspect_ratio: float | None) -> None:
        self._start_selection("crop", aspect_ratio, "拖动裁剪框，按 Enter 应用，Esc 取消")

    def _begin_mosaic(self) -> None:
        self._start_selection(
            "mosaic",
            None,
            "在图片上拖动框选要遮住的区域，按 Enter 打码，Esc 取消",
            initial=QRectF(),
            accept_label="应用打码",
        )

    def _start_selection(
        self,
        purpose: str,
        aspect_ratio: float | None,
        message: str,
        *,
        initial: QRectF | None = None,
        accept_label: str | None = None,
    ) -> None:
        """Reuse the crop overlay for any tool that only needs a rectangle."""
        if self._document.is_empty:
            self.statusBar().showMessage("请先打开一张图片", 3000)
            return
        self._crop_purpose = purpose
        self._canvas.begin_crop(aspect_ratio, initial=initial, accept_label=accept_label)
        self.statusBar().showMessage(message, 6000)

    def _on_crop_accepted(self, rect: QRect) -> None:
        purpose, self._crop_purpose = self._crop_purpose, "crop"
        if purpose == "mosaic":
            self._apply_mosaic(rect)
            return

        image = self._document.image
        target = rect.normalized().intersected(image.rect())
        if target.isEmpty():
            self.statusBar().showMessage("裁剪区域无效", 3000)
            return
        if target == image.rect():
            self.statusBar().showMessage("裁剪区域与图像相同，未做修改", 3000)
            return
        if self.apply_operation("裁剪", lambda source: crop_image(source, target)) is not None:
            self.statusBar().showMessage(
                f"已裁剪为 {target.width()} × {target.height()}",
                4000,
            )

    def _apply_mosaic(self, rect: QRect) -> None:
        target = rect.normalized().intersected(self._document.image.rect())
        if target.isEmpty():
            self.statusBar().showMessage("打码区域无效", 3000)
            return
        command = self.apply_operation(
            "打码", lambda source: self._pipeline.pixelate_region(source, target)
        )
        if command is not None:
            self.statusBar().showMessage(
                f"已遮住 {target.width()} × {target.height()} 的区域",
                4000,
            )

    def _on_crop_cancelled(self) -> None:
        self._crop_purpose = "crop"
        self.statusBar().showMessage("已取消", 2500)

    def _auto_enhance(self) -> None:
        if self._document.is_empty:
            self.statusBar().showMessage("请先打开一张图片", 3000)
            return

        advice = suggest_adjustment(self._document.image)
        if advice.is_empty:
            self.statusBar().showMessage("；".join(advice.notes), 6000)
            return
        enhance = self._pipeline.auto_enhance
        if self.apply_operation("一键美化", enhance) is not None:
            self.statusBar().showMessage("；".join(advice.notes), 8000)

    def _edit_exif(self) -> None:
        if self._document.is_empty:
            self.statusBar().showMessage("请先打开一张图片", 3000)
            return

        dialog = ExifDialog(self._document.exif, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        command = apply_exif(self._document, self._undo_stack, dialog.metadata)
        if command is None:
            self.statusBar().showMessage("EXIF 没有变化", 3000)
            return
        self.statusBar().showMessage("EXIF 已更新，保存图片后写入文件", 5000)

    def _open_phash(self) -> None:
        """Compare two images, or scan a folder, by perceptual hash."""
        PhashDialog(self).exec()

    def _add_text(self) -> None:
        if self._document.is_empty:
            self.statusBar().showMessage("请先打开一张图片", 3000)
            return
        if self._text_dialog is not None:
            self._text_dialog.focus_text()
            return

        self._cancel_adjust_dialog()
        box = default_text_box(self._document.image)
        self._canvas.begin_text(box)

        dialog = TextToolDialog(box, self)
        dialog.setModal(False)
        dialog.changed.connect(self._on_text_controls_changed)
        dialog.accepted.connect(self._apply_text_session)
        dialog.rejected.connect(self._cancel_text_session)
        self._text_dialog = dialog
        dialog.show()
        dialog.focus_text(select_all=True)
        self.statusBar().showMessage(
            "拖动文字框移动，四角缩放，上方圆点旋转；Enter 应用，Esc 取消", 8000
        )

    def _on_text_controls_changed(self, box: TextBox) -> None:
        self._canvas.set_text_box(box)

    def _on_text_moved(self, box: TextBox) -> None:
        if self._text_dialog is not None:
            self._text_dialog.sync_box(box)

    def _focus_text_editor(self) -> None:
        if self._text_dialog is not None:
            self._text_dialog.focus_text()

    def _on_text_accepted(self, box: TextBox) -> None:
        self._finish_text_session(accept=True, box=box)

    def _on_text_cancelled(self) -> None:
        self._finish_text_session(accept=False)

    def _apply_text_session(self) -> None:
        self._finish_text_session(accept=True, box=self._canvas.text_box())

    def _cancel_text_session(self) -> None:
        if self._text_dialog is None and not self._canvas.is_editing_text:
            return
        self._finish_text_session(accept=False)

    def _finish_text_session(self, *, accept: bool, box: TextBox | None = None) -> None:
        dialog = self._text_dialog
        if dialog is None and not self._canvas.is_editing_text:
            return
        self._text_dialog = None
        if box is None and self._canvas.is_editing_text:
            box = self._canvas.text_box()
        self._canvas.end_text()
        if dialog is not None:
            dialog.blockSignals(True)
            dialog.hide()
            dialog.deleteLater()
        if not accept or box is None:
            return
        text = box.text.strip()
        if not text:
            self.statusBar().showMessage("请先输入文字", 3000)
            return
        if self.apply_operation("添加文字", lambda source: draw_text_box(source, box)) is not None:
            self.statusBar().showMessage(f"已加上「{text.splitlines()[0]}」", 5000)

    def _export_sized(self) -> None:
        if self._document.is_empty:
            self.statusBar().showMessage("请先打开一张图片", 3000)
            return

        dialog = ExportDialog(self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return

        target = dialog.target_bytes
        quality = quality_for_target(self._document.image, target)
        if quality is None:
            QMessageBox.information(
                self,
                "压不到这么小",
                "即使把画质降到最低也超过目标大小。\n请先用「调整尺寸」缩小画面再导出。",
            )
            return

        stem = self._document.path.stem if self._document.path else "未命名"
        start = self._last_directory() / f"{stem}.jpg"
        path, _ = QFileDialog.getSaveFileName(self, "导出 JPEG", str(start), JPEG_EXPORT_FILTER)
        if not path:
            return

        destination = Path(path)
        if destination.suffix.lower() not in {".jpg", ".jpeg"}:
            destination = destination.with_suffix(".jpg")
        if self.save_to(destination, quality=quality):
            self.statusBar().showMessage(
                f"已按质量 {quality} 导出（目标 {target // 1024} KB）", 5000
            )

    def _compress_export(self) -> None:
        if self._document.is_empty:
            self.statusBar().showMessage("请先打开一张图片", 3000)
            return

        original_size = 0
        if self._document.path is not None:
            try:
                original_size = self._document.path.stat().st_size
            except OSError:
                original_size = 0

        dialog = CompressDialog(self._document.image, original_size, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return

        encoder = dialog.current_encoder()
        mode = dialog.current_mode()
        if encoder is None or not mode:
            return
        params = dialog.current_params()

        stem = self._document.path.stem if self._document.path else "未命名"
        start = self._last_directory() / f"{stem}_压缩{encoder.suffix}"
        path, _ = QFileDialog.getSaveFileName(self, "压缩导出", str(start), format_filter(encoder))
        if not path:
            return

        target = Path(path)
        if target.suffix.lower() != encoder.suffix:
            target = target.with_suffix(encoder.suffix)

        error = ""
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            data = encode_image(self._document.image, encoder, mode, params)
            write_bytes_atomically(target, data)
        except Exception as exc:  # encoder and filesystem errors share one dialog
            error = str(exc)
        finally:
            QApplication.restoreOverrideCursor()
        if error:
            QMessageBox.warning(self, "压缩失败", f"无法写入文件：\n{target}\n\n{error}")
            return

        if dialog.keep_exif() and self._document.exif is not None and supports_exif_write(target):
            embed_exif(target, self._document.exif)

        size = target.stat().st_size
        message = f"已导出 {target.name}（{format_size(size)}"
        if original_size > 0:
            difference = original_size - size
            if difference >= 0:
                message += f"，节省 {format_size(difference)}"
            else:
                message += f"，比原文件大 {format_size(-difference)}"
        message += "）"
        self.statusBar().showMessage(message, 6000)

    def _resize_image(self) -> None:
        if self._document.is_empty:
            self.statusBar().showMessage("请先打开一张图片", 3000)
            return

        current = self._document.image.size()
        dialog = ResizeDialog(current, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return

        target = dialog.target_size
        if target == current:
            self.statusBar().showMessage("尺寸未变化", 3000)
            return

        command = self.apply_operation(
            f"调整尺寸 {target.width()}×{target.height()}",
            lambda source: resize_image(source, target.width(), target.height()),
        )
        if command is not None:
            # A larger canvas no longer fits the old camera, so re-fit once.
            self._canvas.fit_to_window()
            self.statusBar().showMessage(
                f"已调整为 {target.width()} × {target.height()}",
                4000,
            )

    def _adjust_colors(self) -> None:
        """Open the colour dialog, previewing every slider move on the canvas.

        The dialog is modeless on purpose: zooming and panning keep working
        while the sliders are live, which is what makes judging saturation at
        different magnifications practical. Previews render on a downscaled copy
        (coarse while dragging, finer once the sliders settle) and are painted
        back at document size through the pixmap's device pixel ratio, so the
        camera never moves and the image never jumps.
        """
        if self._document.is_empty:
            self.statusBar().showMessage("请先打开一张图片", 3000)
            return
        if self._adjust_dialog is not None:
            self._adjust_dialog.raise_()
            self._adjust_dialog.activateWindow()
            return

        dialog = AdjustDialog(self)
        dialog.setModal(False)
        dialog.valuesChanged.connect(self._on_adjust_changed)
        dialog.accepted.connect(lambda: self._finish_adjust(accepted=True))
        dialog.rejected.connect(lambda: self._finish_adjust(accepted=False))
        self._adjust_dialog = dialog
        self._adjust_values = (0, 0, 0, 0)
        self._preview_cache.clear()
        dialog.show()

    def _finish_adjust(self, *, accepted: bool) -> None:
        dialog = self._adjust_dialog
        self._adjust_dialog = None
        values = dialog.values if dialog is not None else (0, 0, 0, 0)
        if dialog is not None:
            dialog.deleteLater()

        self._preview_timer.stop()
        self._refine_timer.stop()
        self._preview_cache.clear()
        self._canvas.set_image(self._document.image, reset_view=False)
        if accepted:
            self._apply_color_values(values)

    def _apply_color_values(self, values: tuple[int, int, int, int]) -> None:
        """Commit the dialog's four sliders as a single undoable step."""
        if not any(values):
            self.statusBar().showMessage("未做任何调整", 3000)
            return
        self._apply_transform(
            "亮度/对比度/饱和度",
            lambda source: self._pipeline.adjust_colors(source, *values),
        )

    def _on_adjust_changed(
        self, brightness: int, contrast: int, saturation: int, vibrance: int
    ) -> None:
        if self._adjust_dialog is None:
            return
        self._adjust_values = (brightness, contrast, saturation, vibrance)
        # Coarse pass immediately, fine pass once the sliders stop moving: the
        # drag stays fluid and the picture sharpens a moment after release.
        self._preview_timer.start()
        self._refine_timer.start()

    def _render_preview(self, quality: str) -> None:
        if self._adjust_dialog is None:
            return
        values = self._adjust_values
        if not any(values):
            self._canvas.set_image(self._document.image, reset_view=False)
            return
        if self._preview_cache.get("state") == (quality, values):
            return

        source = self._preview_source(quality)
        result = self._pipeline.adjust_colors(source, *values)
        self._preview_cache["state"] = (quality, values)
        # The canvas derives the pixel ratio from the document size, so the
        # preview can never change the zoom or the logical picture size.
        self._canvas.set_image(
            result,
            reset_view=False,
            document_size=self._document.image.size(),
        )

    def _preview_source(self, quality: str) -> QImage:
        """A copy of the document scaled down for ``quality``.

        High-depth documents stay 16-bit so the GPU preview shader runs on the
        same precision as the final commit.
        """
        document = self._document.image
        longest = max(document.width(), document.height())
        target = PREVIEW_COARSE if quality == "coarse" else self._fine_preview_longest()
        target = min(target, longest)
        if target >= longest:
            return document

        cached = self._preview_cache.get(quality)
        if cached is not None and cached[0] == target:
            return cached[1]

        scale = target / longest
        width = max(1, round(document.width() * scale))
        height = max(1, round(document.height() * scale))
        if depth.is_deep(document):
            preview = resize_image(document, width, height)
        else:
            preview = document.scaled(
                width,
                height,
                Qt.AspectRatioMode.IgnoreAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        self._preview_cache[quality] = (target, preview)
        return preview

    def _fine_preview_longest(self) -> int:
        """Sharpen the still preview enough for the current zoom level."""
        viewport = self._canvas.viewport().size()
        zoom = max(1.0, self._canvas.zoom_factor)
        visible = max(viewport.width(), viewport.height()) * zoom
        return min(PREVIEW_FINE_MAX, max(PREVIEW_FINE, round(visible * 2.0)))

    def _toggle_histogram(self, checked: bool) -> None:
        self._canvas.set_histogram_visible(checked)
        if checked and not self._document.is_empty:
            self._canvas.update_histogram(self._document.image)

    def _toggle_gpu_view(self, checked: bool) -> None:
        """Switch the canvas viewport and the compute pipeline together."""
        if not checked:
            self._canvas.set_gpu_viewport(False)
            self._pipeline.set_gpu_enabled(False)
            self._settings.setValue("view/opengl", False)
            self.statusBar().showMessage("已恢复软件渲染", 4000)
            return

        view_ready = self._canvas.set_gpu_viewport(True)
        pipeline_ready = self._pipeline.set_gpu_enabled(True)
        if view_ready and pipeline_ready:
            self._settings.setValue("view/opengl", True)
            self.statusBar().showMessage(f"已启用硬件加速 ({self._acceleration_name()})", 4000)
            return

        # Keep both halves consistent: a half-enabled mode is worse than none.
        if view_ready:
            self._canvas.set_gpu_viewport(False)
        self._pipeline.set_gpu_enabled(False)
        action = self._actions.action("view.opengl")
        action.blockSignals(True)
        action.setChecked(False)
        action.blockSignals(False)
        self._settings.setValue("view/opengl", False)
        self.statusBar().showMessage("当前环境不支持 OpenGL，已保持软件渲染", 5000)

    def _acceleration_name(self) -> str:
        return "OpenGL" if self._pipeline.gpu_active else "软件渲染"

    def _show_about(self) -> None:
        QMessageBox.about(
            self,
            "关于 Image Edit",
            f"<h3>Image Edit {__version__}</h3>"
            "<p>基于 PySide6 的桌面图片编辑器。</p>"
            "<p>打开一张照片，剩下的可以交给「一键美化」："
            "它读直方图，再告诉你调了什么。</p>"
            "<p>另外支持裁剪、旋转镜像、降噪、打码遮挡、加一行文字，"
            "以及压缩到指定大小再发出去。</p>",
        )

    # -- window state ----------------------------------------------------
    def _update_title(self) -> None:
        if self._document.is_empty:
            self.setWindowTitle("Image Edit")
            return
        marker = " *" if self._document.is_modified else ""
        self.setWindowTitle(f"{self._document.display_name}{marker} - Image Edit")

    def _update_document_labels(self) -> None:
        if not self._document.is_empty:
            image = self._document.image
            self._size_label.setText(
                f"{image.width()} × {image.height()} · {depth.bit_depth(image)} 位"
            )

    def _update_action_states(self) -> None:
        has_image = not self._document.is_empty
        for key in (
            "file.save",
            "file.save_as",
            "file.export_size",
            "file.compress",
            "image.rotate_left",
            "image.rotate_right",
            "image.rotate_180",
            "image.flip_horizontal",
            "image.flip_vertical",
            "image.crop.free",
            *[key for key, _, _ in CROP_RATIOS],
            "image.resize",
            "image.adjust",
            "image.grayscale",
            "image.invert",
            "image.denoise.mean",
            "image.denoise.gaussian",
            "image.denoise.median",
            "image.equalize",
            "image.auto",
            "image.mosaic",
            "image.text",
            "image.exif",
            "image.face_auto",
            "image.face_manual",
            "image.cutout_auto",
            "image.cutout_manual",
            "view.zoom_in",
            "view.zoom_out",
            "view.actual_size",
            "view.fit",
            "view.histogram",
        ):
            self._actions.action(key).setEnabled(has_image)
        if self._crop_menu_button is not None:
            self._crop_menu_button.setEnabled(has_image)

    def _restore_window_state(self) -> None:
        geometry = self._settings.value("window/geometry", QByteArray())
        if not (isinstance(geometry, QByteArray) and self.restoreGeometry(geometry)):
            self.resize(1100, 720)

        state = self._settings.value("window/state", QByteArray())
        if isinstance(state, QByteArray) and not state.isEmpty():
            self.restoreState(state)

        if self._settings.value("view/histogram", False, type=bool):
            self._actions.action("view.histogram").setChecked(True)

        if self._settings.value("view/opengl", True, type=bool):
            # Hardware acceleration is the default; unsupported environments
            # simply fall back and leave the action unchecked.
            self._actions.action("view.opengl").setChecked(True)

    def _save_window_state(self) -> None:
        self._settings.setValue("window/geometry", self.saveGeometry())
        self._settings.setValue("window/state", self.saveState())
        self._settings.setValue(
            "view/histogram",
            self._actions.action("view.histogram").isChecked(),
        )
        self._settings.setValue(
            "view/opengl",
            self._actions.action("view.opengl").isChecked(),
        )
        self._settings.sync()

    def _last_directory(self) -> Path:
        raw = self._settings.value("files/last_directory", "", type=str)
        directory = Path(raw) if raw else Path.home()
        return directory if directory.is_dir() else Path.home()

    def _remember_directory(self, path: Path) -> None:
        self._settings.setValue("files/last_directory", str(path.parent))

    # -- closing and drag/drop -------------------------------------------
    def _confirm_discard(self) -> bool:
        if not self._document.is_modified:
            return True

        answer = QMessageBox.question(
            self,
            "未保存的更改",
            f"“{self._document.display_name}”有未保存的更改，是否保存？",
            QMessageBox.StandardButton.Save
            | QMessageBox.StandardButton.Discard
            | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Save,
        )
        if answer == QMessageBox.StandardButton.Save:
            return self.save()
        return answer == QMessageBox.StandardButton.Discard

    def showEvent(self, event) -> None:
        if not self._titlebar_themed:
            self._titlebar_themed = True
            enable_dark_title_bar(self)
        super().showEvent(event)

    def _cancel_adjust_dialog(self) -> None:
        """Drop a live colour adjustment without committing it."""
        if self._adjust_dialog is not None:
            self._adjust_dialog.reject()

    def closeEvent(self, event: QCloseEvent) -> None:
        if not self._confirm_discard():
            event.ignore()
            return
        self._cancel_adjust_dialog()
        self._cancel_text_session()
        self._cancel_recognition_session()
        self._save_window_state()
        super().closeEvent(event)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if self._dropped_path(event) is not None:
            self._canvas.set_drop_active(True)
            event.acceptProposedAction()
        else:
            self._canvas.set_drop_active(False)
            event.ignore()

    def dragLeaveEvent(self, event) -> None:
        self._canvas.set_drop_active(False)
        super().dragLeaveEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:
        self._canvas.set_drop_active(False)
        path = self._dropped_path(event)
        if path is None or not self._confirm_discard():
            event.ignore()
            return
        self._load_path_unchecked(path)
        event.acceptProposedAction()

    @staticmethod
    def _dropped_path(event: QDragEnterEvent | QDropEvent) -> Path | None:
        mime = event.mimeData()
        if not mime.hasUrls():
            return None
        for url in mime.urls():
            if url.isLocalFile():
                path = Path(url.toLocalFile())
                if is_supported_image(path):
                    return path
        return None
