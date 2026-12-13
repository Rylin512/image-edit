"""Minimal perceptual-hash robustness evaluation.

Run from the project root:

    python benchmarks/run_phash.py [dataset-dir]

The dataset defaults to ``benchmarks/datasets/kodak`` when present, otherwise
the portraits shipped with the test suite are used so the script always runs.

Output is a Markdown table: for each transformation, how often the hash of the
transformed image stays within ``THRESHOLD`` bits of the original.
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
from PySide6.QtCore import QBuffer, QIODevice, QRect, Qt
from PySide6.QtGui import QImage, QTransform

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.core.phash import (  # noqa: E402
    block_hashes,
    filter_consistent_matches,
    hamming_distance,
    match_blocks,
    orientation_variants,
    phash,
)

THRESHOLD = 10  # bits; a distance at or below this counts as "same image"
EXTENSIONS = {".png", ".jpg", ".jpeg", ".bmp", ".webp", ".tif", ".tiff"}
TRANSFORMS = ("jpeg90", "jpeg70", "jpeg50", "half", "crop10", "rot90", "mirror", "bright")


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


def encode(image: QImage, fmt: str, quality: int) -> QImage:
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, fmt, quality)
    data = bytes(buffer.data())
    buffer.close()
    return QImage.fromData(data, fmt)


def brighten(image: QImage, delta: int = 8) -> QImage:
    rgba = image.convertToFormat(QImage.Format.Format_RGBA8888)
    height, width = rgba.height(), rgba.width()
    raw = np.frombuffer(rgba.constBits(), dtype=np.uint8).reshape(height, rgba.bytesPerLine())
    arr = raw[:, : width * 4].reshape(height, width, 4).astype(np.int16)
    arr[..., :3] = np.clip(arr[..., :3] + delta, 0, 255)
    out = arr.astype(np.uint8)
    return QImage(out.data, width, height, width * 4, QImage.Format.Format_RGBA8888).copy()


def transformed(image: QImage, kind: str) -> QImage:
    if kind.startswith("jpeg"):
        return encode(image, "JPEG", int(kind[-2:]))
    if kind == "half":
        return image.scaled(
            max(1, image.width() // 2),
            max(1, image.height() // 2),
            Qt.AspectRatioMode.IgnoreAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
    if kind == "crop10":
        dx, dy = image.width() // 10, image.height() // 10
        return image.copy(QRect(dx, dy, image.width() - 2 * dx, image.height() - 2 * dy))
    if kind == "rot90":
        return image.transformed(QTransform().rotate(90))
    if kind == "mirror":
        return image.transformed(
            QTransform().scale(-1, 1), Qt.TransformationMode.FastTransformation
        )
    if kind == "bright":
        return brighten(image)
    raise ValueError(kind)


def block_match_ratio(first: QImage, second: QImage, grid: int = 8) -> float:
    """Fraction of first-image patches that match, with translation filtering.

    The consistency filter assumes a pure translation, so it only applies when
    both images share the same size; scaled copies keep their raw matches.
    """
    source = block_hashes(first, grid=grid, overlap=False)
    target = block_hashes(second, grid=grid, overlap=False)
    if not source or not target:
        return 0.0
    matches = match_blocks(source, target, THRESHOLD)
    if first.size() == second.size():
        matches = filter_consistent_matches(matches)
    return len(matches) / len(source)


def main() -> int:
    images = find_images(sys.argv[1] if len(sys.argv) > 1 else None)
    print(f"dataset: {images[0].parent}  images: {len(images)}")
    print(f"threshold: {THRESHOLD} bits (64-bit hash)\n")

    originals = [QImage(str(path)) for path in images]
    base = [phash(image) for image in originals]
    base_variants = [orientation_variants(image) for image in originals]

    print("| transform | mean distance | same-rate | orientation-aware | block-match |")
    print("|---|---:|---:|---:|---:|")
    for kind in TRANSFORMS:
        variants = [transformed(image, kind) for image in originals]
        distances = [
            hamming_distance(hash_value, phash(variant))
            for hash_value, variant in zip(base, variants)
        ]
        same = sum(1 for distance in distances if distance <= THRESHOLD) / len(distances)
        mean = float(np.mean(distances))
        oriented = [
            min(
                hamming_distance(first_digest, second_digest)
                for first_digest in base_variants[index]
                for second_digest in orientation_variants(variants[index])
            )
            for index in range(len(images))
        ]
        oriented_rate = sum(1 for distance in oriented if distance <= THRESHOLD) / len(oriented)
        block_mean = float(
            np.mean(
                [
                    block_match_ratio(original, variant)
                    for original, variant in zip(originals, variants)
                ]
            )
        )
        print(f"| {kind} | {mean:.1f} | {same:.0%} | {oriented_rate:.0%} | {block_mean:.0%} |")

    # False positives: different images should not collide.
    limit = min(20, len(images))
    pairs = 0
    false_pairs = 0
    for i in range(limit):
        for j in range(i + 1, limit):
            pairs += 1
            if hamming_distance(base[i], base[j]) <= THRESHOLD:
                false_pairs += 1
    print(f"\nfalse-positive rate on {pairs} distinct pairs: {false_pairs / pairs:.1%}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
