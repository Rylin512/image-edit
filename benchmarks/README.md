# benchmarks

最小可跑的算法评测脚本，用来给课程报告提供**量化数据**，而不是只放截图。

## 数据集

脚本按以下顺序找图，找到即用：

1. 命令行传入的目录：`python benchmarks/run_phash.py D:\datasets\kodak`
2. `benchmarks/datasets/kodak/`（推荐放 Kodak 24 张）
3. `tests/data/faces/portraits/`（仓库自带 49 张，兜底用）

数据集不要提交进仓库，`benchmarks/datasets/` 已在 `.gitignore` 里忽略。

## 运行

在项目根目录、已装好依赖的虚拟环境里：

```bash
python benchmarks/run_phash.py
python benchmarks/run_orb.py
```

Windows 下也可以直接用项目的 venv：

```powershell
.\.venv\Scripts\python.exe benchmarks\run_phash.py
```

## 评测内容

### `run_phash.py` —— 感知哈希鲁棒性

对每张图计算 64 位 DCT 感知哈希，再对变换后的图重算，统计汉明距离：

| 变换 | 含义 |
|---|---|
| `jpeg90/70/50` | 不同质量重编码 |
| `half` | 缩小到一半 |
| `crop10` | 四周各裁 10% |
| `bright` | 整体提亮 8 |

- **same-rate**：距离 ≤ 阈值（默认 10 bit）的比例，越高越鲁棒。
- **block-match**：把图切成 8×8 块分别算哈希后，能匹配上的块比例——用来衡量"区域定位"的效果。
- **false-positive**：不同图片之间被判为"相同"的比例，越低越好。

> 观察：`crop10` 下全局哈希和分块匹配都会失效（块的空间对齐被打乱）。
> 这是分块哈希的固有限制，也是下一步引入 ORB 特征点匹配的动机。

### `run_orb.py` —— 特征点匹配鲁棒性

用 ORB + BFMatcher + RANSAC 估计几何关系，统计每种变换下「找到可信对应」的比例：

| 变换 | 含义 |
|---|---|
| `none` | 原图 |
| `jpeg70` | JPEG 重编码 |
| `crop10` | 四周各裁 10% |
| `rot90` | 旋转 90° |
| `mirror` | 水平镜像 |
| `half` | 缩小一半 |

- **match rate**：`inliers >= 20` 且 `inliers/matched >= 15%` 的比例；
- **mean inliers**：平均内点数，越高越可靠。

> 预期：`crop10` 和 `rot90` 在 `run_phash.py` 里是 0%，但在 `run_orb.py` 里应该接近 100%。

## 写进报告的建议

1. 先放一张鲁棒性表格（脚本直接输出 Markdown）；
2. 再放 2–3 张典型成功/失败案例图；
3. 讨论裁剪为何失效（pHash 不具备裁剪不变性），以及如何改进。

## 后续扩展

- 把模块接进主界面（`图像 → 相似图检测`，已实现）；
- 感知哈希加"扫描文件夹找重复图"的界面（已实现）；
- 用 Kodak 24 跑标准实验，加 matplotlib 画曲线。
