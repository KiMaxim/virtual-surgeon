from virtual_surgeon.domain.profile import PatientProfile


def test_a_patient_has_no_profile_until_one_is_saved(repos):
    pid = repos.patients.get_or_create().id
    assert repos.profiles.get(pid) is None


def test_a_profile_round_trips_and_updates(repos):
    pid = repos.patients.get_or_create().id
    saved = repos.profiles.save(PatientProfile(pid, "forearm-orif", "# Part 1. Patient History\n- both bones"))
    assert repos.profiles.get(pid) == saved
    assert saved.updated_at is not None

    changed = repos.profiles.save(PatientProfile(pid, None, "# Part 1. Patient History\n- unknown surgery"))
    assert repos.profiles.get(pid) == changed
    assert changed.condition_id is None


def test_the_intro_seen_time_is_stored(repos):
    from dataclasses import replace
    from datetime import datetime

    pid = repos.patients.get_or_create().id
    saved = repos.profiles.save(PatientProfile(pid, None, ""))
    assert saved.intro_seen_at is None
    seen = repos.profiles.save(replace(saved, intro_seen_at=datetime(2026, 12, 14, 14, 0)))
    assert repos.profiles.get(pid).intro_seen_at == datetime(2026, 12, 14, 14, 0) == seen.intro_seen_at
