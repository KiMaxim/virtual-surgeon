"""Elbow angle math. Points are image pixels (x right, y DOWN), as MediaPipe gives them."""

import math

import pytest

from virtual_surgeon.domain.elbow.geometry import Facing, elbow_angle, extension_deficit, facing_from_profile

# Person seen from the side, facing image-right. Shoulder above elbow, upper arm hanging down.
SHOULDER = (100.0, 100.0)
ELBOW = (100.0, 200.0)


def wrist_at_flexion(flexion_deg: float, facing: Facing = Facing.RIGHT) -> tuple[float, float]:
    """Wrist position for a given flexion from straight (negative = hyperextension).

    Flexion swings the forearm forward, i.e. toward the side the person faces.
    """
    rad = math.radians(flexion_deg)
    direction = 1.0 if facing is Facing.RIGHT else -1.0
    return (ELBOW[0] + direction * 100.0 * math.sin(rad), ELBOW[1] + 100.0 * math.cos(rad))


def test_straight_arm_is_180():
    assert elbow_angle(SHOULDER, ELBOW, (100.0, 300.0), Facing.RIGHT) == pytest.approx(180.0)


def test_right_angle_is_90():
    assert elbow_angle(SHOULDER, ELBOW, wrist_at_flexion(90), Facing.RIGHT) == pytest.approx(90.0)


def test_typical_post_op_deficit_reads_correctly():
    assert elbow_angle(SHOULDER, ELBOW, wrist_at_flexion(25), Facing.RIGHT) == pytest.approx(155.0)


def test_hyperextension_reads_above_180():
    assert elbow_angle(SHOULDER, ELBOW, wrist_at_flexion(-8), Facing.RIGHT) == pytest.approx(188.0)


def test_facing_left_mirrors_correctly():
    assert elbow_angle(SHOULDER, ELBOW, wrist_at_flexion(25, Facing.LEFT), Facing.LEFT) == pytest.approx(155.0)
    assert elbow_angle(SHOULDER, ELBOW, wrist_at_flexion(-8, Facing.LEFT), Facing.LEFT) == pytest.approx(188.0)


def test_unknown_facing_cannot_see_hyperextension():
    # Without knowing which way the person faces, bending past straight looks like bending forward.
    assert elbow_angle(SHOULDER, ELBOW, wrist_at_flexion(-8), Facing.UNKNOWN) == pytest.approx(172.0)


def test_deeply_flexed_arm_never_flips_to_hyperextension():
    # Near full flexion the sign of the cross product is noise; it must not read as ~350 degrees.
    wrist = wrist_at_flexion(178, Facing.LEFT)  # sign deliberately "wrong" for Facing.RIGHT
    assert elbow_angle(SHOULDER, ELBOW, wrist, Facing.RIGHT) == pytest.approx(2.0)


def test_arm_raised_forward_uses_same_convention():
    # Upper arm horizontal pointing forward (image-right), forearm bent upward by 30 degrees.
    shoulder, elbow = (100.0, 200.0), (200.0, 200.0)
    wrist = (200.0 + 100.0 * math.cos(math.radians(30)), 200.0 - 100.0 * math.sin(math.radians(30)))
    assert elbow_angle(shoulder, elbow, wrist, Facing.RIGHT) == pytest.approx(150.0)


def test_zero_length_segment_returns_none():
    assert elbow_angle(ELBOW, ELBOW, (100.0, 300.0), Facing.RIGHT) is None


def test_deficit_against_default_full_extension():
    assert extension_deficit(155.0) == pytest.approx(25.0)


def test_deficit_against_personal_target():
    assert extension_deficit(170.0, target_deg=185.0) == pytest.approx(15.0)


def test_deficit_is_zero_past_target():
    assert extension_deficit(183.0, target_deg=180.0) == 0.0


def test_facing_from_profile():
    assert facing_from_profile(nose_x=300.0, ear_x=250.0) is Facing.RIGHT
    assert facing_from_profile(nose_x=200.0, ear_x=250.0) is Facing.LEFT
    # Nose almost on top of the ear: looking at the camera, not side-on.
    assert facing_from_profile(nose_x=252.0, ear_x=250.0, min_offset_px=10.0) is Facing.UNKNOWN

