# image-edit

[![CI](https://github.com/Rylin512/image-edit/actions/workflows/ci.yml/badge.svg)](https://github.com/Rylin512/image-edit/actions/workflows/ci.yml)
![Version](https://img.shields.io/badge/version-0.3.0-5b8cff)
![Python](https://img.shields.io/badge/Python-3.12%2B-3776AB?logo=python&logoColor=white)
![PySide6](https://img.shields.io/badge/PySide6-6.7%2B-41CD52?logo=qt&logoColor=white)
![OpenGL](https://img.shields.io/badge/GPU-OpenGL%203.3%2B-5586A4?logo=opengl&logoColor=white)
![Platform](https://img.shields.io/badge/Windows-10%20%2F%2011-0078D6?logo=windows&logoColor=white)
![License](https://img.shields.io/badge/license-MIT-2ea44f)

**基于 Python 与 PySide6 的桌面图片编辑器**：平滑缩放平移、旋转镜像、自由与比例裁剪、色彩与降噪处理（默认走 GPU 着色器）、可撤销的编辑流水线，以及一键打包的 Windows 便携版与安装包。

image-edit 把「读图 → 编辑 → 保存」做成一个可直接交付的桌面程序。核心图像操作是纯粹的 `QImage -> QImage` 函数，界面通过统一的撤销栈把它们串起来；画布只改变换、不重采样像素，因此缩放和平移始终顺滑。计算密集的操作默认交给离屏 OpenGL 着色器执行，驱动不可用时自动回到同一套纯函数实现。新增功能通常只需要写一个纯函数，再挂到菜单或工具栏上。

## 目录

- [项目简介](#项目简介)
- [功能特性](#功能特性)
- [系统架构](#系统架构)
- [快速开始](#快速开始)
- [使用说明](#使用说明)
- [项目结构](#项目结构)
- [扩展指南](#扩展指南)
- [打包与发布](#打包与发布)
- [开发检查与 CI](#开发检查与-ci)
- [常见问题](#常见问题)
- [已知限制](#已知限制)
- [路线图](#路线图)
- [安全说明](#安全说明)
- [贡献](#贡献)
- [许可证](#许可证)

## 项目简介

这是一个「基础扎实、继续长功能」的图片编辑器：

- **能用的编辑器**：打开 PNG / JPEG / BMP / WebP / GIF / TIFF，旋转、镜像、裁剪、调尺寸、调色、降噪、均衡化，读写 EXIF 元数据，拖动/缩放/旋转文字框，按参数有损/无损压缩导出，原子保存为 PNG / JPEG / WebP / BMP / TIFF。
- **16 位工作管线**：文档统一以 16 位/通道存储，所有颜色、几何、降噪与文字合成在 float32 上完成；RAW 以 16 位解码，PNG / TIFF 可原样保存 16 位。
- **可插拔的格式**：装了可选组件就能直接打开 DNG / CR2 / ARW / NEF 等相机 RAW，以及 HEIF / AVIF / JPEG XL / PSD / JPEG 2000 等扩展格式；解码器与压缩编码器都有注册表，新增格式只需注册一个插件。
- **16 位 GPU 实时反馈**：色彩与降噪的着色器同时支持 RGBA8 与 RGBA16 纹理；高位深文档与调整对话框的实时预览直接走 GPU，驱动或绑定不支持时自动回退 NumPy float32 CPU。
- **可扩展的骨架**：`core / ui / utils` 分层；图像操作用纯函数表达，撤销、菜单、快捷键、状态栏刷新都由框架代劳；新增操作可以先只写 CPU 版本。
- **可交付的桌面应用**：`run.bat` 一键建环境并启动；PyInstaller 生成免安装便携版；Inno Setup 生成当前用户安装包；CI 在 Windows 上自动产出 zip 与安装程序。

界面为深色主题，工具栏图标由代码绘制、不依赖外部图标包；窗口大小、工具栏位置与上次打开目录都会被记住。

## 功能特性

| 能力 | 说明 |
|---|---|
| 打开与拖放 | 文件对话框或拖入窗口打开；内置 PNG、JPEG、BMP、WebP、GIF、TIFF、ICO、PPM、TGA、SVG，安装可选组件后支持相机 RAW 与更多容器格式；16 位 PNG/TIFF 与 16 位 RAW 保留位深 |
| 高位深管线 | 16 位/通道存储（`QImage::Format_RGBA64`）+ float32 运算；几何、调色、降噪、文字、直方图都支持 16 位，不再在编辑时降到 8 位 |
| 16 位 GPU | 色彩/降噪着色器按位深选择 RGBA8 或 RGBA16 纹理与 FBO；调整对话框的实时预览与最终提交同精度，失败自动回退 CPU |
| RAW 解码设置 | 打开 RAW 时可选白平衡、曝光补偿、去马赛克算法与相机配置；JSON 配置放用户目录即可自动发现 |
| 平滑画布 | 滚轮以光标为锚点缓动缩放（1%–3200%），左键或中键拖拽平移，支持适应窗口与 100% |
| 旋转与镜像 | 左右 90°、180°、水平/垂直镜像；90° 整数倍变换不重采样像素 |
| 调整尺寸 | 按像素修改宽高，可锁定比例，平滑重采样 |
| 调色 | 灰度、反色，以及亮度/对比度/饱和度/自然饱和度四项滑杆，全部实时预览 |
| 降噪 | 均值、高斯、中值三种 3×3 模式；GPU 下为 GLSL 着色器，无 GPU 时走 Qt 合成的 CPU 实现 |
| 均衡化 | 逐通道累计直方图拉伸，低对比照片一键改善 |
| 一键美化 | 读直方图自动决定亮度 / 对比度 / 自然饱和度，先模拟再应用，避免过曝 |
| 打码遮挡 | 进入后不预设选区，直接在图上拖出方框；框内像素化，把号码、门牌糊掉 |
| 人脸识别与抠图 | 直接放在「图像」菜单：自动/手动人脸裁切（可多选），自动/手动主体抠图（阈值、羽化、反向，带蒙版预览）；精度见「智能识别」一节 |
| 添加文字 | 画布上的文字框可自由拖动、四角缩放、任意旋转；字体、字号、颜色、不透明度实时可调，确认后带描边烘焙进图片 |
| 按体积导出 | 输入目标大小，二分搜索 JPEG 质量后导出 |
| 压缩导出 | 有损/无损两种模式，参数随格式动态生成；JPEG 质量/渐进/优化/色度采样，WebP 质量或无损/压缩强度，PNG 压缩级别与 8/16 位，TIFF LZW/Deflate 与 8/16 位；实时估算导出体积 |
| 格式插件 | 解码器与编码器都是注册表：可选 rawpy 以 16 位读取各品牌 RAW/DNG；Pillow 提供 AVIF、PSD、JPEG 2000 等，pillow-heif / pillow-jxl-plugin 补上 HEIF 与 JPEG XL；第三方模块也能注册新格式 |
| 直方图 | 右上角 RGB 分布浮层，随图片实时更新 |
| 硬件加速 | 默认开启的 OpenGL 视口 + GPU 计算管线；驱动不支持时自动回退软件渲染 |
| 裁剪 | 自由裁剪与 7 种常用比例；拖动新建、八向控制点缩放、方向键微调、尺寸角标实时显示 |
| 撤销/重做 | 所有编辑进入同一个 `QUndoStack`，最多 20 步；每步只保留「操作前」快照 |
| 方向校正 | 读取时按 EXIF 方向自动旋正，避免手机照片横置 |
| EXIF 信息 | 读取相机、镜头、曝光、ISO 与 GPS；可编辑描述、作者、版权、拍摄时间、注释和 GPS 位置，保存时写回 JPEG / PNG / WebP |
| 原子保存 | `QSaveFile` 先写临时文件再提交，写入失败不会破坏原文件；JPEG 质量 92 |
| 未保存保护 | 有未保存修改时，打开新图、拖入文件或关闭窗口前都会询问保存 / 放弃 / 取消 |
| 深色主题 | Fusion + 深色调色板 + QSS；Windows 10/11 同步切换原生深色标题栏 |
| 矢量图标 | 工具栏图标由 `QPainter` 绘制并按 1x/2x/3x 生成，不依赖第三方图标包 |
| 可诊断 | 状态栏显示坐标、尺寸与缩放；滚动日志；未捕获异常弹窗并写入日志 |
| 一键启动与打包 | `run.bat` 自动创建 `.venv` 并安装依赖；打包产物自带 Python 与 Qt |
| 声明式动作 | `ActionRegistry` 统一创建动作并挂到菜单、子菜单与工具栏 |

## 系统架构

```mermaid
flowchart TD
    ENTRY["python -m app / ImageEdit.exe"] --> MAIN["app/main.py<br/>启动与 --smoke-test"]
    MAIN --> APP["application.py<br/>QApplication · 日志 · 异常钩子 · 主题"]
    APP --> WIN["ui/main_window.py<br/>菜单 · 工具栏 · 状态栏 · 文件读写"]
    WIN --> DOC["core/document.py<br/>ImageDocument"]
    WIN --> UNDO["core/commands.py<br/>QUndoStack"]
    WIN --> CANVAS["ui/canvas.py<br/>CanvasView"]
    WIN --> DIALOGS["ui/image_dialogs.py<br/>调整尺寸 · 色彩调整"]
    WIN --> EXIFD["ui/exif_dialog.py<br/>EXIF 查看与编辑"]
    WIN --> COMPRESS["ui/compress_dialog.py<br/>压缩参数与体积估算"]
    WIN --> ACT["ui/actions.py<br/>ActionRegistry"]
    CANVAS --> CROP["ui/crop.py<br/>CropOverlay"]
    CANVAS --> TEXTTOOL["ui/text_tool.py<br/>文字框：拖动 · 缩放 · 旋转"]
    CANVAS --> HIST["ui/histogram.py<br/>RGB 直方图浮层"]
    CANVAS -. 视图可选 .-> GLVIEW["QOpenGLWidget 视口<br/>GPU 合成"]
    DIALOGS --> PIPE
    UNDO --> PIPE["core/pipeline.py<br/>ImagePipeline：GPU / CPU 分派"]
    PIPE --> GPU["core/gpu_pipeline.py<br/>RGBA8/RGBA16 离屏 OpenGL · GLSL 着色器"]
    PIPE --> OPS["core/image_ops.py<br/>纯函数：变换 · 调色 · 一键美化 · 马赛克 · 文字框"]
    PIPE --> FILT["core/filters.py<br/>均值 / 高斯 / 中值降噪"]
    OPS --> PX["core/pixels.py<br/>NumPy float32 运算"]
    OPS --> DEPTH["core/depth.py<br/>RGBA64 ↔ float32"]
    FILT --> PX
    DOC --> DEPTH
    DOC --> DIO["core/depth_io.py<br/>16 位 PNG / TIFF 写入"]
    GPU -. 驱动不可用 .-> OPS
    GPU -. 驱动不可用 .-> FILT
    PIPE -->|"QImage"| DOC
    DOC --> FILES["utils/files.py<br/>动态过滤器 · 原子写入"]
    DOC --> EXIFM["core/exif.py<br/>纯标准库：EXIF 解析 · 编辑 · 写入"]
    DOC --> FORMATS["core/formats.py<br/>解码注册表 · Qt / RAW / Pillow"]
    DOC --> DISK[("磁盘文件<br/>QSaveFile 原子写入")]
    COMPRESS --> CODECS["core/codecs.py<br/>编码注册表 · 有损 / 无损参数"]
    EXIFD --> EXIFM
    CROP --> OPS
    TEXTTOOL --> OPS
    FORMATS -. 可选组件 .-> EXTMOD["rawpy · Pillow · pillow-heif"]
    CODECS -. 可选组件 .-> EXTMOD
```

启动时 `ImagePipeline` 探测离屏 OpenGL 上下文：可用则把色彩调整、灰度、反色、均衡化与三种降噪分派给着色器，画布也换成 OpenGL 视口。着色器按图像位深选择 RGBA8 或 RGBA16 纹理与 FBO，16 位结果用 `glReadPixels` 读回；任何纹理/回读绑定失败都会整次回退到 `pixels` 的 float32 CPU 路径。等价化在 16 位下走 CPU（GPU 的 LUT 是 8 位），旋转、镜像、裁剪、缩放始终在 CPU。

### 关键对象

| 对象 | 职责 |
|---|---|
| `ImageDocument` | 持有 `QImage`、路径与脏标记；通过 `formats` 解码、应用 EXIF 方向、原子保存；发出 `imageChanged / pathChanged / modifiedChanged` |
| `formats` | 解码注册表：Qt 回退 + RAW / Pillow / HEIF 插件；动态生成打开过滤器与缺失依赖提示 |
| `codecs` | 编码注册表：格式、有损/无损模式与参数；`qt` / `pillow` 两种后端，压缩对话框由其生成 |
| `CanvasView` | 显示图片；光标锚点缩放、左/中键平移、打开淡入、拖放高亮；提供裁剪模式与坐标映射；可切换 OpenGL 视口 |
| `CropOverlay` | 覆盖在视口上的裁剪选区：拖动新建、移动、八向缩放、比例锁定、尺寸角标与快捷键提示 |
| `ImagePipeline` | 按操作分派 GPU / CPU；首次 GPU 失败即整会话回退，并保证该次调用有正确结果 |
| `GpuPipeline` | 离屏 GL 3.3 上下文、FBO 与着色器缓存；把 `QImage` 上传为纹理、着色后回读 |
| `image_ops` | 无状态纯函数：旋转、镜像、裁剪、缩放、调色、均衡化、一键美化、马赛克、文字框渲染、按体积编码 |
| `filters` | 基于 Qt 合成模式的均值 / 高斯 / 中值降噪，无 Python 逐像素循环 |
| `ImageOperationCommand` | 把 `QImage -> QImage` 操作变成可撤销命令，只保留一份「操作前」快照 |
| `ActionRegistry` | 创建/登记 `QAction`，声明式挂到菜单、子菜单与工具栏 |
| `AdjustDialog` / `ResizeDialog` / `ExportDialog` | 参数收集；色彩对话框为**非模态**，拖动滑杆即实时预览 |
| `TextToolDialog` / `TextOverlay` | 文字框属性与画布覆盖层；拖动、缩放、旋转都直接改同一个 `TextBox` |
| `CompressDialog` | 压缩导出：按编码器动态生成参数控件，改参数后真实编码估算体积 |
| `HistogramView` | 右上角 RGB 分布浮层，按 256 px 采样重算，跳过鼠标事件 |
| `MainWindow` | 组装以上对象，负责打开/保存/关闭确认、预览编排与窗口状态持久化 |

### 设计原则

- **纯函数做变换**：图像操作不碰控件、不读全局状态，输入输出都是 `QImage`；可单测、可复用、可组合。
- **GPU 只是加速路径**：软件实现是唯一事实来源，GPU 版本必须与它逐像素对齐（本仓库实测最大差值 0–5），并且任何失败都能回退。
- **撤销只存一份快照**：命令保留操作前的图像，重做时重新计算，内存约为两张图而不是三张。
- **画布只改变换**：缩放、平移和动画只更新 `QGraphicsPixmapItem` 的浮点变换与透明度，不重建像素。
- **预览不改文档**：拖动滑杆时只在缩小副本上计算并临时替换画布，确定时才写回文档并入撤销栈。
- **界面与核心解耦**：核心模块不导入窗口；测试在 Qt `offscreen` 平台上无显示器运行，GPU 分支在这种环境下被显式跳过。
- **失败可见**：未捕获异常写入日志并弹窗，保存失败给出具体路径，而不是静默退出。

## 快速开始

### 环境要求

| 项目 | 要求 |
|---|---|
| 操作系统 | Windows 10 / 11（推荐；便携版与安装包仅支持 Windows x64）；Linux / macOS 可源码运行 |
| Python | 3.12 及以上（源码模式与打包均需要） |
| 依赖 | PySide6 6.7+ 与 NumPy（首次启动自动安装，需要联网）；RAW 与扩展格式见下方可选组件 |
| 显卡（可选） | OpenGL 3.3 及以上可获得硬件加速；远程桌面、虚拟机和旧驱动会自动回退软件渲染 |
| 权限 | 普通用户即可，安装包按当前用户安装，无需管理员权限 |

### 方式一：使用打包产物

目前仓库没有发布预编译版本，可以从 CI 获取或本地构建：

1. 打开 Actions 中 `package-windows` 任务，下载 Artifact `image-edit-windows`；
2. 解压 `ImageEdit-portable.zip` 后双击 `ImageEdit.exe`；
3. 或运行 `ImageEdit-Setup-<版本>.exe` 按向导安装，安装后从开始菜单启动。

本地构建方法见[打包与发布](#打包与发布)。

### 方式二：源码运行（免手动部署）

Windows 下双击根目录的 `run.bat`。

- 首次运行会创建 `.venv` 并安装 `requirements.txt` 中的依赖（首次下载 PySide6 需要几分钟）；
- 之后每次启动只比对一次依赖哈希，直接以 `pythonw` 拉起应用，不弹控制台窗口；
- `requirements.txt` 变化时会自动重新安装；
- 启动失败时窗口会暂停并保留错误信息。

常用参数：

```bat
run.bat --console        :: 附带控制台启动，方便看报错
run.bat --prepare-only   :: 只准备虚拟环境，不启动应用
```

### 可选组件：RAW、扩展格式与人脸检测

基础安装保持零额外依赖。需要相机 RAW、更多容器格式或可靠的人脸检测时，在同一个环境里安装：

```bash
pip install -r requirements-optional.txt
# 或者按需安装：
pip install ".[formats]"   # Pillow：WebP 无损、TIFF LZW/Deflate、AVIF/PSD/JPEG 2000 等
pip install ".[raw]"       # rawpy（NumPy 已在基础依赖中）：DNG、CR2/CR3、ARW、NEF、RAF、ORF、RW2……
pip install ".[models]"    # onnxruntime：启用随程序打包的 SCRFD 人脸检测与 u2netp 抠图模型（强烈推荐）
pip install ".[faces]"     # opencv-contrib-python-headless：Haar 回退检测器
pip install ".[all]"
```

- RAW 解码由 libraw（rawpy）完成，输出 16 位 sRGB；编辑在 float32 上进行，保存为 16 位 PNG/TIFF 时保留位深。
- HEIF/HEIC 需要 `pip install pillow-heif`，JPEG XL 需要 `pip install pillow-jxl-plugin`；安装后格式过滤器会自动出现对应分组。
- 未安装依赖时打开对应文件会提示缺哪个组件；拖放仍然会识别后缀并给出同样的提示。

> **关于人脸检测与抠图**：`onnxruntime` 是关键的一个包。装了它就用随程序打包的 SCRFD（人脸，16 MB）和 u2netp（抠图，4.4 MB）模型；不装则分别退回 OpenCV Haar 和颜色算法，实测两者的精度差距很大（见「智能识别」）。普通 `opencv-python-headless` 从 5.x 起已移除 Haar 级联，需要装 contrib 版。

### 开发模式

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate
source .venv/bin/activate
pip install -r requirements-dev.txt
python -m app
```

### 第一次编辑

1. 按 `Ctrl+O` 打开图片，或把图片拖进窗口；
2. 滚轮缩放、左键拖动平移；`Ctrl+0` 适应窗口，`Ctrl+1` 回到 100%；
3. 通过「图像」菜单旋转、镜像或裁剪，也可以调整尺寸、色彩（亮度/对比度/饱和度）、灰度与反色；
4. `Ctrl+H` 在右上角显示 RGB 直方图；
5. `Ctrl+S` 保存，`Ctrl+Shift+S` 另存为。

## 使用说明

### 画布交互

| 操作 | 行为 |
|---|---|
| 滚轮 | 以光标位置为锚点缓动缩放，每格约 ×1.2；触控板小增量按比例连续缩放 |
| 左键拖动 | 平移画布（有图片时） |
| 中键拖动 | 平移画布 |
| 拖入文件 | 画布显示虚线高亮，松开后打开 |
| `Ctrl+0` | 适应窗口 |
| `Ctrl+1` | 实际大小（100%） |
| `Ctrl++` / `Ctrl+-` | 放大 / 缩小一档 |

状态栏实时显示光标处的图像像素坐标、图片尺寸与当前缩放百分比。画布隐藏原生滚动条，改用图像项的浮点变换定位，避免缩放动画出现整像素抖动。

### 硬件加速（默认开启）

启动时会尝试建立离屏 OpenGL 上下文：成功则画布改用 OpenGL 视口，同时把计算密集的图像处理交给 GPU；失败则整体回退到软件路径，并在状态栏提示。`视图 → 硬件加速显示 (OpenGL)` 可以随时手动关闭或重新开启，开关状态随窗口状态保存。

- **在 GPU 上执行**：色彩调整（亮度/对比度/饱和度/自然饱和度，单趟着色器）、灰度、反色、均衡化（192 字节 LUT 上传为纹理）、均值/高斯/中值降噪（分离式两趟与 3×3 中值网络）、打码遮挡（8×8 采样求块均值）。
- **仍在 CPU 上**：旋转、镜像、裁剪、缩放这类 Qt 原生变换，它们的瓶颈是内存拷贝而不是算术，走 GPU 反而要多一次上传回读；字幕要经过字体栅格化，按体积导出需要反复做 JPEG 编码，同理留在 CPU。
- **结果一致性**：着色器与 CPU 实现共用同一套数学定义；灰度按 Qt 的方式经线性光换算，逐像素比对差值在 0–2 之间（调整色彩最大 5，来自 8 位舍入）。
- 本机实测（4000×3000）：四项色彩调整 **926 ms → 36 ms**，中值降噪 **1659 ms → 36 ms**，高斯降噪 **380 ms → 195 ms**；视口重绘 7.9 ms → 3.3 ms。
- 任何一步异常（上下文丢失、着色器编译失败、驱动不认某个操作）都会记录日志并把该次调用交给 CPU 实现，不会中断编辑。
- 开启后程序内部的 `grab()` 截图抓不到画布内容，这是 Qt 对 OpenGL 视口的一贯行为，屏幕显示不受影响。

### 快捷键

| 功能 | 快捷键 |
|---|---|
| 打开 / 保存 / 另存为 / 退出 | `Ctrl+O` / `Ctrl+S` / `Ctrl+Shift+S` / `Ctrl+Q` |
| 撤销 / 重做 | `Ctrl+Z` / `Ctrl+Y` |
| 向左、向右旋转 90° | `Ctrl+Alt+L` / `Ctrl+Alt+R` |
| 水平、垂直镜像 | `Ctrl+Alt+H` / `Ctrl+Alt+V` |
| 自由裁剪 | `C` |
| 调整尺寸 | `Ctrl+R` |
| 色彩调整 | `Ctrl+L` |
| 一键美化 | `Ctrl+M` |
| 打码遮挡 | `M` |
| 添加文字 | `T` |
| EXIF 信息 | `Ctrl+Shift+E` |
| 灰度 / 反色 | `Ctrl+G` / `Ctrl+I` |
| 均衡化 | `Ctrl+E` |
| 显示直方图 | `Ctrl+H` |
| 放大 / 缩小 | `Ctrl++` / `Ctrl+-` |
| 实际大小 / 适应窗口 | `Ctrl+1` / `Ctrl+0` |

撤销与重做使用 Qt 的平台标准键位（Linux 上重做通常为 `Ctrl+Shift+Z`）。所有快捷键也可在菜单中看到。

### 编辑能力

- **旋转**：向左/向右 90° 与 180°；使用 90° 整数倍变换，不重采样像素。
- **镜像**：水平、垂直翻转。
- **调整尺寸**：`图像 → 调整尺寸`（`Ctrl+R`）按像素输入目标宽高，默认锁定宽高比，使用平滑重采样；尺寸未变化时不做任何操作。
- **调色**：灰度（`Ctrl+G`）与反色（`Ctrl+I`）直接应用；色彩调整（`Ctrl+L`）提供亮度、对比度、饱和度、自然饱和度四条 -100..100 滑杆，四项都为 0 时视为未修改。
- **一键美化**：`图像 → 一键美化`（`Ctrl+M`）先统计亮度直方图的均值与标准差，把候选滑杆值**在直方图上模拟一遍**再加到画面上：结果落点不超过目标亮度、新增过曝像素不超过 1%，因此不会把照片调得发白。状态栏用「整体偏暗，已按直方图提亮」这类句子说明判断，照片本来就不错时直接提示不需要调整。
- **打码遮挡**：`图像 → 打码遮挡`（`M`）进入后**不预设任何选区**，在图片上直接拖出方框（松手前可继续调整八向控制点），按 `Enter` 或点「应用打码」提交。选区内按 12 像素分块求均值再以最近邻填充，号码与门牌不可辨识，整体色调保持一致；没有画出选区时确认按钮是禁用的。
- **添加文字**：`图像 → 添加文字`（`T`）在画布上生成文字框：拖动框内移动、拖四角缩放字号、拖上方圆点旋转（按住 `Shift` 按 15° 吸附）；对话框可改文字（支持多行）、字体、字号、颜色与不透明度，画布实时更新。点击画布后按 `Enter` 烘焙进图片，`Esc` 取消；文字自动带一圈深色描边。
- **按体积导出**：`文件 → 导出为指定大小` 输入目标大小与单位，程序在 25..95 之间二分搜索 JPEG 质量，约 7 次试编码就能命中；压不到时会提示先缩小尺寸。
  - **实时预览**：拖动滑杆时画布立刻跟着变化，取消即恢复原图，确定后作为一步进入撤销栈；
  - 对话框是**非模态**的：预览期间仍可自由缩放、拖动画面，方便在高倍率下判断饱和度和噪点；
  - 预览分两级：拖动时在长边 900 px 的副本上渲染（四项全开约 56 ms），松手 220 ms 后再用更高分辨率重画一次；副本通过设备像素比映射回文档尺寸，因此画布缩放级别和中心位置全程不变；
  - 自然饱和度按像素自身色度加权：已经鲜艳的区域几乎不动，接近灰的区域才被提升，避免肤色过饱和。
- **降噪**：`图像 → 降噪` 子菜单提供均值、高斯、中值三种 3×3 模式。
  - 均值与高斯都用「查找表预除 + `CompositionMode_Plus` 精确相加」实现完全部可分离卷积，12 MP 图分别约 0.12 s 与 0.36 s；
  - 中值用 `Darken`/`Lighten` 合成出逐通道的 min/max，再按 3×3 中值网络精确求解（分带处理以控制峰值内存），12 MP 约 1.6 s。
- **均衡化**：`图像 → 均衡化`（`Ctrl+E`）对每个通道各用一条累计直方图曲线，中性灰不会偏色；查找表通过跨步字节切片应用，12 MP 约 60 ms。
- **直方图**：`视图 → 直方图`（`Ctrl+H`）在画布右上角显示 RGB 分布浮层，随图片和每次编辑实时更新，开关状态会被记住。
- **裁剪**：`图像 → 裁剪` 子菜单集中放「自由裁剪」与常用比例（1:1、4:3、3:4、3:2、2:3、16:9、9:16）；工具栏上自由裁剪按钮右侧有单独的比例下拉按钮。
- **裁剪交互**：进入裁剪会自动适应窗口并显示覆盖层。自由裁剪的初始选区为整张图，比例裁剪的初始选区为居中的最大合规矩形。
  - 在选区内拖动可移动，拖动控制点可缩放；在空白处拖动可新建选区；
  - 比例模式只显示四角控制点，始终保持宽高比；
  - 方向键微调选区（`Shift` 加速），选区左上角显示像素尺寸；
  - `Enter` 或右下角「应用裁剪」确认，`Esc` 或「取消」退出。
- 选区始终被限制在图像范围内；与整图相同或为空的裁剪会被忽略并在状态栏提示。

### 压缩导出

`文件 → 压缩导出` 打开参数面板：

- **格式与模式**：JPEG（有损）、WebP（有损；安装 Pillow 后增加无损）、PNG（无损）、TIFF（无损）、BMP（无损）。只有单模式的格式会在界面上锁定模式。
- **参数**：由编码器声明自动生成。JPEG 有质量、渐进式、优化编码（Pillow 还提供色度采样）；WebP 有质量、压缩强度、无损开关；PNG 有压缩级别与优化；TIFF 可选 LZW / Deflate / 不压缩。
- **位深**：PNG 与 TIFF 提供「跟随图像 / 8 位 / 16 位」。16 位走内置 PNG/TIFF 写入器，不经过 Qt 的 8 位路径；其他格式固定输出 8 位。
- **体积估算**：改参数后约 0.2 秒在内存里真实编码一次，显示预计大小并与原文件比较。大图首次估算会短暂占用界面。
- **导出副本**：先写同目录临时文件再原子替换目标，不改变原文件、不进入撤销栈。
- **EXIF**：勾选「保留 EXIF 元数据」时写回 JPEG / PNG / WebP；TIFF/BMP 等容器不写入。

### 智能识别（人脸与抠图）

`图像` 菜单直接提供四个入口（不再收在子菜单里），全部在画布上确认后再提交，进撤销栈的是一步。

**人脸识别**
- **自动识别人脸**：检测画面中所有人脸并画出选框，默认全部选中。**单人**场景点一下取消多余的框即可；**多人**场景可以多选，确认后裁成包含所有选中脸的合影——这也是「裁切所选人脸」名字的来源。
- 点击框切换选中 / 取消；在图上拖动可以补一个漏掉的框；`Enter` 确认，`Esc` 取消。
- **检测器是三级插件**：内置的 SCRFD 模型（随程序打包，需 `onnxruntime`）→ OpenCV Haar 级联（`opencv-contrib-python-headless`）→ 不依赖任何组件的肤色检测器。

在带人工标注的 PASCAL VOC 样本上实测（5 张合影、25 张人脸）：

| 后端 | 精确率 | 召回率 | 单张耗时 |
|---|---|---|---|
| **SCRFD（推荐）** | **1.00** | **1.00** | 25/25 命中；640 × 640 输入，本机约 0.5 s |
| OpenCV Haar | 0.92 | 0.96 | 25–33 ms |
| 内置肤色检测器 | 1.00（只报 1 个） | ≤ 0.08 | 0.3–1.1 s |

- **分数阈值**：SCRFD 默认保留得分 ≥ 0.25 的候选。口罩、头套会显著压低分数（五名戴头套的角色分数为 0.70、0.64、0.49、0.46、0.30），降到 0.25 后五张脸都能检出；25 张标注人脸仍保持精确率/召回率 1.00，狗图没有误检。

**自动抠图**
- **自动抠图**：装了 `onnxruntime` 时用随程序打包的 u2netp（4.4 MB）模型分割主体，否则退回「边缘背景建模 + 区域生长」的颜色算法。
- **手动框选抠图**：先拖出主体范围，再在框内分离，适合主体与背景颜色接近的照片。
- **阈值**滑杆实时重算边界；**羽化**让边缘平滑；**反向**保留背景。
- 确认后背景变透明，图片转为带 alpha 的格式，可直接另存为 PNG/WebP。

抠图精度用 49 张真实人像照片实测（检测到的人脸必须完整保留，且画面四角不得被吞进主体）：

| 后端 | 抠出人物成功 | 人脸保留率（中位/最低） | 单张耗时 |
|---|---|---|---|
| **u2netp（推荐）** | **48/49（98%）** | 0.99 / 0.85 | ≈200 ms |
| 内置颜色算法 | 15/49（31%） | 0.55 / 0.00 | ≈100 ms |

合成图上的补充结论：干净背景两者都接近 IoU 0.98；**投影阴影是两者共同的弱点**（均约 0.72），输出后可用羽化改善观感。

- 所有检测失败都会自动退回下一级实现，不会让界面卡死或抛异常。
- 测试覆盖：`tests/test_recognition.py`（算法与暴力参考实现比对）、`tests/test_recognition_ui.py`（完整交互流程）、`tests/test_faces_dataset.py`、`tests/test_faces_benchmark.py`（带标注照片）、`tests/test_faces_fallback_limits.py`（回退检测器的能力边界）。

### RAW 与扩展格式

- 安装 `requirements-optional.txt`（或 `pip install .[all]`）后，打开对话框、拖放与格式过滤器会自动包含 RAW 与扩展格式。
- RAW 由 rawpy/libraw 解码为 16 位 sRGB 视图。打开时会先弹出「RAW 解码设置」：白平衡（相机原值 / 自动 / 日光）、曝光补偿（±5 EV）、去马赛克算法（AHD/DCB/DHT/VNG/PPG/线性）和相机配置。设置只在本次打开生效，可继续做裁剪、调色、压缩导出；`Ctrl+S` 会自动转为「另存为」，因为 RAW 本身不是可写目标。
- 相机配置是 JSON 文件，放在用户数据目录的 `camera_profiles/` 下会自动出现在选择框里；格式见[扩展指南](#扩展指南)。配置文件在解码后的线性 sRGB 空间施加 3×3 矩阵和曝光，适合做相机/镜头风格的色彩签名，不是完整的 DCP/ICC 引擎。
- HEIC/HEIF 与 JPEG XL 需要额外的 Pillow 插件；没安装时打开文件会提示缺哪个组件，而不是静默失败。
- 解码器与编码器都是注册表，新增格式的写法见[扩展指南](#扩展指南)。

### 位深与保存

- 所有打开的图片都会进入统一的 16 位工作容器；状态栏尺寸旁会显示「16 位」。
- PNG 与 TIFF 保存/导出默认保留 16 位；16 位写入由内置编码器完成（PNG 使用 zlib，TIFF 使用 Deflate 或未压缩）。
- JPEG / WebP / BMP 固定 8 位，保存时自然降位；JPEG 的透明通道仍会单独提示。
- RAW 解码为 16 位 sRGB。32 位浮点（EXR/线性 HDR）不在当前工作流内。

## 项目结构

```text
image-edit/
├── app/
│   ├── __main__.py          # python -m app / PyInstaller 入口
│   ├── main.py              # 启动流程与 --smoke-test
│   ├── application.py       # QApplication、日志、异常钩子、主题
│   ├── core/
│   │   ├── document.py      # ImageDocument：图片、路径、脏标记、EXIF、原子保存
│   │   ├── depth.py         # 16 位 RGBA64 工作容器与 float32 数组互转
│   │   ├── pixels.py        # NumPy float32 运算：几何 / 调色 / 均衡化 / 降噪 / 马赛克
│   │   ├── depth_io.py      # 16 位 PNG / TIFF 写入（zlib / Deflate）
│   │   ├── raw.py           # RAW 解码选项与 JSON 相机配置（矩阵 / 曝光）
│   │   ├── commands.py      # QUndoStack 图像操作与 EXIF 编辑封装
│   │   ├── exif.py          # 纯标准库 EXIF：解析、编辑、JPEG/PNG/WebP 写回
│   │   ├── formats.py       # 解码注册表：Qt 回退 + RAW/Pillow/HEIF 插件与动态过滤器
│   │   ├── codecs.py        # 编码注册表：有损/无损模式与参数，Qt / Pillow 后端
│   │   ├── filters.py       # 降噪：均值 / 高斯 / 中值（Qt 合成，无 Python 逐像素循环）
│   │   ├── gpu_pipeline.py  # 离屏 OpenGL 着色器实现同一批操作
│   │   ├── pipeline.py      # GPU / CPU 调度与自动回退
│   │   ├── faces.py         # 人脸检测注册表：SCRFD 优先，其次 OpenCV，最后内置肤色检测器
│   │   ├── scrfd.py         # SCRFD 模型推理（onnxruntime 可选依赖）
│   │   ├── cutout.py        # 自动抠图：优先 u2netp 模型，退回边缘背景建模 + 区域生长
│   │   ├── matting.py       # u2netp 抠图模型的加载与推理
│   │   └── image_ops.py     # 纯函数：变换 / 调色 / 均衡化 / 一键美化 / 马赛克 / 文字框；8 位与 16 位分支
│   ├── ui/
│   │   ├── main_window.py   # 菜单、工具栏、状态栏、文件读写、窗口状态
│   │   ├── canvas.py        # QGraphicsView 画布：缩放、平移、动画、坐标、裁剪模式
│   │   ├── crop.py          # 裁剪覆盖层：选区、控制点、比例锁定、应用/取消
│   │   ├── histogram.py     # 右上角 RGB 直方图浮层（QPainter 自绘）
│   │   ├── gpu.py           # 可选的 OpenGL 视口检测与创建（失败即回退）
│   │   ├── recognition.py   # 识别覆盖层：人脸框选择、补框拖拽、蒙版预览
│   │   ├── recognition_panel.py # 识别浮层面板：模式切换、阈值 / 羽化 / 反向
│   │   ├── recognition_session.py # 识别会话：流向菜单与撤销栈的那一层
│   │   ├── image_dialogs.py # 调整尺寸、色彩调整对话框（后者带实时预览）
│   │   ├── text_tool.py     # 文字框覆盖层与属性对话框：拖动 / 缩放 / 旋转 / 样式
│   │   ├── exif_dialog.py   # EXIF 信息：拍摄参数只读，常用字段可编辑
│   │   ├── compress_dialog.py # 压缩导出：动态参数、实时体积估算
│   │   ├── raw_dialog.py    # RAW 解码设置：白平衡 / 曝光 / 去马赛克 / 配置
│   │   ├── actions.py       # ActionRegistry：声明式动作与菜单注册
│   │   ├── icons.py         # QPainter 绘制的多倍率线性图标
│   │   └── theme.py         # 深色主题、QSS、Windows 深色标题栏
│   ├── utils/
│   │   ├── files.py         # 动态打开过滤器、保存格式、原子写入与体积格式化
│   │   ├── logging.py       # 1 MB × 3 滚动日志
│   │   └── paths.py         # 应用数据目录、PyInstaller 资源路径
│   └── resources/           # icon.png / icon.ico；models/ 下的 SCRFD 与 u2netp 模型
├── tests/                   # 测试：文档、命令、图像操作、位深、像素运算、降噪、管线、EXIF、文字框、格式、编码、压缩、RAW 配置、人脸与抠图、裁剪、画布、主窗口、启动
├── tests/data/faces/        # 公开照片样本与参考检测框，供检测器回归测试使用
├── scripts/
│   ├── launch.py            # run.bat 的引导：虚拟环境、依赖哈希、启动
│   └── make_icon.py         # 生成 PNG 与多尺寸 ICO
├── packaging/
│   ├── image_edit.spec      # PyInstaller onedir 配置
│   ├── build.ps1            # 构建便携版 + 冒烟测试 + zip
│   ├── build_installer.ps1  # 调用 Inno Setup 生成安装包
│   └── installer.iss        # Inno Setup 脚本
├── .github/workflows/ci.yml # lint / test / build / package-windows
├── run.bat                  # Windows 一键启动
├── requirements*.txt
├── pyproject.toml
└── LICENSE
```

## 扩展指南

### 添加一个图像操作

图像操作就是一个纯函数：接收 `QImage`，返回新的 `QImage`。把它交给 `MainWindow.apply_operation` 即可自动入撤销栈、刷新画布与标题。

高位深文档传入的是 `QImage::Format_RGBA64`。新操作若要保留位深，在函数开头补一个分支，用 `app.core.depth.to_float()` 取 float32 RGB/alpha，再用 `app.core.pixels` 或 NumPy 处理，最后 `depth.from_float()` 写回。8 位输入仍可沿用原来的 QImage 快路径。

```python
from PySide6.QtGui import QImage


def invert(image: QImage) -> QImage:
    image.invertPixels()   # 操作拿到的已经是副本
    return image


# 在主窗口里执行
window.apply_operation("反色", invert)
```

约定：

- **必须是纯函数且确定性**：命令只保存操作前快照，重做时会重新调用该函数；
- **不要原地修改共享状态**：虽然传入的是副本，也不要依赖文档对象；
- 失败时抛出异常即可——操作会先被验证，失败不会在撤销栈上留下坏条目。

### 把操作挂到菜单或工具栏

```python
action = window.actions.create(
    "edit.invert",
    "反色(&I)",
    slot=lambda: window.apply_operation("反色", invert),
    shortcut="Ctrl+I",
    status_tip="对当前图片反色",
)
window.actions.add("edit", "edit.invert")          # 追加到「编辑」菜单
window.actions.add_to_toolbar(toolbar, "edit.invert")
```

新动作的启用/禁用状态由功能模块自行维护；内置动作的启用逻辑在 `MainWindow._update_action_states()`。

### 添加一个 GPU 实现（可选）

新操作只需要先写 CPU 版本就能用。想让它吃到 GPU，再补两处：

```python
# 1) app/core/gpu_pipeline.py：加一段片元着色器 + 一个方法
_MY_OP = _COMMON + """
uniform float strength;
void main() {
    vec3 c = source_pixel();
    fragColor = vec4(c * strength, 1.0);
}
"""

class GpuPipeline:
    def my_op(self, image, strength: float) -> QImage:
        return self._render(_MY_OP, image, {"strength": strength})

# 2) app/core/pipeline.py：在 ImagePipeline 里分派，CPU 版本作为回退
    def my_op(self, image, strength: float):
        return self._call(GpuPipeline.my_op, image_ops.my_op, image, strength)
```

约定：

- 着色器里用 `source_pixel()` 取源像素（已处理上下翻转），用 `grey_level()` 取灰度（与 Qt 的线性光换算一致）；
- 采样必须配 `ClampToEdge`，否则边界会绕回对侧；
- 加一条与 CPU 版本逐像素比对的测试（写法见 `tests/test_pipeline.py`），差值应控制在 0–2。

### 添加画布工具

`CanvasView` 已经隔离好缩放、平移与坐标映射，`ui/crop.py` 与 `ui/text_tool.py` 是两个完整示例（选区框与可拖动/缩放/旋转的文字框）：

- 工具可以是视口子控件（如 `CropOverlay`）或 `QGraphicsItem`；子控件能直接使用普通 `QWidget` 按钮与光标；
- 用 `view_to_image()`、`image_to_view()`、`image_rect()` 在视口与图像坐标之间转换；
- 工具激活时拦截鼠标事件，画布的左键平移就不会启动；
- 完成后仍然通过 `apply_operation` 提交修改，自动获得撤销能力。

### 添加一个可编辑的 EXIF 字段

`app/core/exif.py` 里的 `TEXT_FIELDS` 同时驱动解析、编辑与对话框生成。加一条即可：

```python
TextField("lens_make", "镜头厂商", 0xA433, exif_ifd=True)  # LensMake
```

`ExifDialog` 会自动多出一行输入框，撤销、脏标记与保存写回都沿用现有流程。需要读写的标签如果不在 IFD0，把 `exif_ifd=True` 打开；注释类字段用 `comment=True`。

### 添加一种图像格式

解码器只负责把文件变成一张方向正确的 `QImage`。`module` 用来在不导入依赖的情况下判断可用性，缺失时过滤器会隐藏该格式，但拖放仍会给出安装提示：

```python
from pathlib import Path

from PySide6.QtGui import QImage

from app.core.formats import DecodeResult, Decoder, register_decoder


def load_myformat(path: Path) -> DecodeResult:
    image = QImage(str(path))  # 换成真正的解码调用
    return DecodeResult(image, orientation_applied=False, decoder="myformat")


register_decoder(
    Decoder(
        key="myformat",
        label="MYFMT 图片",
        suffixes=frozenset({".myfmt"}),
        load=load_myformat,
        module="myfmt_plugin",
        hint="pip install myfmt-plugin",
        priority=20,
    )
)
```

约定：

- 返回的像素最好已经摆正；应用了方向元数据时把 `orientation_applied` 设为 `True`，文档会把 EXIF 方向标记归一化，避免二次旋转。
- 同一后缀可以注册多个解码器，可用的优先，其余按 `priority` 排序。
- 解码失败抛异常即可，窗口会把异常文本显示在打开失败的提示里。

### 添加一种人脸检测器

人脸检测器和解码器一样是注册表：`app/core/faces.py` 里的 `FaceDetectorSpec` 描述「需要哪个可选模块」和「怎么检测」，`detect_faces()` 会挑可用的最高优先级实现，任何异常都退回下一级。内置了三级：SCRFD（`app/core/scrfd.py`，随程序打包）→ OpenCV Haar → 肤色检测器。`is_available` 字段可以承载比“是否装了某个模块”更复杂的判断（例如模型文件是否存在）。

```python
from app.core.faces import Face, FaceDetectorSpec, register_detector


def detect_mine(image) -> list[Face]:
    boxes = my_model.detect(image)  # [(x, y, w, h, confidence), ...]
    return [Face(rect=QRect(x, y, w, h), score=conf, detector="mine") for x, y, w, h, conf in boxes]


register_detector(
    FaceDetectorSpec(
        key="mine",
        label="我的模型",
        detect=detect_mine,
        module="my_face_model",
        hint="pip install my-face-model",
        priority=200,
    )
)
```

约定：

- 返回的 `rect` 必须落在图像范围内、长宽比接近 1:1；
- 函数抛出异常时，`detect_faces()` 会记录日志并尝试下一个检测器，所以不用担心模型加载失败；
- 测试里可以用 `detector="builtin"` 显式指定后端，保证结果不受机器上是否装了 OpenCV 影响。

### 添加一种压缩编码

编码器声明格式、后端、有损/无损模式及参数，压缩对话框会自动生成控件：

```python
from app.core.codecs import LOSSY, EncoderSpec, ModeSpec, ParamSpec, register_encoder

register_encoder(
    EncoderSpec(
        key="mycodec",
        label="MYCODEC",
        suffix=".myc",
        format_name="myc",
        modes=(
            ModeSpec(
                LOSSY,
                "有损压缩",
                (ParamSpec("quality", "质量", "int", 80, 1, 100),),
            ),
        ),
        backend="qt",  # QImageWriter；用 "pillow" 则交给 Pillow.save
        module="",
        hint="",
        priority=0,
    )
)
```

`backend` 目前支持 `"qt"` 与 `"pillow"`；如果新编码器需要其他库，在 `app/core/codecs.py` 的 `encode_image` 里增加一个分支即可，界面与参数校验无需改动。

### 相机配置 JSON

把文件放进用户数据目录下的 `camera_profiles/`（Windows 一般是
`%LOCALAPPDATA%\Rylin512\ImageEdit\camera_profiles`），下次打开 RAW 就会出现在「相机配置」中：

```json
{
  "name": "Canon R5 人像",
  "camera": "Canon EOS R5",
  "matrix": [
    [1.0, 0.0, 0.0],
    [0.0, 1.03, -0.03],
    [0.0, 0.02, 1.01]
  ],
  "exposure": 0.15
}
```

- `matrix` 是行主序 3×3，在解码后的线性 sRGB 上应用；`exposure` 以 EV 叠加（可省略）。
- `camera` 用来按 EXIF 相机型号自动预选，可省略。
- 这是 look 配置，不是 Adobe DCP/ICC 引擎；需要完整相机配置时请先在外部 RAW 软件里生成 16 位 TIFF 再打开。

### 添加自定义命令

如果操作不是「整图替换」（例如将来的图层增删），直接继承 `QUndoCommand` 并 `push` 到 `window.undo_stack` 即可。`ExifCommand` 就是一个例子：它保存编辑前后的完整元数据块。

## 打包与发布

打包只支持 Windows x64，需要 Python 3.12+。便携版脚本会在缺少时自行创建 `.venv`，安装包脚本复用同一个环境。

> 默认产物只包含基础依赖。要把 RAW / 扩展格式一起打进安装包，先在构建用的 `.venv` 中安装 `requirements-optional.txt`，再运行打包脚本；PyInstaller 会把这些可选的 Python 包一起收集。

### 便携版（免安装）

```powershell
powershell -ExecutionPolicy Bypass -File packaging\build.ps1
```

产物：

- `dist\ImageEdit\ImageEdit.exe` —— 免安装目录，双击启动；
- `dist\ImageEdit-portable.zip` —— 整个目录压缩，分发时用这个。

构建脚本会安装运行与打包依赖、按需生成图标、运行 PyInstaller（onedir，无控制台窗口），然后执行 `ImageEdit.exe --smoke-test`：启动 300ms 后正常退出，用来确认冻结后的 Qt 能加载。

### 安装包

先安装 [Inno Setup](https://jrsoftware.org/isinfo.php)（只需一次）：

```powershell
winget install -e --id JRSoftware.InnoSetup
```

然后：

```powershell
powershell -ExecutionPolicy Bypass -File packaging\build_installer.ps1
```

产物：`dist\ImageEdit-Setup-<版本>.exe`。

- 版本号从 `app.__version__` 读取，安装包与 `pyproject.toml` 共用同一来源；
- 默认按当前用户安装到 `%LOCALAPPDATA%\Programs\Image Edit`，不需要管理员权限；
- 创建开始菜单快捷方式，桌面图标可选；
- 安装向导在可用时提供简体中文。

> 打包后的 exe 未做代码签名，首次运行可能触发 Windows SmartScreen。正式分发需要代码签名证书。

## 开发检查与 CI

提交前在本地运行与 CI 等价的检查：

```bash
pip install -r requirements-dev.txt
black --check .
ruff check .
pytest -q
python -m compileall app scripts tests
```

`black` 与 `ruff` 的版本固定在 `requirements-lint.txt`，与 CI 完全一致；格式配置（行宽 100、目标 Python 3.12）在 `pyproject.toml` 中。

CI 在推送到 `main` 或向 `main` 提 PR 时运行四个任务：

| 任务 | 内容 |
|---|---|
| `lint` | `black --check .`、`ruff check .` |
| `test` | 在 Qt `offscreen` 平台上运行 `pytest -q`（安装最小 Qt 运行库） |
| `build` | `compileall` 检查语法 + `pip install --no-deps .` 校验包元数据 |
| `package-windows` | Windows 上构建便携版与安装包，冒烟测试后上传 Artifact `image-edit-windows` |

### 分支保护

仓库启用了作用域为 `main` 的 ruleset `ci`：

- 禁止删除分支与强推（`deletion`、`non_fast_forward`）；
- 必须先开 PR 才能合并，**要求 0 个 Approve**；
- 必需的检查为 `lint`、`test`、`build`，且要求分支与 `main` 保持最新（strict）。

因此标准流程是：

```bash
git switch -c feat/my-change
# ... 修改 ...
git commit -m "..."
git push -u origin feat/my-change
gh pr create --base main --fill
# 等 lint / test / build 变绿后合并
```

## 常见问题

**首次启动为什么很慢？**

第一次运行需要创建虚拟环境并下载 PySide6 及其依赖（数百 MB），耗时取决于网络。之后启动只做一次依赖哈希比对。可先运行 `run.bat --prepare-only` 把环境准备好。

**保存后图片元数据为什么丢了？**

所有保存都是重新编码，EXIF、ICC、XMP 等元数据不会写回；JPEG 与 WebP 还是有损格式（JPEG 默认质量 92）。这是为了保持实现简单、跨平台一致——需要保留元数据的导出选项在路线图中。

**另存为 JPEG 时提示透明通道会丢失，是什么情况？**

JPEG 不支持 alpha。保存带透明区域的图片为 `.jpg` 前会先确认；选择取消不会写入任何文件。

**打开 GIF 只有第一帧？**

当前只读取第一帧，动图编辑与导出尚未支持。

**撤销多了内存会涨吗？**

会。每步保存一张完整的「操作前」快照，超大图片连续编辑时占用与步数成正比，最多 20 步。保存会把撤销栈标记为「干净」但不会清空历史；打开新图才会清空。

**程序崩溃或报错后去哪里看日志？**

日志位于系统应用数据目录下的 `logs/app.log`：Windows 为 `%LOCALAPPDATA%\Rylin512\ImageEdit\logs\app.log`，其他平台为 Qt `AppLocalDataLocation` 指向的目录（通常在 `~/.local/share` 下）。未捕获的异常会弹窗并把完整堆栈写进该文件。

**打包后的 exe 启动失败怎么办？**

先在命令行运行 `ImageEdit.exe --smoke-test` 看退出码；再检查解压是否完整（onedir 产物缺少 Qt 插件目录时会启动失败）。CI 的 `package-windows` 任务也会在打包后自动做同样的冒烟测试。

**为什么 Windows 提示「Windows 已保护你的电脑」？**

exe 未签名。可点击「更多信息 → 仍要运行」，或自行构建；正式分发请使用代码签名证书。

## 已知限制

- 普通保存会重新编码图片：JPEG、WebP 为有损格式（JPEG 质量 92）；「压缩导出」可以自定义质量与无损参数。EXIF 会写回 JPEG / PNG / WebP，ICC 与 XMP 仍不会保留；TIFF 与 BMP 可以读取 EXIF，但保存时不写入。
- RAW 解码依赖可选的 rawpy/libraw，输出 16 位 sRGB；相机配置文件、镜头校正与高级降噪不会应用，也没有 32 位线性/ProPhoto 工作流。RAW 只能导出为普通格式，不能写回 RAW。
- 工作容器是 16 位整数，运算在 float32 上完成；没有选择全程 32 位浮点存储（HDR/EXR 工作流需要另加格式与色调映射）。
- 更多容器格式依赖可选 Pillow 或对应插件；未安装时对应文件无法打开。文档自身的「保存/另存为」仍只写 Qt 格式，扩展格式通过「压缩导出」写出。
- 压缩体积估算与最终导出都会在界面线程完整编码一次；超大图片或 WebP 高压缩强度下可能停顿数秒。
- 加载时按 EXIF 方向自动旋转，方向标记会归为 1；内嵌缩略图（IFD1）在重写 EXIF 时丢弃。
- JPEG 不支持透明通道，保存前会提示确认。
- 动图（GIF/WebP）只加载第一帧。
- 撤销栈最多 20 步，每步保存一张完整快照；16 位快照是 8 位的两倍，12 MP 图连续编辑时内存增长更明显。
- 图片加载是同步的，超大文件会短暂阻塞界面。
- 「导出为指定大小」固定输出 JPEG；最低质量仍超过目标体积时会提示先缩小尺寸。
- 文字框在确认后会烘焙进图片：撤销会移除整段文字，之后不能只调整其中某几个属性；需要改样式时请撤销后重新添加。
- 只有 Windows 有打包脚本与 CI 产物；Linux/macOS 以源码运行为主。
- 16 位 GPU 依赖 RGBA16 纹理、RGBA16 FBO 与 `glReadPixels` 的缓冲区绑定；个别驱动/绑定不支持时会自动回退 NumPy float32 CPU，此时大图调色会慢一些。
- RAW 相机配置是线性 sRGB 的矩阵/曝光 look，不解析 Adobe DCP 或 ICC 相机配置文件，也没有相机/镜头校正数据库。
- 16 位文档的几何与缩放也走 NumPy（双线性），与 8 位路径的 Qt 平滑缩放不是逐像素相同，但保持位深。
- GPU 管线覆盖色彩、降噪、均衡化、打码与 16 位纹理；旋转、镜像、裁剪、缩放、文字、按体积导出仍在 CPU，因此这几步在大图上仍受内存带宽或编码速度限制。
- OpenGL 上下文不可用（远程桌面、虚拟机、旧驱动、无头环境）时自动回退软件渲染，此时 12 MP 上的降噪与调色会明显变慢。
- 色彩预览期间画布显示的是缩小副本，确定后才写入全分辨率结果；高倍率下预览会略软。

## 路线图

1. 画布交互工具框架（画笔、形状、取色）
2. 画布尺寸调整与画布旋转
3. 图层管理
4. 撤销/重做粒度优化（增量快照）
5. PNG / JPEG / WebP 导出选项（质量、元数据保留）
6. 最近文件、剪贴板粘贴、异步加载
7. 代码签名与自动发布

## 安全说明

- 这是一个纯本地桌面程序，运行时不联网；唯一的网络行为是首次启动时通过 `pip` 安装依赖。
- 窗口几何、工具栏位置与上次打开目录通过 `QSettings` 保存（Windows 上位于注册表 `HKCU\Software\Rylin512\ImageEdit`）；日志写入本地应用数据目录，不上传。
- 程序会打开用户选择的任意图片文件，解码由 Qt 图像插件完成；请保持 PySide6 / Qt 为较新版本，不要打开来源不明的超大图片。
- 打包产物未签名，分发时可能触发 SmartScreen 或杀毒软件告警；请只使用本仓库 CI 产物或自行构建。

## 贡献

欢迎通过 [Issues](https://github.com/Rylin512/image-edit/issues) 反馈问题。提交改动前请：

1. 基于 `main` 新建分支；
2. 运行 `black --check .`、`ruff check .`、`pytest -q`；
3. 涉及界面或交互的改动，补充或更新 `tests/` 中的用例；
4. 提交 PR，等待 `lint`、`test`、`build` 变绿后合并（不需要 Approve）。

## 许可证

本项目使用 [MIT License](LICENSE)。
