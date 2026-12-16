"""Getting the patient's profile, importing the first patient's history the first time."""

from __future__ import annotations

from virtual_surgeon.application.knowledge import history_from_legacy_doc
from virtual_surgeon.application.ports import ProfileRepository
from virtual_surgeon.domain.profile import PatientProfile

# The single-patient medical doc this app started from was written for this condition.
LEGACY_CONDITION = "forearm-orif"


def ensure_profile(profiles: ProfileRepository, patient_id: int, legacy_doc: str | None) -> PatientProfile:
    """The stored profile; otherwise imported from the legacy doc (first patient) or empty (new patient)."""
    existing = profiles.get(patient_id)
    if existing is not None:
        return existing
    if legacy_doc:
        return profiles.save(PatientProfile(patient_id, LEGACY_CONDITION, history_from_legacy_doc(legacy_doc)))
    return profiles.save(PatientProfile(patient_id, None, ""))
