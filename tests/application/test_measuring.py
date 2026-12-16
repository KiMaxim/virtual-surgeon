import pytest

from tests.helpers import GOOD_FRAME, side_view
from virtual_surgeon.application.measuring import MeasureController
from virtual_surgeon.bootstrap import build_repositories


@pytest.fixture
def repos(repos):
    """The shared throwaway repositories, with the right arm recorded as operated."""
    repos.patients.set_operated_side(repos.patients.get_or_create().id, "right")
    return repos


def hold(ctrl: MeasureController, flexion: float, frames: int = 30, start: int = 0) -> None:
    for i in range(start, start + frames):
        ctrl.process(side_view(flexion), GOOD_FRAME, t=i / 30.0)


@pytest.fixture
def unknown_side_repos(tmp_path):
    return build_repositories(f"sqlite:///{tmp_path / 'unknown.db'}", tmp_path / "photos")


def test_unknown_operated_side_asks_before_measuring(unknown_side_repos):
    ctrl = MeasureController(unknown_side_repos.patients, unknown_side_repos.measurements)
    assert ctrl.side is None
    r = ctrl.process(side_view(25), GOOD_FRAME, t=0.0)
    assert r.angle is None
    assert "Choose which arm was operated" in r.issues[0]
    snap = ctrl.snapshot()
    assert snap["operated_side"] is None
    assert "Choose which arm" in ctrl.save()


def test_setting_operated_side_is_saved_and_used(unknown_side_repos):
    ctrl = MeasureController(unknown_side_repos.patients, unknown_side_repos.measurements)
    ctrl.set_operated_side("left")
    assert unknown_side_repos.patients.get_or_create().operated_side == "left"
    snap = ctrl.snapshot()
    assert (snap["operated_side"], snap["arm"], snap["side"]) == ("left", "operated", "left")
    assert "right arm is the healthy one" in snap["status"]
    ctrl.toggle_arm()
    assert ctrl.snapshot()["side"] == "right"


def test_changing_operated_side_goes_back_to_measuring_the_operated_arm(repos):
    ctrl = MeasureController(repos.patients, repos.measurements)
    ctrl.toggle_arm()
    ctrl.set_operated_side("left")
    snap = ctrl.snapshot()
    assert (snap["arm"], snap["side"]) == ("operated", "left")


def test_operated_side_must_be_left_or_right(repos):
    with pytest.raises(ValueError):
        MeasureController(repos.patients, repos.measurements).set_operated_side("both")


def test_starts_on_operated_arm_with_default_target(repos):
    snap = MeasureController(repos.patients, repos.measurements).snapshot()
    assert (snap["arm"], snap["side"], snap["target"]) == ("operated", "right", 180.0)


def test_snapshot_reports_live_reading(repos):
    ctrl = MeasureController(repos.patients, repos.measurements)
    hold(ctrl, 25)
    snap = ctrl.snapshot()
    assert snap["angle"] == pytest.approx(155.0, abs=0.5)
    assert snap["best_deficit"] == pytest.approx(25.0, abs=0.5)
    assert snap["issues"] == []


def test_save_without_hold_explains(repos):
    ctrl = MeasureController(repos.patients, repos.measurements)
    assert "Nothing to save" in ctrl.save()
    assert repos.measurements.history(repos.patients.get_or_create().id) == []


def test_save_operated_arm_writes_history(repos):
    ctrl = MeasureController(repos.patients, repos.measurements)
    hold(ctrl, 25)
    assert ctrl.save().startswith("Saved")
    saved = repos.measurements.history(repos.patients.get_or_create().id)
    assert saved[0].deficit_deg == pytest.approx(25.0, abs=0.5)
    assert ctrl.snapshot()["last"]["deficit"] == pytest.approx(25.0, abs=0.5)


def test_healthy_arm_sets_personal_target(repos):
    ctrl = MeasureController(repos.patients, repos.measurements)
    ctrl.toggle_arm()
    assert ctrl.snapshot()["side"] == "left"
    hold(ctrl, -4)  # healthy elbow bends 4 degrees past straight
    ctrl.save()
    assert repos.patients.get_or_create().extension_target_deg == pytest.approx(184.0, abs=0.5)

    ctrl.toggle_arm()
    hold(ctrl, 25, start=30)
    assert ctrl.snapshot()["best_deficit"] == pytest.approx(29.0, abs=0.5)


def test_reset_clears_best(repos):
    ctrl = MeasureController(repos.patients, repos.measurements)
    hold(ctrl, 25)
    ctrl.reset()
    ctrl.process(None, GOOD_FRAME, t=2.0)
    assert ctrl.snapshot()["best"] is None


def test_live_context_for_chat(repos):
    ctrl = MeasureController(repos.patients, repos.measurements)
    assert ctrl.live_context() is None
    hold(ctrl, 25)
    ctx = ctrl.live_context()
    assert "operated (right) arm" in ctx
    assert "25.0" in ctx
    assert "not saved" in ctx


def test_a_saved_reading_is_recorded_for_the_agents(repos):
    from virtual_surgeon.application.care_record import CareRecord
    from virtual_surgeon.domain.care import Agent, CareKind

    record = CareRecord(repos.patients, repos.measurements, repos.chats, repos.observations, repos.records, repos.events,
                        medical_doc="")
    ctrl = MeasureController(repos.patients, repos.measurements, care=record)
    hold(ctrl, 25)
    ctrl.save()
    events = record.snapshot().events
    assert [e.kind for e in events] == [CareKind.MEASUREMENT]
    assert events[0].agent is Agent.SYSTEM and events[0].ref_table == "elbow_measurements"
    assert "25° short of straight" in events[0].summary
