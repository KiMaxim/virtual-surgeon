import pytest

from tests.helpers import DARK_FRAME, GOOD_FRAME, kp, side_view
from virtual_surgeon.domain.elbow.analyzer import FrameAnalyzer, FrameResult


def run(analyzer: FrameAnalyzer, obs, frames: int, frame=GOOD_FRAME, start=0) -> FrameResult:
    result = None
    for i in range(start, start + frames):
        result = analyzer.process(obs, frame, t=i / 30.0)
    assert result is not None
    return result


def test_good_view_reports_angle_and_deficit():
    r = run(FrameAnalyzer(side="right"), side_view(25), frames=30)
    assert r.issues == []
    assert r.angle == pytest.approx(155.0, abs=0.5)
    assert r.deficit == pytest.approx(25.0, abs=0.5)


def test_personal_target_changes_deficit():
    r = run(FrameAnalyzer(side="right", target_deg=185.0), side_view(25), frames=30)
    assert r.deficit == pytest.approx(30.0, abs=0.5)


def test_bad_view_hides_the_number():
    r = run(FrameAnalyzer(side="right"), side_view(25, elbow=kp(600, 420, 0.2)), frames=30)
    assert r.angle is None
    assert r.deficit is None
    assert r.issues


def test_dark_frame_hides_the_number():
    r = run(FrameAnalyzer(side="right"), side_view(25), frames=30, frame=DARK_FRAME)
    assert r.angle is None
    assert any("dark" in i for i in r.issues)


def test_no_person():
    r = run(FrameAnalyzer(side="right"), None, frames=1)
    assert r.angle is None
    assert r.issues


def test_steady_hold_becomes_session_best():
    r = run(FrameAnalyzer(side="right"), side_view(25), frames=30)
    assert r.best == pytest.approx(155.0, abs=0.5)
    assert r.best_deficit == pytest.approx(25.0, abs=0.5)


def test_best_survives_a_bad_frame_but_hold_restarts():
    a = FrameAnalyzer(side="right")
    run(a, side_view(25), frames=30)
    r = run(a, None, frames=1, start=30)
    assert r.best == pytest.approx(155.0, abs=0.5)
    assert r.hold_progress == 0.0


def test_hyperextension_of_healthy_arm_reads_above_180():
    r = run(FrameAnalyzer(side="left"), side_view(-6), frames=30)
    assert r.angle == pytest.approx(186.0, abs=0.5)


def test_unknown_facing_is_reported_as_capped():
    obs = side_view(25, nose=kp(612, 150), ear=kp(610, 140))  # nose on top of ear
    r = run(FrameAnalyzer(side="right"), obs, frames=30)
    assert r.angle == pytest.approx(155.0, abs=0.5)
    assert r.facing_known is False


def test_reset_clears_session_best():
    a = FrameAnalyzer(side="right")
    run(a, side_view(25), frames=30)
    a.reset()
    r = run(a, None, frames=1, start=30)
    assert r.best is None
