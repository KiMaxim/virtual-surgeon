from tests.fakes import MemoryProfileRepository
from virtual_surgeon.application.profile import LEGACY_CONDITION, ensure_profile

LEGACY = "# Title\n\n# Part 1. Patient History and Current Situation\n- both forearm bones\n\n# Part 2. Rules\n## Role\nx\n"


def test_the_first_patients_history_is_imported_once_from_the_legacy_doc():
    profiles = MemoryProfileRepository()
    first = ensure_profile(profiles, 1, LEGACY)
    assert first.condition_id == LEGACY_CONDITION
    assert "both forearm bones" in first.history_md and "## Role" not in first.history_md

    again = ensure_profile(profiles, 1, "# Part 1. Patient History and Current Situation\n- something else\n")
    assert again == first  # an existing profile is never overwritten


def test_a_new_patient_starts_with_an_empty_profile():
    profile = ensure_profile(MemoryProfileRepository(), 7, None)
    assert (profile.patient_id, profile.condition_id, profile.history_md) == (7, None, "")
