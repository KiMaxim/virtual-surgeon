"""MediaPipe Pose wrapper: camera frame in, ArmObservation for one arm out.

Feed raw (non-mirrored) camera frames. MediaPipe's left/right are the person's anatomical
sides; mirroring is for display only.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Protocol

import cv2
import mediapipe as mp
import numpy as np
from mediapipe.tasks.python.core.base_options import BaseOptions
from mediapipe.tasks.python.vision import pose_landmarker  # pyright: ignore[reportAttributeAccessIssue]  (no stub)
from mediapipe.tasks.python.vision.core.vision_task_running_mode import VisionTaskRunningMode

from virtual_surgeon.domain.elbow.checks import ArmObservation, Keypoint

log = logging.getLogger(__name__)

# MediaPipe Pose landmark indices.
_NOSE = 0
_IDX = {
    "left": {"ear": 7, "shoulder": 11, "elbow": 13, "wrist": 15, "hip": 23},
    "right": {"ear": 8, "shoulder": 12, "elbow": 14, "wrist": 16, "hip": 24},
}


class _Landmark(Protocol):
    x: float
    y: float
    z: float
    visibility: float | None


def observation_from_landmarks(
    landmarks: Sequence[_Landmark],
    world: Sequence[_Landmark] | None,
    side: str,
    frame_w: int,
    frame_h: int,
) -> ArmObservation:
    near, far = _IDX[side], _IDX["left" if side == "right" else "right"]

    def kp(i: int) -> Keypoint:
        lm = landmarks[i]
        # Normalised coords are scaled per axis; convert to pixels so angles are not distorted.
        return Keypoint(x=lm.x * frame_w, y=lm.y * frame_h, visibility=lm.visibility or 0.0)

    angle_3d = None
    if world is not None:
        angle_3d = _angle_3d(world[near["shoulder"]], world[near["elbow"]], world[near["wrist"]])

    return ArmObservation(
        shoulder=kp(near["shoulder"]),
        elbow=kp(near["elbow"]),
        wrist=kp(near["wrist"]),
        far_shoulder=kp(far["shoulder"]),
        far_elbow=kp(far["elbow"]),
        nose=kp(_NOSE),
        ear=kp(near["ear"]),
        angle_3d=angle_3d,
        frame_w=frame_w,
        frame_h=frame_h,
        hip=kp(near["hip"]),
    )


def _angle_3d(a: _Landmark, b: _Landmark, c: _Landmark) -> float | None:
    v1 = (a.x - b.x, a.y - b.y, a.z - b.z)
    v2 = (c.x - b.x, c.y - b.y, c.z - b.z)
    n1, n2 = math.sqrt(sum(x * x for x in v1)), math.sqrt(sum(x * x for x in v2))
    if n1 == 0.0 or n2 == 0.0:
        return None
    cos_theta = sum(p * q for p, q in zip(v1, v2, strict=True)) / (n1 * n2)
    return math.degrees(math.acos(max(-1.0, min(1.0, cos_theta))))


class MediaPipePoseEstimator:
    """Runs MediaPipe PoseLandmarker in video mode (needs increasing timestamps)."""

    def __init__(self, model_path: Path, cpu_model_path: Path | None = None) -> None:
        """Runs `model_path` on the GPU (Metal); if the GPU can't be used, `cpu_model_path` (or the same model) on the
        CPU. Heavy is too slow on the CPU for 30 fps (55 ms per frame on the M3), so the CPU gets the full model."""
        self.description = ""
        try:
            self._landmarker = self._create(Path(model_path), BaseOptions.Delegate.GPU)
            self.description = f"{Path(model_path).stem} on GPU"
        except Exception:  # noqa: BLE001 - no GPU delegate here: fall back, the camera must keep working
            fallback = Path(cpu_model_path or model_path)
            log.warning("pose model: GPU unavailable, using %s on the CPU", fallback.name, exc_info=True)
            self._landmarker = self._create(fallback, BaseOptions.Delegate.CPU)
            self.description = f"{fallback.stem} on CPU"

    @staticmethod
    def _create(model_path: Path, delegate: Any) -> Any:
        if not model_path.exists():
            raise FileNotFoundError(
                f"Pose model not found at {model_path}. Download it with:\n"
                f"curl -L -o models/{model_path.name} "
                "https://storage.googleapis.com/mediapipe-models/pose_landmarker/"
                f"{model_path.stem}/float16/latest/{model_path.name}"
            )
        options = pose_landmarker.PoseLandmarkerOptions(
            base_options=BaseOptions(model_asset_path=str(model_path), delegate=delegate),
            running_mode=VisionTaskRunningMode.VIDEO,
            num_poses=1,
        )
        return pose_landmarker.PoseLandmarker.create_from_options(options)

    def detect(self, frame: np.ndarray, timestamp_ms: int, side: str) -> ArmObservation | None:
        rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        image = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)
        result = self._landmarker.detect_for_video(image, timestamp_ms)
        if not result.pose_landmarks:
            return None
        world = result.pose_world_landmarks[0] if result.pose_world_landmarks else None
        h, w = frame.shape[:2]
        return observation_from_landmarks(result.pose_landmarks[0], world, side, w, h)

    def close(self) -> None:
        self._landmarker.close()

    def __enter__(self) -> MediaPipePoseEstimator:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()
