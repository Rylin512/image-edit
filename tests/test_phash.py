from __future__ import annotations

from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QColor, QImage, QTransform

from app.core.phash import (
    BlockMatch,
    best_distances,
    best_orientation_distance,
    block_hashes,
    filter_consistent_matches,
    hamming_distance,
    match_blocks,
    near_duplicate_groups,
    phash,
    suggest_threshold,
)


def gradient_image(width: int = 64, height: int = 64) -> QImage:
    image = QImage(width, height, QImage.Format.Format_RGB32)
    for y in range(height):
        for x in range(width):
            image.setPixelColor(x, y, QColor((x * 4) % 256, (y * 4) % 256, 128))
    return image


def stripe_image(width: int = 64, height: int = 64) -> QImage:
    image = QImage(width, height, QImage.Format.Format_RGB32)
    for y in range(height):
        for x in range(width):
            tone = 255 if (x // 8) % 2 == 0 else 0
            image.setPixelColor(x, y, QColor(tone, tone, tone))
    return image


def test_identical_images_share_the_hash() -> None:
    image = gradient_image()
    assert hamming_distance(phash(image), phash(image)) == 0


def test_different_images_differ() -> None:
    assert hamming_distance(phash(gradient_image()), phash(stripe_image())) > 0


def test_hash_is_stable_after_lossless_round_trip(tmp_path) -> None:
    image = gradient_image()
    path = tmp_path / "gradient.png"
    assert image.save(str(path))
    reloaded = QImage(str(path))
    assert not reloaded.isNull()
    assert hamming_distance(phash(image), phash(reloaded)) == 0


def test_block_hashes_stay_inside_the_image() -> None:
    image = gradient_image(96, 96)
    blocks = block_hashes(image, grid=6)
    assert blocks
    for block in blocks:
        assert image.rect().contains(block.rect)


def test_identical_images_match_every_block() -> None:
    image = gradient_image(96, 96)
    blocks = block_hashes(image, grid=6)
    matches = match_blocks(blocks, blocks, threshold=10)
    assert len(matches) == len(blocks)


def test_jpeg_copy_matches_most_blocks(tmp_path) -> None:
    image = stripe_image(128, 128)
    path = tmp_path / "stripes.jpg"
    assert image.save(str(path), "JPEG", 90)
    reloaded = QImage(str(path))
    assert not reloaded.isNull()
    source = block_hashes(image, grid=8)
    target = block_hashes(reloaded, grid=8)
    matches = match_blocks(source, target, threshold=10)
    assert len(matches) / len(source) > 0.8


def test_unrelated_images_match_fewer_blocks() -> None:
    image = gradient_image(96, 96)
    other = stripe_image(96, 96)
    same = match_blocks(block_hashes(image), block_hashes(image), 10)
    different = match_blocks(block_hashes(image), block_hashes(other), 10)
    assert len(different) < len(same)


def test_orientation_variants_find_a_rotated_copy() -> None:
    image = gradient_image(96, 96)
    rotated = image.transformed(QTransform().rotate(90))
    distance, _ = best_orientation_distance(image, rotated)
    assert distance <= 4


def test_orientation_variants_find_a_mirrored_copy() -> None:
    image = gradient_image(96, 96)
    mirrored = image.transformed(
        QTransform().scale(-1, 1), Qt.TransformationMode.FastTransformation
    )
    distance, _ = best_orientation_distance(image, mirrored)
    assert distance <= 4


def test_near_duplicate_groups_pairs_close_hashes() -> None:
    first = phash(gradient_image())
    second = first ^ 0b1
    other = phash(stripe_image())
    groups = near_duplicate_groups([first, second, other], threshold=5)
    assert any(sorted(group) == [0, 1] for group in groups)


def test_filter_consistent_matches_keeps_the_dominant_translation() -> None:
    matches = [
        BlockMatch(QRect(0, 0, 10, 10), QRect(20, 20, 10, 10), 0),
        BlockMatch(QRect(10, 0, 10, 10), QRect(30, 20, 10, 10), 0),
        BlockMatch(QRect(0, 10, 10, 10), QRect(60, 70, 10, 10), 20),
    ]
    kept = filter_consistent_matches(matches, tolerance=4)
    assert len(kept) == 2


def test_best_distances_is_zero_for_identical_images() -> None:
    image = gradient_image(96, 96)
    blocks = block_hashes(image, grid=6)
    assert best_distances(blocks, blocks) == [0] * len(blocks)


def test_suggest_threshold_splits_two_clusters() -> None:
    distances = [0, 1, 2] * 10 + [20, 21, 22] * 10
    threshold = suggest_threshold(distances)
    assert 5 <= threshold <= 19
