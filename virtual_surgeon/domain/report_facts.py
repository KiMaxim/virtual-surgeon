"""Medical facts read from a report by MedGemma. Each is only a proposal until the patient confirms or fixes it.

A confirmed fact counts as `confirmed_by_doc` (the patient checked it against the paper); a fact the patient
reworded counts as `patient_reported`. Proposed and rejected facts never reach an agent as facts.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass
from datetime import datetime

from virtual_surgeon.domain.facts import Source

MAX_FACT_CHARS = 300
MAX_FACTS_PER_REPORT = 20


class FactKind(enum.StrEnum):
    DIAGNOSIS = "diagnosis"
    OPERATION = "operation"
    IMPLANT = "implant"
    RESTRICTION = "restriction"  # what the patient must not do, or may do only in a limited way
    FOLLOW_UP = "follow_up"  # appointments, stitch removal, next X-ray
    MEDICINE = "medicine"
    DATE = "date"  # dates of the injury, operation or discharge
    OTHER = "other"


class FactStatus(enum.StrEnum):
    PROPOSED = "proposed"
    CONFIRMED = "confirmed"
    REJECTED = "rejected"


@dataclass(frozen=True)
class ReportFact:
    id: int
    patient_id: int
    record_id: int
    kind: FactKind
    text: str
    status: FactStatus
    source: Source  # MODEL_WRITTEN while proposed; CONFIRMED_BY_DOC or PATIENT_REPORTED once decided
    created_at: datetime
    decided_at: datetime | None = None


def decided_source(original: str, new_text: str | None) -> Source:
    """Confirming the model's wording → confirmed_by_doc; the patient's own wording → patient_reported."""
    if new_text is None or new_text.strip() == original.strip():
        return Source.CONFIRMED_BY_DOC
    return Source.PATIENT_REPORTED


def clean_text(text: str) -> str:
    text = " ".join(text.split())
    if not text:
        raise ValueError("A fact can't be empty.")
    if len(text) > MAX_FACT_CHARS:
        raise ValueError(f"The fact is too long ({len(text)} characters, {MAX_FACT_CHARS} at most).")
    return text
