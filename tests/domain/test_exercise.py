"""Counting reps and timing holds from the camera's elbow angle (180 = straight)."""

import pytest

from virtual_surgeon.domain.elbow.exercise import HoldTimer, RepCounter


def feed(counter, angles):
    for a in angles:
        counter.update(a)
    return counter


def cycle(top=170.0, bottom=110.0, step=5.0):
    """One bend and straighten, sampled every `step` degrees."""
    down = [top - i * step for i in range(int((top - bottom) / step) + 1)]
    return down + down[::-1][1:]


def test_each_full_bend_and_straighten_is_one_rep():
    c = feed(RepCounter(), cycle() * 3)
    assert c.reps == 3
    assert c.straightest == pytest.approx(170.0) and c.deepest == pytest.approx(110.0)


def test_a_small_wobble_is_never_a_rep():
    c = feed(RepCounter(), [170, 165, 160, 158, 163, 168, 162, 157, 166] * 5)
    assert c.reps == 0


def test_a_limited_range_still_counts_when_it_moves_20_degrees():
    # a stiff elbow after surgery: 150 to 125 and back
    c = feed(RepCounter(), cycle(top=150, bottom=125) * 2)
    assert c.reps == 2


def test_frames_the_view_rejects_are_skipped():
    angles = cycle()
    with_gaps = [a if i % 4 else None for i, a in enumerate(angles)]
    assert feed(RepCounter(), with_gaps).reps == 1


def test_a_bend_that_never_comes_back_is_not_counted_yet():
    assert feed(RepCounter(), [170, 150, 130, 110, 112]).reps == 0


def test_the_hold_timer_runs_only_while_the_arm_is_still():
    t = HoldTimer(target_s=3)
    for i in range(31):  # 3 s at 10 frames per second, steady at about 160
        t.update(160 + (i % 3) * 0.5, i / 10)
    assert t.held_s == pytest.approx(3.0, abs=0.11) and t.done
    assert t.mean_angle == pytest.approx(160.5, abs=0.3)


def test_moving_or_losing_the_arm_pauses_the_timer():
    t = HoldTimer(target_s=10)
    for i in range(11):
        t.update(160, i / 10)  # 1 s held
    t.update(None, 1.1)  # out of view: paused
    t.update(None, 1.5)
    for i in range(11):
        t.update(140, 2.0 + i / 10)  # a new position: the hold restarts its reference, the second already held stays
    assert t.held_s == pytest.approx(2.0, abs=0.11) and not t.done


def test_a_long_gap_between_frames_is_not_counted_as_holding():
    t = HoldTimer(target_s=10)
    t.update(160, 0.0)
    t.update(160, 0.1)
    t.update(160, 5.0)  # the camera stalled for ~5 s
    assert t.held_s == pytest.approx(0.1, abs=0.01)


def test_the_timer_stops_at_the_prescribed_seconds():
    t = HoldTimer(target_s=2)
    for i in range(51):
        t.update(160, i / 10)
    assert t.held_s == pytest.approx(2.0)


def test_the_shoulder_angle_is_zero_along_the_body_and_90_straight_forward():
    from virtual_surgeon.domain.elbow.geometry import shoulder_angle

    hip, shoulder = (100.0, 300.0), (100.0, 100.0)
    assert shoulder_angle(hip, shoulder, (100.0, 250.0)) == pytest.approx(0.0)
    assert shoulder_angle(hip, shoulder, (250.0, 100.0)) == pytest.approx(90.0)
    assert shoulder_angle(hip, shoulder, (100.0, -50.0)) == pytest.approx(180.0)
    assert shoulder_angle(shoulder, shoulder, (1.0, 1.0)) is None


def test_arm_raises_are_counted_like_elbow_reps():
    raises = [0, 20, 40, 60, 80, 100, 80, 60, 40, 20, 0] * 2
    assert feed(RepCounter(rises_first=True), raises).reps == 2
    assert feed(RepCounter(), raises).reps == 1  # counted the elbow's way, a raise only completes on the next one
