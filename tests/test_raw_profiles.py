from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from app.core.raw import (
    CameraProfile,
    RawOptions,
    load_profile_file,
    load_profiles,
    matching_profile,
)


def sample_rgb() -> np.ndarray:
    return np.array(
        [
            [[65535, 0, 0], [0, 65535, 0]],
            [[0, 0, 65535], [13107, 26214, 39321]],
        ],
        dtype=np.uint16,
    )


def test_identity_profile_is_a_no_op() -> None:
    rgb = sample_rgb()
    assert CameraProfile("identity").apply(rgb) is rgb


def test_matrix_swaps_the_red_and_green_channels() -> None:
    profile = CameraProfile(
        "swap",
        matrix=(0.0, 1.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0),
    )

    result = profile.apply(sample_rgb())

    assert tuple(result[0, 0]) == (0, 65535, 0)
    assert tuple(result[0, 1]) == (65535, 0, 0)


def test_positive_exposure_brightens_without_clipping_the_midtones() -> None:
    rgb = np.full((1, 1, 3), 13107, dtype=np.uint16)

    brighter = CameraProfile("ev", exposure=1.0).apply(rgb)

    assert int(brighter[0, 0, 0]) > int(rgb[0, 0, 0])
    assert int(brighter[0, 0, 0]) < 65535


def test_non_finite_exposure_cannot_black_out_the_photo() -> None:
    """A broken profile must not multiply every pixel into NaN."""
    rgb = np.full((2, 2, 3), 30000, dtype=np.uint16)

    for exposure in (float("nan"), float("inf"), float("-inf")):
        assert int(CameraProfile("bad", exposure=exposure).apply(rgb).min()) == 30000


def test_profile_from_dict_rejects_non_finite_fields() -> None:
    with pytest.raises(ValueError):
        CameraProfile.from_dict({"exposure": float("nan")})
    with pytest.raises(ValueError):
        CameraProfile.from_dict({"matrix": [[float("nan"), 0, 0], [0, 1, 0], [0, 0, 1]]})


def test_profile_json_round_trip_and_validation(tmp_path: Path) -> None:
    path = tmp_path / "camera.json"
    path.write_text(
        json.dumps(
            {
                "name": "Studio",
                "camera": "Canon EOS R5",
                "matrix": [[1, 0, 0], [0, 1, 0], [0, 0, 1]],
                "exposure": 0.4,
            }
        ),
        encoding="utf-8",
    )

    profile = load_profile_file(path)
    assert profile.name == "Studio"
    assert profile.camera == "Canon EOS R5"
    assert profile.exposure == pytest.approx(0.4)

    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"matrix": [[1, 0], [0, 1]]}), encoding="utf-8")
    with pytest.raises(ValueError):
        load_profile_file(bad)


def test_load_profiles_skips_broken_files(tmp_path: Path) -> None:
    (tmp_path / "good.json").write_text(json.dumps({"name": "Good"}), encoding="utf-8")
    (tmp_path / "broken.json").write_text("{not json", encoding="utf-8")

    profiles = load_profiles(tmp_path)

    assert [profile.name for profile in profiles] == ["Good"]


def test_matching_profile_uses_the_camera_hint() -> None:
    profiles = [CameraProfile("A", camera="Nikon Z8"), CameraProfile("B", camera="Canon R5")]

    assert matching_profile(profiles, "Canon EOS R5").name == "B"
    assert matching_profile(profiles, "") is None


def test_raw_options_are_clamped_and_validated() -> None:
    options = RawOptions("auto", 99.0, "NOPE").normalised()

    assert options.white_balance == "auto"
    assert options.exposure == 5.0
    assert options.demosaic == "AHD"
