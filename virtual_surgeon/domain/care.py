"""The shared patient record's journal: short entries every agent writes and every agent reads.

The detailed data stays where it lives (measurements, chats, records, rehab sessions); an event says
that something happened, who wrote it, where the fact came from, and points back at its row.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from virtual_surgeon.domain.facts import Source

MAX_SUMMARY = 400


class CareKind(enum.StrEnum):
    CONSULTATION_SUMMARY = "consultation_summary"
    MEASUREMENT = "measurement"
    SAFETY_FLAG = "safety_flag"
    REHAB_SESSION = "rehab_session"
    PROGRAM_CHANGE = "program_change"
    COACH_NOTE = "coach_note"
    CONSULT_NOTE = "consult_note"
    DOCUMENT = "document"
    OBSERVATION = "observation"
    REPORT_FACT = "report_fact"  # the patient confirmed or fixed a fact read from a report
    PATIENT_DETAILS = "patient_details"  # the patient changed their own details or the operated part
    CHECK_IN = "check_in"  # the patient's daily pain score (0-10) from the dashboard


class Agent(enum.StrEnum):
    CONSULTANT = "consultant"
    COACH = "coach"
    SYSTEM = "system"  # the app itself: a saved reading, an uploaded record


@dataclass(frozen=True)
class CareEvent:
    id: int | None
    patient_id: int
    kind: CareKind
    agent: Agent
    source: Source
    summary: str
    occurred_at: datetime
    data: dict[str, Any] = field(default_factory=dict)
    ref_table: str | None = None
    ref_id: int | None = None

    def __post_init__(self) -> None:
        one_line = " ".join(self.summary.split())
        if not one_line:
            raise ValueError("an event needs a summary")
        if len(one_line) > MAX_SUMMARY:
            raise ValueError(f"an event summary is one short line (at most {MAX_SUMMARY} characters)")
        object.__setattr__(self, "summary", one_line)

    @property
    def is_safety(self) -> bool:
        return self.kind is CareKind.SAFETY_FLAG
