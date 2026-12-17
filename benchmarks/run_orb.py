"""ORB feature-matching robustness evaluation.

Run from the project root:

    python benchmarks/run_orb.py [dataset-dir]

Reports, per transformation, how often ORB + RANSAC finds a confident
correspondence. Unlike block hashing this keeps working for crops, rotations
and mirrors, which is exactly the gap the block benchmark exposes.
"""

from __future__ import annotations

import sys
from pathlib import Path
from statistics import mean

from PySide6.QtCore import QBuffer, QIODevice, QRect, Qt
from PySide6.QtGui import QImage, QTransform

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.core.similarity import available, match_images  # noqa: E402

EXTENSIONS = {".png", ".jpg", ".jpeg", ".bmp", ".webp", ".tif", ".tiff"}
TRANSFORMS = ("none", "jpeg70", "crop10", "rot90", "mirror", "half")


def find_images(dataset: str | None) -> list[Path]:
    candidates = []
    if dataset:
        candidates.append(Path(dataset))
    candidates += [
        ROOT / "benchmarks" / "datasets" / "kodak",
        ROOT / "tests" / "data" / "faces" / "portraits",
    ]
    for folder in candidates:
        if folder.is_dir():
            images = sorted(p for p in folder.iterdir() if p.suffix.lower() in EXTENSIONS)
            if images:
                return images
    raise SystemExit("no images found; pass a dataset directory")


def transformed(image: QImage, kind: str) -> QImage:
    if kind == "none":
        return image
    if kind == "jpeg70":
        buffer = QBuffer()
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        image.save(buffer, "JPEG", 70)
        data = bytes(buffer.data())
        buffer.close()
        return QImage.fromData(data, "JPEG")
    if kind == "crop10":
        dx, dy = image.width() // 10, image.height() // 10
        return image.copy(QRect(dx, dy, image.width() - 2 * dx, image.height() - 2 * dy))
    if kind == "rot90":
        return image.transformed(QTransform().rotate(90))
    if kind == "mirror":
        return image.transformed(
            QTransform().scale(-1, 1), Qt.TransformationMode.FastTransformation
        )
    if kind == "half":
        return image.scaled(
            max(1, image.width() // 2),
            max(1, image.height() // 2),
            Qt.AspectRatioMode.IgnoreAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
    raise ValueError(kind)


def main() -> int:
    if not available():
        print("OpenCV is not installed; run: pip install -r requirements-optional.txt")
        return 1

    images = find_images(sys.argv[1] if len(sys.argv) > 1 else None)
    print(f"dataset: {images[0].parent}  images: {len(images)}")
    print("backend: ORB + BFMatcher + RANSAC (confidence: >=20 inliers, >=15%)\n")
    print("| transform | match rate | mean inliers |")
    print("|---|---:|---:|")
    for kind in TRANSFORMS:
        results = []
        for path in images:
            original = QImage(str(path))
            results.append(match_images(original, transformed(original, kind)))
        confident = sum(1 for result in results if result is not None and result.confident)
        inliers = [result.inliers for result in results if result is not None]
        average = f"{mean(inliers):.0f}" if inliers else "-"
        print(f"| {kind} | {confident / len(results):.0%} | {average} |")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
