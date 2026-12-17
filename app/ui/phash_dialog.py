"""Perceptual-hash dialog: compare images, scan a folder, or locate similar regions."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QPointF, QRect, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QPushButton,
    QScrollArea,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from app.core.phash import (
    Block,
    BlockMatch,
    best_distances,
    best_orientation_distance,
    block_hashes,
    filter_consistent_matches,
    match_blocks,
    near_duplicate_groups,
    phash,
    suggest_threshold,
)
from app.core.similarity import FeatureMatch, match_images
from app.core.similarity import available as orb_available
from app.utils.files import image_open_filter

THRESHOLD = 10  # bits; at or below this counts as the same image
EXTENSIONS = {".png", ".jpg", ".jpeg", ".bmp", ".webp", ".tif", ".tiff", ".gif", ".ico"}
_HINT_STYLE = "color: #96a0b3; font-size: 11px;"
_PREVIEW_HEIGHT = 280
_PREVIEW_GAP = 24
_PREVIEW_MARGIN = 10
_PREVIEW_MAX_WIDTH = 760
_MAX_BOXES = 48


class PhashDialog(QDialog):
    """Three tools: pair comparison, folder de-duplication and region locating."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("相似图检测")
        self.setMinimumWidth(560)

        self._path_a = QLineEdit(self)
        self._path_b = QLineEdit(self)
        self._compare_result = QLabel("选择两张图片后点击「比较」。", self)
        self._compare_result.setWordWrap(True)

        compare_tab = QWidget(self)
        compare_layout = QVBoxLayout(compare_tab)
        compare_layout.addWidget(self._file_row("图片 A", self._path_a, self._pick_a))
        compare_layout.addWidget(self._file_row("图片 B", self._path_b, self._pick_b))
        compare_button = QPushButton("比较", compare_tab)
        compare_button.clicked.connect(self._compare)
        compare_layout.addWidget(compare_button)
        compare_layout.addWidget(self._compare_result)
        hint = QLabel(
            "使用 64 位 DCT 感知哈希：重编码、缩放、轻微亮度变化后哈希基本不变；"
            f"汉明距离 ≤ {THRESHOLD} 视为同一张图。",
            compare_tab,
        )
        hint.setWordWrap(True)
        hint.setStyleSheet(_HINT_STYLE)
        compare_layout.addWidget(hint)

        self._folder = QLineEdit(self)
        self._groups = QListWidget(self)
        self._scan_summary = QLabel("选择一个文件夹后点击「扫描」。", self)
        self._scan_summary.setWordWrap(True)

        scan_tab = QWidget(self)
        scan_layout = QVBoxLayout(scan_tab)
        scan_layout.addWidget(self._file_row("文件夹", self._folder, self._pick_folder))
        scan_button = QPushButton("扫描", scan_tab)
        scan_button.clicked.connect(self._scan)
        scan_layout.addWidget(scan_button)
        scan_layout.addWidget(self._scan_summary)
        scan_layout.addWidget(self._groups, 1)

        self._region_a = QLineEdit(self)
        self._region_b = QLineEdit(self)
        self._grid = QComboBox(self)
        for label, value in (("4 × 4", 4), ("8 × 8", 8), ("16 × 16", 16)):
            self._grid.addItem(label, value)
        self._grid.setCurrentIndex(1)
        self._threshold = QComboBox(self)
        for label, value in (
            ("自动（推荐）", -1),
            ("严格（≤4 位）", 4),
            ("标准（≤10 位）", 10),
            ("宽松（≤16 位）", 16),
        ):
            self._threshold.addItem(label, value)
        self._threshold.setCurrentIndex(0)
        self._threshold.setToolTip(
            "指纹是 64 位，这里限制允许不同的位数：越小越严格，" "越大越容易把不同区域也算作相似。"
        )
        self._region_images: tuple[QImage, QImage] | None = None
        self._region_blocks: tuple[list[Block], list[Block]] | None = None
        self._region_key: tuple[str, str, int] | None = None
        self._preview = QLabel("选择两张图片后点击「定位相似区域」。", self)
        self._region_result = QLabel("", self)
        self._region_result.setWordWrap(True)

        region_tab = QWidget(self)
        region_layout = QVBoxLayout(region_tab)
        region_layout.addWidget(self._file_row("图片 A", self._region_a, self._pick_region_a))
        region_layout.addWidget(self._file_row("图片 B", self._region_b, self._pick_region_b))
        controls = QHBoxLayout()
        controls.addWidget(QLabel("网格", region_tab))
        controls.addWidget(self._grid)
        controls.addWidget(QLabel("阈值", region_tab))
        controls.addWidget(self._threshold)
        locate_button = QPushButton("定位相似区域", region_tab)
        locate_button.clicked.connect(self._locate)
        controls.addWidget(locate_button)
        controls.addStretch(1)
        region_layout.addLayout(controls)
        region_legend = QLabel("绿框（半透明） = 两张图里互相匹配的图块", region_tab)
        region_legend.setStyleSheet(_HINT_STYLE)
        region_layout.addWidget(region_legend)
        region_layout.addWidget(self._preview_area(self._preview))
        region_layout.addWidget(self._region_result)
        region_hint = QLabel(
            "把图切成小块分别做感知哈希，绿框标出互相匹配的块；"
            "「自动」按距离分布找分界，「严格」少而准，「宽松」多而杂。"
            "改变档位会实时重算匹配数。",
            region_tab,
        )
        region_hint.setWordWrap(True)
        region_hint.setStyleSheet(_HINT_STYLE)
        region_layout.addWidget(region_hint)

        self._grid.currentIndexChanged.connect(self._on_region_option_changed)
        self._threshold.currentIndexChanged.connect(self._on_region_option_changed)

        self._feature_a = QLineEdit(self)
        self._feature_b = QLineEdit(self)
        self._feature_preview = QLabel("选择两张图片后点击「特征匹配」。", self)
        self._feature_result = QLabel("", self)
        self._feature_result.setWordWrap(True)

        feature_tab = QWidget(self)
        feature_layout = QVBoxLayout(feature_tab)
        feature_layout.addWidget(self._file_row("图片 A", self._feature_a, self._pick_feature_a))
        feature_layout.addWidget(self._file_row("图片 B", self._feature_b, self._pick_feature_b))
        match_button = QPushButton("特征匹配", feature_tab)
        match_button.clicked.connect(self._match_features)
        feature_layout.addWidget(match_button)
        feature_legend = QLabel("红框（半透明） = 匹配区域；红线 = 一对匹配的特征点", feature_tab)
        feature_legend.setStyleSheet(_HINT_STYLE)
        feature_layout.addWidget(feature_legend)
        feature_layout.addWidget(self._preview_area(self._feature_preview))
        feature_layout.addWidget(self._feature_result)
        feature_hint = QLabel(
            "使用 ORB 特征点 + RANSAC 估计几何关系，能处理裁剪、旋转、缩放；"
            "镜像会翻转目标图重试。红框为内点覆盖的区域，连线为匹配的特征点。",
            feature_tab,
        )
        feature_hint.setWordWrap(True)
        feature_hint.setStyleSheet(_HINT_STYLE)
        feature_layout.addWidget(feature_hint)

        tabs = QTabWidget(self)
        tabs.addTab(compare_tab, "比较两张图片")
        tabs.addTab(scan_tab, "扫描文件夹")
        tabs.addTab(region_tab, "区域定位")
        tabs.addTab(feature_tab, "特征匹配")
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, self)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(tabs)
        layout.addWidget(buttons)

    # -- building blocks -------------------------------------------------
    def _preview_area(self, label: QLabel) -> QScrollArea:
        """Wrap a preview label in a scroll area so wide canvases are not clipped."""
        label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        area = QScrollArea(self)
        area.setWidget(label)
        area.setWidgetResizable(False)
        area.setAlignment(Qt.AlignmentFlag.AlignCenter)
        area.setMinimumHeight(240)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        area.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        return area

    def _file_row(self, label: str, line: QLineEdit, on_browse) -> QWidget:
        row = QWidget(self)
        row_layout = QHBoxLayout(row)
        row_layout.setContentsMargins(0, 0, 0, 0)
        row_layout.addWidget(QLabel(label, row))
        row_layout.addWidget(line, 1)
        button = QPushButton("浏览…", row)
        button.clicked.connect(on_browse)
        row_layout.addWidget(button)
        return row

    def _pick_path(self, line: QLineEdit, title: str) -> None:
        path, _ = QFileDialog.getOpenFileName(self, title, line.text(), image_open_filter())
        if path:
            line.setText(path)

    def _pick_a(self) -> None:
        self._pick_path(self._path_a, "选择图片 A")

    def _pick_b(self) -> None:
        self._pick_path(self._path_b, "选择图片 B")

    def _pick_region_a(self) -> None:
        self._pick_path(self._region_a, "选择图片 A")

    def _pick_region_b(self) -> None:
        self._pick_path(self._region_b, "选择图片 B")

    def _pick_feature_a(self) -> None:
        self._pick_path(self._feature_a, "选择图片 A")

    def _pick_feature_b(self) -> None:
        self._pick_path(self._feature_b, "选择图片 B")

    def _pick_folder(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "选择图片文件夹", self._folder.text())
        if path:
            self._folder.setText(path)

    # -- pair comparison -------------------------------------------------
    def _compare(self) -> None:
        first_path = self._path_a.text().strip()
        second_path = self._path_b.text().strip()
        if not first_path or not second_path:
            self._compare_result.setText("请先选择两张图片。")
            return
        first = QImage(first_path)
        second = QImage(second_path)
        if first.isNull() or second.isNull():
            self._compare_result.setText("无法读取其中一张图片。")
            return
        first_hash = phash(first)
        second_hash = phash(second)
        distance, orientation = best_orientation_distance(first, second)
        orientation_names = (
            "原图",
            "旋转 90°",
            "旋转 180°",
            "旋转 270°",
            "水平镜像",
            "镜像 + 旋转 90°",
            "镜像 + 旋转 180°",
            "镜像 + 旋转 270°",
        )
        similar = 1.0 - distance / 64.0
        verdict = (
            "很可能是同一张图（或被重新编码、缩放、旋转、镜像过的副本）"
            if distance <= THRESHOLD
            else "不是同一张图"
        )
        self._compare_result.setText(
            f"哈希 A：{first_hash:016x}\n"
            f"哈希 B：{second_hash:016x}\n"
            f"最接近姿态：{orientation_names[orientation]}"
            f"（距离 {distance} / 64，相似度 {similar:.0%}）\n"
            f"结论：{verdict}"
        )

    # -- folder scan -----------------------------------------------------
    def _scan(self) -> None:
        folder = Path(self._folder.text().strip())
        if not folder.is_dir():
            self._scan_summary.setText("请选择一个有效的文件夹。")
            return
        images = sorted(p for p in folder.iterdir() if p.suffix.lower() in EXTENSIONS)
        if not images:
            self._scan_summary.setText("这个文件夹里没有支持的图片。")
            return

        paths: list[Path] = []
        digests: list[int] = []
        for path in images:
            image = QImage(str(path))
            if image.isNull():
                continue
            paths.append(path)
            digests.append(phash(image))

        duplicates = [
            [paths[index] for index in group] for group in near_duplicate_groups(digests, THRESHOLD)
        ]
        self._groups.clear()
        for index, group in enumerate(duplicates, 1):
            names = "、".join(path.name for path in group)
            self._groups.addItem(f"组 {index}（{len(group)} 张）：{names}")
        self._scan_summary.setText(f"扫描 {len(paths)} 张图片，发现 {len(duplicates)} 组相似图。")

    # -- region locating -------------------------------------------------
    def _locate(self) -> None:
        first_path = self._region_a.text().strip()
        second_path = self._region_b.text().strip()
        if not first_path or not second_path:
            self._region_result.setText("请先选择两张图片。")
            self._region_images = None
            self._region_blocks = None
            self._region_key = None
            return
        first = QImage(first_path)
        second = QImage(second_path)
        if first.isNull() or second.isNull():
            self._region_result.setText("无法读取其中一张图片。")
            return

        grid = int(self._grid.currentData())
        source = block_hashes(first, grid=grid, overlap=True)
        target = block_hashes(second, grid=grid, overlap=True)
        if not source or not target:
            self._region_result.setText("图片细节太少，找不到可比较的区域。")
            return

        self._region_images = (first, second)
        self._region_blocks = (source, target)
        self._region_key = (first_path, second_path, grid)
        self._update_matches()

    def _on_region_option_changed(self, _index: int) -> None:
        """Recompute matches, reusing cached block hashes when possible."""
        first_path = self._region_a.text().strip()
        second_path = self._region_b.text().strip()
        if not first_path or not second_path:
            return
        key = (first_path, second_path, int(self._grid.currentData()))
        if key == self._region_key and self._region_blocks is not None:
            self._update_matches()
        else:
            self._locate()

    def _update_matches(self) -> None:
        if self._region_images is None or self._region_blocks is None:
            return
        first, second = self._region_images
        source, target = self._region_blocks
        chosen = int(self._threshold.currentData())
        if chosen < 0:
            threshold = suggest_threshold(best_distances(source, target))
            rule = f"自动阈值 {threshold} 位"
        else:
            threshold = chosen
            rule = f"「{self._threshold.currentText()}」允许最多 {threshold} 位差异"
        raw = match_blocks(source, target, threshold)
        same_size = first.size() == second.size()
        matches = filter_consistent_matches(raw) if same_size else raw
        matches.sort(key=lambda match: match.distance)
        ratio = len(matches) / len(source) if source else 0.0
        filtered = "已按空间一致性过滤" if same_size else "尺寸不同，未做一致性过滤"
        pixmap = self._render_preview(first, second, matches)
        self._preview.setPixmap(pixmap)
        self._preview.setFixedSize(pixmap.size())
        self._region_result.setText(
            f"匹配 {len(matches)} / {len(source)} 个块（{ratio:.0%}）；"
            f"{rule}，{filtered}（原始 {len(raw)} 个）。"
        )

    # -- feature matching (ORB) ------------------------------------------
    def _match_features(self) -> None:
        first_path = self._feature_a.text().strip()
        second_path = self._feature_b.text().strip()
        if not first_path or not second_path:
            self._feature_result.setText("请先选择两张图片。")
            return
        if not orb_available():
            self._feature_result.setText(
                "当前环境没有安装 OpenCV（opencv-contrib-python-headless），无法做特征匹配。"
            )
            return
        first = QImage(first_path)
        second = QImage(second_path)
        if first.isNull() or second.isNull():
            self._feature_result.setText("无法读取其中一张图片。")
            return

        result = match_images(first, second)
        if result is None:
            self._feature_result.setText("没有找到足够的特征点（纹理太少，或两张图无关）。")
            return

        pixmap = self._render_feature_preview(first, second, result)
        self._feature_preview.setPixmap(pixmap)
        self._feature_preview.setFixedSize(pixmap.size())
        if result.confident:
            verdict = "很可能包含同一内容"
        elif result.weak:
            verdict = "有局部相似，但证据不足，建议人工确认"
        else:
            verdict = "没有发现可靠对应"
        note = "（镜像后匹配）" if result.mirrored else ""
        self._feature_result.setText(
            f"匹配点 {result.inliers} / {result.matched}（{result.score:.0%}）{note}；"
            f"关键点 {result.keypoints}；结论：{verdict}。红框为内点覆盖区域。"
        )

    def _render_feature_preview(
        self, first: QImage, second: QImage, result: FeatureMatch
    ) -> QPixmap:
        left = first.scaledToHeight(_PREVIEW_HEIGHT, Qt.TransformationMode.SmoothTransformation)
        right = second.scaledToHeight(_PREVIEW_HEIGHT, Qt.TransformationMode.SmoothTransformation)
        right_x = _PREVIEW_MARGIN + left.width() + _PREVIEW_GAP
        canvas = QPixmap(
            right_x + right.width() + _PREVIEW_MARGIN,
            _PREVIEW_HEIGHT + _PREVIEW_MARGIN * 2,
        )
        canvas.fill(QColor("#151a22"))

        painter = QPainter(canvas)
        painter.drawImage(_PREVIEW_MARGIN, _PREVIEW_MARGIN, left)
        painter.drawImage(right_x, _PREVIEW_MARGIN, right)

        line_pen = QPen(QColor(248, 113, 113, 110))
        line_pen.setWidth(1)
        painter.setPen(line_pen)
        for source_point, target_point in result.pairs[:_MAX_BOXES]:
            start = self._scale_point(source_point, first, left)
            end = self._scale_point(target_point, second, right)
            painter.drawLine(
                QPointF(start.x() + _PREVIEW_MARGIN, start.y() + _PREVIEW_MARGIN),
                QPointF(end.x() + right_x, end.y() + _PREVIEW_MARGIN),
            )

        box_pen = QPen(QColor(248, 113, 113, 200))
        box_pen.setWidth(2)
        painter.setPen(box_pen)
        painter.setBrush(QColor(248, 113, 113, 40))
        painter.drawRect(
            self._scale_rect(result.source_rect, first, left).translated(
                _PREVIEW_MARGIN, _PREVIEW_MARGIN
            )
        )
        painter.drawRect(
            QRectF(self._scale_rect(result.target_rect, second, right)).translated(
                right_x, _PREVIEW_MARGIN
            )
        )
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.end()

        if canvas.width() > _PREVIEW_MAX_WIDTH:
            canvas = canvas.scaledToWidth(
                _PREVIEW_MAX_WIDTH, Qt.TransformationMode.SmoothTransformation
            )
        return canvas

    @staticmethod
    def _scale_point(point: QPointF, image: QImage, scaled: QImage) -> QPointF:
        return QPointF(
            point.x() * scaled.width() / image.width(),
            point.y() * scaled.height() / image.height(),
        )

    def _render_preview(self, first: QImage, second: QImage, matches: list[BlockMatch]) -> QPixmap:
        left = first.scaledToHeight(_PREVIEW_HEIGHT, Qt.TransformationMode.SmoothTransformation)
        right = second.scaledToHeight(_PREVIEW_HEIGHT, Qt.TransformationMode.SmoothTransformation)
        right_x = _PREVIEW_MARGIN + left.width() + _PREVIEW_GAP
        canvas = QPixmap(
            right_x + right.width() + _PREVIEW_MARGIN,
            _PREVIEW_HEIGHT + _PREVIEW_MARGIN * 2,
        )
        canvas.fill(QColor("#151a22"))

        painter = QPainter(canvas)
        painter.drawImage(_PREVIEW_MARGIN, _PREVIEW_MARGIN, left)
        painter.drawImage(right_x, _PREVIEW_MARGIN, right)
        pen = QPen(QColor(74, 222, 128, 200))
        pen.setWidth(2)
        painter.setPen(pen)
        painter.setBrush(QColor(74, 222, 128, 36))
        for match in matches[:_MAX_BOXES]:
            painter.drawRect(
                self._scale_rect(match.source, first, left).translated(
                    _PREVIEW_MARGIN, _PREVIEW_MARGIN
                )
            )
            painter.drawRect(
                QRectF(self._scale_rect(match.target, second, right)).translated(
                    right_x, _PREVIEW_MARGIN
                )
            )
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.end()

        if canvas.width() > _PREVIEW_MAX_WIDTH:
            canvas = canvas.scaledToWidth(
                _PREVIEW_MAX_WIDTH, Qt.TransformationMode.SmoothTransformation
            )
        return canvas

    @staticmethod
    def _scale_rect(rect: QRect, image: QImage, scaled: QImage) -> QRectF:
        scale_x = scaled.width() / image.width()
        scale_y = scaled.height() / image.height()
        return QRectF(
            rect.x() * scale_x,
            rect.y() * scale_y,
            rect.width() * scale_x,
            rect.height() * scale_y,
        )
