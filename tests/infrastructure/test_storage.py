from datetime import datetime

import pytest

from virtual_surgeon.bootstrap import build_repositories


def test_new_patient_has_unknowns(repos):
    p = repos.patients.get_or_create()
    assert p.operated_side is None
    assert p.extension_target_deg is None


def test_single_patient_is_reused(repos):
    assert repos.patients.get_or_create().id == repos.patients.get_or_create().id


def test_operated_side_is_saved(repos):
    p = repos.patients.get_or_create()
    repos.patients.set_operated_side(p.id, "right")
    assert repos.patients.get_or_create().operated_side == "right"


def test_operated_side_rejects_garbage(repos):
    p = repos.patients.get_or_create()
    with pytest.raises(ValueError):
        repos.patients.set_operated_side(p.id, "both")


def test_healthy_arm_target_is_saved(repos):
    p = repos.patients.get_or_create()
    repos.patients.set_extension_target(p.id, 184.5)
    assert repos.patients.get_or_create().extension_target_deg == pytest.approx(184.5)


def test_measurement_records_angle_target_and_deficit(repos):
    p = repos.patients.get_or_create()
    m = repos.measurements.add(p.id, arm="operated", side="right", angle_deg=156.0, target_deg=180.0)
    assert m.deficit_deg == pytest.approx(24.0)
    assert m.source == "cv_observed"


def test_history_is_oldest_first_and_filtered_by_arm(repos):
    p = repos.patients.get_or_create()
    repos.measurements.add(p.id, "operated", "right", 158.0, 180.0, measured_at=datetime(2026, 12, 14))
    repos.measurements.add(p.id, "operated", "right", 155.0, 180.0, measured_at=datetime(2026, 12, 12))
    repos.measurements.add(p.id, "healthy", "left", 182.0, 180.0, measured_at=datetime(2026, 12, 13))

    history = repos.measurements.history(p.id, arm="operated")

    assert [m.angle_deg for m in history] == [155.0, 158.0]


def test_data_survives_reopening(tmp_path):
    url = f"sqlite:///{tmp_path / 'test.db'}"
    first = build_repositories(url, tmp_path / "photos")
    p = first.patients.get_or_create()
    first.measurements.add(p.id, "operated", "right", 157.0, 180.0)

    second = build_repositories(url, tmp_path / "photos")
    assert [m.angle_deg for m in second.measurements.history(second.patients.get_or_create().id)] == [157.0]


def test_invalid_arm_is_rejected(repos):
    p = repos.patients.get_or_create()
    with pytest.raises(ValueError):
        repos.measurements.add(p.id, arm="left", side="right", angle_deg=150.0, target_deg=180.0)


def test_store_can_be_used_from_several_threads(repos):
    import threading

    p = repos.patients.get_or_create()
    errors = []

    def worker(i):
        try:
            repos.measurements.add(p.id, "operated", "right", 150.0 + i, 180.0)
            repos.measurements.history(p.id)
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert errors == []
    assert len(repos.measurements.history(p.id)) == 8
