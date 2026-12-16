from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pytest

from virtual_surgeon.config import Settings
from virtual_surgeon.infrastructure.camera.pose_mediapipe import MediaPipePoseEstimator, observation_from_landmarks

MODEL_PATH = Settings().pose_model_path

W, H = 1280, 720


@dataclass
class FakeLandmark:
    x: float
    y: float
    z: float = 0.0
    visibility: float | None = 0.9


def landmarks(**points: tuple[float, float]) -> list[FakeLandmark]:
    """33 MediaPipe pose landmarks at the image centre, with named ones overridden."""
    index = {"nose": 0, "left_ear": 7, "right_ear": 8, "left_shoulder": 11, "right_shoulder": 12,
             "left_elbow": 13, "right_elbow": 14, "left_wrist": 15, "right_wrist": 16, "left_hip": 23, "right_hip": 24}
    lms = [FakeLandmark(0.5, 0.5) for _ in range(33)]
    for name, (x, y) in points.items():
        lms[index[name]] = FakeLandmark(x, y)
    return lms


def test_picks_the_requested_side_and_converts_to_pixels():
    lms = landmarks(right_shoulder=(0.5, 0.25), right_elbow=(0.5, 0.5), right_wrist=(0.55, 0.75),
                    left_shoulder=(0.51, 0.26), right_ear=(0.48, 0.15), nose=(0.53, 0.18))
    obs = observation_from_landmarks(lms, world=None, side="right", frame_w=W, frame_h=H)

    assert (obs.shoulder.x, obs.shoulder.y) == pytest.approx((640.0, 180.0))
    assert (obs.elbow.x, obs.elbow.y) == pytest.approx((640.0, 360.0))
    assert (obs.wrist.x, obs.wrist.y) == pytest.approx((704.0, 540.0))
    assert obs.far_shoulder.x == pytest.approx(0.51 * W)
    assert obs.ear.x == pytest.approx(0.48 * W)


def test_left_side_uses_left_landmarks():
    lms = landmarks(left_elbow=(0.3, 0.6), right_elbow=(0.7, 0.6))
    obs = observation_from_landmarks(lms, world=None, side="left", frame_w=W, frame_h=H)
    assert obs.elbow.x == pytest.approx(0.3 * W)
    assert obs.far_elbow.x == pytest.approx(0.7 * W)


def test_world_landmarks_give_unsigned_3d_angle():
    world = landmarks(right_shoulder=(0.0, 0.0), right_elbow=(0.0, 0.3), right_wrist=(0.3, 0.3))
    obs = observation_from_landmarks(landmarks(), world=world, side="right", frame_w=W, frame_h=H)
    assert obs.angle_3d == pytest.approx(90.0)


def test_missing_visibility_counts_as_unseen():
    lms = landmarks()
    lms[14] = FakeLandmark(0.5, 0.5, visibility=None)
    obs = observation_from_landmarks(lms, world=None, side="right", frame_w=W, frame_h=H)
    assert obs.elbow.visibility == 0.0


@pytest.mark.skipif(not Path(MODEL_PATH).exists(), reason="pose model not downloaded")
def test_empty_frame_has_no_person():
    with MediaPipePoseEstimator(MODEL_PATH) as estimator:
        frame = np.zeros((H, W, 3), dtype=np.uint8)
        assert estimator.detect(frame, timestamp_ms=0, side="right") is None


def test_without_a_gpu_the_full_model_runs_on_the_cpu(monkeypatch, tmp_path):
    """Heavy is too slow on the CPU (55 ms per frame measured on the M3), so the CPU gets the full model."""
    from virtual_surgeon.infrastructure.camera import pose_mediapipe

    made = []

    def create(model_path, delegate):
        if delegate == pose_mediapipe.BaseOptions.Delegate.GPU:
            raise RuntimeError("no GPU delegate")
        made.append(model_path.name)
        return object()

    monkeypatch.setattr(pose_mediapipe.MediaPipePoseEstimator, "_create", staticmethod(create))
    est = pose_mediapipe.MediaPipePoseEstimator(tmp_path / "pose_landmarker_heavy.task", tmp_path / "pose_landmarker_full.task")
    assert made == ["pose_landmarker_full.task"] and est.description == "pose_landmarker_full on CPU"


def test_the_hip_on_the_measured_side_comes_along_for_arm_raises():
    lms = landmarks(right_shoulder=(0.5, 0.25), right_elbow=(0.5, 0.5), right_wrist=(0.55, 0.75), right_hip=(0.5, 0.8),
                    left_hip=(0.3, 0.8))
    obs = observation_from_landmarks(lms, world=None, side="right", frame_w=W, frame_h=H)
    assert obs.hip is not None and (obs.hip.x, obs.hip.y) == pytest.approx((0.5 * W, 0.8 * H))
