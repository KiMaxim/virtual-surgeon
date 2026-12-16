from collections.abc import Sequence

import pytest

from virtual_surgeon.domain.elbow.hold import BestHoldTracker

HOLD = 15  # frames, ~0.5 s at 30 fps


def feed(tracker: BestHoldTracker, angles: Sequence[float | None]) -> None:
    for a in angles:
        tracker.update(a)


def test_nothing_measured_yet():
    assert BestHoldTracker(hold_frames=HOLD).best is None


def test_steady_hold_is_recorded():
    t = BestHoldTracker(hold_frames=HOLD)
    feed(t, [155.0] * HOLD)
    assert t.best == pytest.approx(155.0)


def test_too_short_hold_is_not_recorded():
    t = BestHoldTracker(hold_frames=HOLD)
    feed(t, [155.0] * (HOLD - 1))
    assert t.best is None


def test_single_frame_spike_does_not_count():
    t = BestHoldTracker(hold_frames=HOLD)
    feed(t, [155.0] * HOLD + [175.0] + [155.0] * 3)
    assert t.best == pytest.approx(155.0)


def test_shaky_hold_is_not_recorded():
    t = BestHoldTracker(hold_frames=HOLD, max_spread_deg=2.5)
    feed(t, [150.0, 156.0] * HOLD)
    assert t.best is None


def test_invalid_frame_restarts_the_hold():
    t = BestHoldTracker(hold_frames=HOLD)
    feed(t, [160.0] * (HOLD - 1) + [None] + [160.0] * (HOLD - 1))
    assert t.best is None


def test_best_is_the_highest_steady_hold():
    t = BestHoldTracker(hold_frames=HOLD)
    feed(t, [150.0] * HOLD + [None] + [158.0] * HOLD + [None] + [154.0] * HOLD)
    assert t.best == pytest.approx(158.0)


def test_current_hold_progress():
    t = BestHoldTracker(hold_frames=HOLD)
    feed(t, [150.0] * 5)
    assert t.hold_progress == pytest.approx(5 / HOLD)


def test_reset_clears_best_and_hold():
    t = BestHoldTracker(hold_frames=HOLD)
    feed(t, [150.0] * HOLD)
    t.reset()
    assert t.best is None
    assert t.hold_progress == 0.0
