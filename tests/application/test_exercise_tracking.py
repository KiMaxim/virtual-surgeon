"""The camera's part of a rehab set, fed frame by frame like the camera worker does."""

import pytest

from tests.helpers import GOOD_FRAME, side_view
from virtual_surgeon.application.exercise_tracking import ExerciseTracker
from virtual_surgeon.application.measuring import MeasureController


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


@pytest.fixture
def ctrl(repos):
    repos.patients.set_operated_side(repos.patients.get_or_create().id, "right")
    return MeasureController(repos.patients, repos.measurements)


def bend_and_straighten(ctrl, clock, reps, start=0):
    """Real camera frames of a right arm bending to 60 degrees of flexion and back, at 30 frames a second."""
    i = start
    for _ in range(reps):
        for flex in list(range(5, 61, 5)) + list(range(60, 4, -5)):
            for _ in range(3):
                clock.t = i / 30
                ctrl.process(side_view(flex), GOOD_FRAME, t=clock.t)
                i += 1
    return i


def test_the_camera_counts_elbow_reps_through_the_measuring_pipeline(ctrl):
    clock = Clock()
    tracker = ExerciseTracker(now=clock)
    ctrl.on_frame = tracker.feed
    tracker.start("reps", 3)
    bend_and_straighten(ctrl, clock, 3)
    snap = tracker.snapshot()
    assert snap["reps"] == 3 and snap["done"] and snap["seen"]
    result = tracker.stop()
    assert result["reps"] == 3 and result["angle_deg"] > 170  # the straightest the arm got
    assert not tracker.snapshot()["active"]


def test_a_hold_is_timed_and_its_angle_recorded(ctrl):
    clock = Clock()
    tracker = ExerciseTracker(now=clock)
    ctrl.on_frame = tracker.feed
    tracker.start("hold", 2)
    for i in range(90):  # 3 s steady at 25 degrees of flexion
        clock.t = i / 30
        ctrl.process(side_view(25), GOOD_FRAME, t=clock.t)
    snap = tracker.snapshot()
    assert snap["done"] and snap["held_s"] == pytest.approx(2.0)
    assert tracker.stop()["angle_deg"] == pytest.approx(155.0, abs=1.0)


def test_frames_arrive_but_nothing_counts_until_a_set_starts(ctrl):
    clock = Clock()
    tracker = ExerciseTracker(now=clock)
    ctrl.on_frame = tracker.feed
    bend_and_straighten(ctrl, clock, 2)
    assert tracker.snapshot() == {"active": False, "mode": None, "joint": None, "target": None, "reps": None,
                                  "held_s": None, "done": False, "angle": None, "seen": False}


def test_a_hold_needs_its_seconds_and_modes_are_checked():
    tracker = ExerciseTracker()
    with pytest.raises(ValueError):
        tracker.start("hold", None)
    with pytest.raises(ValueError):
        tracker.start("jump", 3)


def raised_arm(raise_deg):
    """A straight right arm raised forward by `raise_deg` from hanging, seen from the side, hip in view."""
    import math

    from tests.helpers import kp
    from virtual_surgeon.domain.elbow.checks import ArmObservation

    r = math.radians(raise_deg)
    sx, sy = 600.0, 250.0
    elbow = (sx + 150 * math.sin(r), sy + 150 * math.cos(r))
    wrist = (sx + 290 * math.sin(r), sy + 290 * math.cos(r))
    return ArmObservation(
        shoulder=kp(sx, sy), elbow=kp(*elbow), wrist=kp(*wrist), far_shoulder=kp(612, 255, 0.3), far_elbow=kp(610, 430, 0.2),
        nose=kp(680, 150), ear=kp(610, 140), angle_3d=180.0, frame_w=1280, frame_h=720, hip=kp(600, 560),
    )


def test_the_camera_counts_arm_raises_at_the_shoulder(ctrl):
    clock = Clock()
    tracker = ExerciseTracker(now=clock)
    ctrl.on_frame = tracker.feed
    tracker.start("reps", 2, joint="shoulder")
    i = 0
    for _ in range(2):
        for a in list(range(0, 91, 10)) + list(range(90, -1, -10)):
            for _ in range(3):
                clock.t = i / 30
                ctrl.process(raised_arm(a), GOOD_FRAME, t=clock.t)
                i += 1
    snap = tracker.snapshot()
    assert snap["reps"] == 2 and snap["joint"] == "shoulder" and snap["done"]


def test_without_the_hip_in_view_the_shoulder_is_not_counted(ctrl):
    from dataclasses import replace

    clock = Clock()
    tracker = ExerciseTracker(now=clock)
    ctrl.on_frame = tracker.feed
    tracker.start("reps", 2, joint="shoulder")
    for i, a in enumerate(list(range(0, 91, 10)) * 6):
        clock.t = i / 30
        ctrl.process(replace(raised_arm(a), hip=None), GOOD_FRAME, t=clock.t)
    assert tracker.snapshot()["reps"] == 0
