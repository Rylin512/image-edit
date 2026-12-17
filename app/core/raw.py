"""RAW decode options and camera look profiles.

Profiles are small JSON files with an optional linear-sRGB 3x3 matrix and an
exposure offset. They are applied to the 16-bit linearised image after libraw
has demosaiced and white-balanced it, so they can carry a camera- or
lens-specific colour signature without shipping a full DCP engine.
"""

from __future__ import annotations

import json
import logging
import math
import re
from dataclasses import dataclass
from pathlib import Path

import numpy as np

logger = logging.getLogger(__name__)

# Exposure is expressed in stops; beyond ±5 the result is pure black or white.
MAX_EXPOSURE = 5.0

IDENTITY_MATRIX = (1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0)
WHITE_BALANCE_MODES = (
    ("camera", "相机原值"),
    ("auto", "自动"),
    ("daylight", "日光"),
)
DEMOSAIC_ALGORITHMS = (
    ("AHD", "AHD"),
    ("DCB", "DCB"),
    ("DHT", "DHT"),
    ("VNG", "VNG"),
    ("PPG", "PPG"),
    ("LINEAR", "线性"),
)


def _to_linear(values: np.ndarray) -> np.ndarray:
    return np.where(values <= 0.04045, values / 12.92, ((values + 0.055) / 1.055) ** 2.4)


def _to_srgb(values: np.ndarray) -> np.ndarray:
    values = np.clip(values, 0.0, 1.0)
    return np.where(values <= 0.0031308, values * 12.92, 1.055 * values ** (1 / 2.4) - 0.055)


@dataclass(frozen=True)
class CameraProfile:
    name: str
    matrix: tuple[float, ...] = IDENTITY_MATRIX
    exposure: float = 0.0
    camera: str = ""
    source: str = ""

    @property
    def is_identity(self) -> bool:
        return self.matrix == IDENTITY_MATRIX and self.exposure == 0.0

    def safe_exposure(self) -> float:
        """The exposure clamped and guaranteed finite, for direct construction."""
        exposure = float(self.exposure)
        if not math.isfinite(exposure):
            return 0.0
        return max(-MAX_EXPOSURE, min(MAX_EXPOSURE, exposure))

    @classmethod
    def from_dict(cls, payload: dict, *, source: str = "") -> CameraProfile:
        matrix = payload.get(
            "matrix",
            [list(IDENTITY_MATRIX[0:3]), list(IDENTITY_MATRIX[3:6]), list(IDENTITY_MATRIX[6:9])],
        )
        rows = [list(map(float, row)) for row in matrix]
        if len(rows) != 3 or any(len(row) != 3 for row in rows):
            raise ValueError("camera profile matrix must be 3x3")
        if not all(math.isfinite(value) for row in rows for value in row):
            raise ValueError("camera profile matrix must contain finite numbers")
        name = str(payload.get("name") or Path(source).stem or "未命名配置")
        exposure = float(payload.get("exposure", 0.0))
        # A non-finite exposure slips through the clamp in RawOptions (min/max
        # with NaN keeps one bound) and then multiplies every pixel, turning the
        # photo pure black or pure white with no error to explain it.
        if not math.isfinite(exposure):
            raise ValueError("camera profile exposure must be a finite number")
        return cls(
            name=name,
            matrix=tuple(value for row in rows for value in row),
            exposure=exposure,
            camera=str(payload.get("camera", "")),
            source=source,
        )

    def apply(self, rgb16: np.ndarray) -> np.ndarray:
        """Apply the matrix and exposure in linear sRGB, returning uint16 RGB."""
        if self.is_identity:
            return rgb16
        values = np.asarray(rgb16, dtype=np.float32) / 65535.0
        linear = _to_linear(values)
        matrix = np.asarray(self.matrix, dtype=np.float32).reshape(3, 3)
        linear = linear @ matrix.T
        exposure = self.safe_exposure()
        if exposure:
            linear = linear * (2.0**exposure)
        srgb = _to_srgb(linear)
        return np.rint(srgb * 65535.0).astype(np.uint16)


@dataclass(frozen=True)
class RawOptions:
    white_balance: str = "camera"
    exposure: float = 0.0
    demosaic: str = "AHD"
    profile: CameraProfile | None = None
    no_auto_bright: bool = False

    def normalised(self) -> RawOptions:
        wb = self.white_balance if self.white_balance in dict(WHITE_BALANCE_MODES) else "camera"
        algorithm = self.demosaic if self.demosaic in dict(DEMOSAIC_ALGORITHMS) else "AHD"
        exposure = float(self.exposure)
        if not math.isfinite(exposure):
            exposure = 0.0
        exposure = max(-MAX_EXPOSURE, min(MAX_EXPOSURE, exposure))
        return RawOptions(wb, exposure, algorithm, self.profile, self.no_auto_bright)


def profile_directory() -> Path:
    """The user-writable directory scanned for ``*.json`` camera profiles."""
    from app.utils.paths import app_data_dir

    path = app_data_dir() / "camera_profiles"
    path.mkdir(parents=True, exist_ok=True)
    return path


def load_profile_file(path: str | Path) -> CameraProfile:
    target = Path(path)
    payload = json.loads(target.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("camera profile must be a JSON object")
    return CameraProfile.from_dict(payload, source=str(target))


def load_profiles(directory: str | Path | None = None) -> list[CameraProfile]:
    """Load every valid profile from ``directory`` (or the user profile dir)."""
    target = Path(directory) if directory is not None else profile_directory()
    if not target.is_dir():
        return []
    profiles: list[CameraProfile] = []
    for path in sorted(target.glob("*.json")):
        try:
            profiles.append(load_profile_file(path))
        except (OSError, ValueError, TypeError) as exc:
            logger.warning("Ignoring invalid camera profile: %s (%s)", path, exc)
    return profiles


def matching_profile(profiles: list[CameraProfile], camera: str) -> CameraProfile | None:
    """First profile whose camera hint matches ``camera`` (case-insensitive).

    Tokens are compared so "Canon R5" still matches "Canon EOS R5".
    """
    hint = camera.strip().lower()
    if not hint:
        return None
    hint_tokens = set(re.findall(r"[a-z0-9]+", hint))
    for profile in profiles:
        profile_camera = profile.camera.strip().lower()
        if not profile_camera:
            continue
        tokens = set(re.findall(r"[a-z0-9]+", profile_camera))
        if profile_camera in hint or hint in profile_camera or (tokens and tokens <= hint_tokens):
            return profile
    return None
