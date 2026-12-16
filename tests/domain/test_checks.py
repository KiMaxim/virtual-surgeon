import numpy as np
import pytest

from virtual_surgeon.domain.elbow.checks import ArmObservation, Keypoint, check_frame, check_view
from virtual_surgeon.infrastructure.camera.frame_stats import frame_stats

W, H = 1280, 720


def kp(x: float, y: float, vis: float = 0.95) -> Keypoint:
    return Keypoint(x=x, y=y, visibility=vis)


def good_side_view(**overrides) -> ArmObservation:
    """Person side-on, facing image-right, near arm hanging and slightly bent."""
    obs = dict(
        shoulder=kp(600, 250),
        elbow=kp(600, 420),
        wrist=kp(660, 570),
        far_shoulder=kp(615, 255, vis=0.3),
        far_elbow=kp(610, 430, vis=0.2),
        nose=kp(680, 150),
        ear=kp(610, 140),
        angle_3d=160.0,
        frame_w=W,
        frame_h=H,
    )
    obs.update(overrides)
    return ArmObservation(**obs)


# --- frame quality ---------------------------------------------------------

def textured_frame(brightness: int) -> np.ndarray:
    rng = np.random.default_rng(0)
    noise = rng.integers(-40, 40, size=(H, W), dtype=np.int16)
    return np.clip(brightness + noise, 0, 255).astype(np.uint8)


def test_normal_frame_passes():
    assert check_frame(frame_stats(textured_frame(120))) == []


def test_dark_frame_asks_for_light():
    issues = check_frame(frame_stats(textured_frame(25)))
    assert any("dark" in i for i in issues)


def test_overexposed_frame_is_flagged():
    issues = check_frame(frame_stats(textured_frame(240)))
    assert any("bright" in i for i in issues)


def test_blurry_frame_is_flagged():
    flat = np.full((H, W), 120, dtype=np.uint8)
    issues = check_frame(frame_stats(flat))
    assert any("blurry" in i for i in issues)


# --- view ------------------------------------------------------------------

def test_good_side_view_passes():
    assert check_view(good_side_view(), angle_2d=160.0, side="right") == []


def test_no_person_asks_to_step_in():
    issues = check_view(None, angle_2d=None, side="right")
    assert issues and "shoulder, elbow and wrist" in issues[0]


def test_hidden_elbow_is_named():
    issues = check_view(good_side_view(elbow=kp(600, 420, vis=0.3)), angle_2d=160.0, side="right")
    assert any("elbow" in i for i in issues)


def test_wrong_arm_toward_camera_says_which_to_turn():
    obs = good_side_view(elbow=kp(600, 420, vis=0.2), far_elbow=kp(610, 430, vis=0.95))
    issues = check_view(obs, angle_2d=160.0, side="right")
    assert issues[0] == "Turn so your right arm faces the camera"


def test_wrist_at_edge_asks_to_move_back():
    issues = check_view(good_side_view(wrist=kp(660, 712)), angle_2d=160.0, side="right")
    assert any("edge" in i for i in issues)


def test_facing_the_camera_asks_to_turn_sideways():
    obs = good_side_view(far_shoulder=kp(420, 250, vis=0.9))  # shoulders far apart = frontal view
    issues = check_view(obs, angle_2d=160.0, side="right")
    assert any("sideways" in i for i in issues)


def test_arm_out_of_camera_plane_is_flagged():
    issues = check_view(good_side_view(angle_3d=130.0), angle_2d=165.0, side="right")
    assert any("flat" in i for i in issues)


def test_plane_check_compares_unsigned_angles():
    # 2D reads 186 (hyperextension), 3D world angle is unsigned 174 -> same pose, no issue.
    assert check_view(good_side_view(angle_3d=174.0), angle_2d=186.0, side="right") == []


def test_missing_3d_angle_skips_plane_check():
    assert check_view(good_side_view(angle_3d=None), angle_2d=160.0, side="right") == []


@pytest.mark.parametrize("bad_side", ["", "up", "LEFT "])
def test_side_must_be_left_or_right(bad_side):
    with pytest.raises(ValueError):
        check_view(good_side_view(), angle_2d=160.0, side=bad_side)

