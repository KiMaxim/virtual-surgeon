"""What the app knows about the patient as a person: their surgery and their own history.

Every install has one patient. `history_md` follows the medical doc's Part 1 / Part 5 layout so it
slots into the assembled doc (application/knowledge.py). Structured fields come with onboarding.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime

MAX_DETAIL_CHARS = 120


@dataclass(frozen=True)
class PatientDetails:
    """General details the patient fills in themselves (source: patient_reported). Every field may stay empty.

    The operated limb and side live on `Patient` (measuring reads them). The app does the date arithmetic
    (age, days since surgery): the model can't.
    """

    full_name: str = ""
    date_of_birth: date | None = None
    country: str = ""
    surgery_date: date | None = None
    activity: str = ""  # main sport or activity and level, e.g. "judo, competitive"

    def validated(self, today: date) -> PatientDetails:
        for name, value in (("name", self.full_name), ("country", self.country), ("activity", self.activity)):
            if len(value) > MAX_DETAIL_CHARS:
                raise ValueError(f"The {name} is too long ({len(value)} characters, {MAX_DETAIL_CHARS} at most).")
        if self.date_of_birth is not None and not date(1900, 1, 1) <= self.date_of_birth <= today:
            raise ValueError("The date of birth must be a past date.")
        if self.surgery_date is not None and self.surgery_date > today:
            raise ValueError("The surgery date can't be in the future.")
        return PatientDetails(
            self.full_name.strip(), self.date_of_birth, self.country.strip(), self.surgery_date, self.activity.strip()
        )

    def age(self, today: date) -> int | None:
        if self.date_of_birth is None:
            return None
        born = self.date_of_birth
        return today.year - born.year - ((today.month, today.day) < (born.month, born.day))

    def days_since_surgery(self, today: date) -> int | None:
        return None if self.surgery_date is None else (today - self.surgery_date).days

    @property
    def is_empty(self) -> bool:
        return self == PatientDetails()


@dataclass(frozen=True)
class PatientProfile:
    patient_id: int
    condition_id: str | None  # a condition pack id, e.g. "forearm-orif"; None = no pack for their surgery
    history_md: str  # "# Part 1. Patient History ..." and optionally "# Part 5. Important Unknowns ..."
    updated_at: datetime | None = None
    intro_seen_at: datetime | None = None  # the first-launch intro shows until this is set
    details: PatientDetails = field(default_factory=PatientDetails)
