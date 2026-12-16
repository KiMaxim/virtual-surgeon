"""The shared patient record: the one place every agent reads its context from and writes what happened to.

The detailed data stays in its own tables (measurements, chats, photos, records, rehab sessions); the
journal (`domain/care.py`) carries what one agent leaves for the others. `context_for` renders an agent's
view inside its token budget, so the consultant knows what happened in rehab and the coach knows what
was said in consultation.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from typing import Any

from virtual_surgeon.application.ports import (
    CareEventRepository,
    ChatRepository,
    MeasurementRepository,
    MedicalRecordRepository,
    ObservationRepository,
    PatientRepository,
    ProfileRepository,
    RehabRepository,
    ReportFactRepository,
)
from virtual_surgeon.application.prompts.coach import build_coach_file
from virtual_surgeon.application.prompts.consultant import build_patient_file
from virtual_surgeon.application.prompts.context import FILE_SHOWS_IN_FULL, VIEW_KINDS
from virtual_surgeon.domain.care import Agent, CareEvent, CareKind
from virtual_surgeon.domain.facts import Source
from virtual_surgeon.domain.medical_records import MedicalRecord
from virtual_surgeon.domain.observation import Observation
from virtual_surgeon.domain.profile import PatientDetails
from virtual_surgeon.domain.records import ChatSession, Measurement, Patient
from virtual_surgeon.domain.rehab import ItemStatus, ProgramItem, RehabSession
from virtual_surgeon.domain.report_facts import FactStatus, ReportFact

RECENT_MEASUREMENTS = 10
RECENT_SUMMARIES = 8
RECENT_OBSERVATIONS = 3
RECENT_RECORDS = 8  # trimmed to the turn budget, oldest first
RECENT_EVENTS = 40
KEPT_WARNINGS = 5  # warning signs are never trimmed, but only the newest few are shown
RECENT_SESSIONS = 6

CountTokens = Callable[[str], int]


@dataclass(frozen=True)
class PatientSnapshot:
    patient: Patient
    measurements: list[Measurement]  # operated arm, oldest first
    summaries: list[ChatSession]  # oldest first
    observations: list[Observation]
    records: list[MedicalRecord]
    events: list[CareEvent]  # oldest first
    program: list[ProgramItem]  # active, confirmed items
    proposed: list[ProgramItem]  # read from a document, waiting for the patient to confirm
    sessions: list[RehabSession]  # oldest first
    details: PatientDetails | None = None  # the patient's own details
    facts: list[ReportFact] = field(default_factory=list)  # report facts the patient confirmed, oldest first


class MemoryCareEvents:
    """A journal kept in memory, for callers that have no database (tests, the terminal chat's defaults)."""

    def __init__(self) -> None:
        self._events: list[CareEvent] = []
        self._lock = threading.Lock()

    def append(self, event: CareEvent) -> CareEvent:
        with self._lock:
            saved = replace(event, id=len(self._events) + 1)
            self._events.append(saved)
            return saved

    def recent(self, patient_id: int, limit: int = 40, kinds: Sequence[CareKind] | None = None) -> list[CareEvent]:
        with self._lock:
            mine = [e for e in self._events if e.patient_id == patient_id and (not kinds or e.kind in kinds)]
        return sorted(mine, key=lambda e: (e.occurred_at, e.id or 0))[-limit:]


class CareRecord:
    def __init__(
        self,
        patients: PatientRepository,
        measurements: MeasurementRepository,
        chats: ChatRepository,
        observations: ObservationRepository,
        records: MedicalRecordRepository,
        events: CareEventRepository,
        medical_doc: str,
        today: Callable[[], date] = date.today,
        now: Callable[[], datetime] = datetime.now,
        rehab: RehabRepository | None = None,
        profiles: ProfileRepository | None = None,
        facts: ReportFactRepository | None = None,
    ) -> None:
        self._patients = patients
        self._measurements = measurements
        self._chats = chats
        self._observations = observations
        self._records = records
        self._events = events
        self._rehab = rehab
        self._profiles = profiles
        self._facts = facts
        self._doc = medical_doc
        self.today = today
        self._now = now

    @property
    def patient(self) -> Patient:
        return self._patients.get_or_create()  # read fresh: the operated side can change during a session

    def record(
        self,
        kind: CareKind,
        agent: Agent,
        source: Source,
        summary: str,
        *,
        data: dict[str, Any] | None = None,
        ref: tuple[str, int] | None = None,
        occurred_at: datetime | None = None,
    ) -> CareEvent:
        """Write one entry to the shared journal. `ref` points at the row the entry describes."""
        event = CareEvent(
            id=None, patient_id=self.patient.id, kind=kind, agent=agent, source=source, summary=summary,
            occurred_at=occurred_at or self._now(), data=dict(data or {}),
            ref_table=ref[0] if ref else None, ref_id=ref[1] if ref else None,
        )
        return self._events.append(event)

    def latest_event_id(self) -> int:
        """The newest journal entry's id (0 when empty): what a conversation's file already includes."""
        newest = self._events.recent(self.patient.id, limit=1)
        return (newest[-1].id or 0) if newest else 0

    def news_since(
        self, after_id: int, kinds: Sequence[CareKind] | None = None, exclude_agent: Agent | None = None
    ) -> list[CareEvent]:
        """Journal entries newer than `after_id`, oldest first: what an open conversation hasn't heard yet."""
        recent = self._events.recent(self.patient.id, limit=RECENT_EVENTS, kinds=kinds)
        return [e for e in recent if (e.id or 0) > after_id and e.agent is not exclude_agent]

    @property
    def medical_doc(self) -> str:
        return self._doc

    def snapshot(self, kinds: Sequence[CareKind] | None = None) -> PatientSnapshot:
        patient = self.patient
        rehab = self._rehab
        return PatientSnapshot(
            patient=patient,
            measurements=self._measurements.history(patient.id, "operated")[-RECENT_MEASUREMENTS:],
            summaries=self._chats.recent_summaries(patient.id, limit=RECENT_SUMMARIES),
            observations=self._observations.recent(patient.id, limit=RECENT_OBSERVATIONS),
            records=self._records.all(patient.id)[-RECENT_RECORDS:],
            events=self._events.recent(patient.id, limit=RECENT_EVENTS, kinds=kinds),
            program=rehab.items(patient.id, [ItemStatus.ACTIVE]) if rehab else [],
            proposed=rehab.items(patient.id, [ItemStatus.PROPOSED]) if rehab else [],
            sessions=rehab.recent_sessions(patient.id, limit=RECENT_SESSIONS) if rehab else [],
            details=self._details(patient.id),
            facts=self._facts.all(patient.id, [FactStatus.CONFIRMED]) if self._facts else [],
        )

    def _details(self, patient_id: int) -> PatientDetails | None:
        profile = self._profiles.get(patient_id) if self._profiles else None
        return None if profile is None else profile.details

    def context_for(self, role: str, count_tokens: CountTokens, budget: int, earlier_in_chat: str | None = None) -> str:
        """The role's view of the record, trimmed to `budget` tokens.

        Trim order: older notes from other agents, then chat summaries, photo observations, records, confirmed
        report facts and measurements, oldest first. The newest warning signs are never dropped.
        """
        if role not in VIEW_KINDS:
            raise ValueError(f"no context view for role {role!r}")
        snap = self.snapshot(kinds=VIEW_KINDS[role])
        if role == "coach":
            return self._coach_view(snap, count_tokens, budget)
        warnings = [e for e in snap.events if e.is_safety][-KEPT_WARNINGS:]
        notes = [e for e in snap.events if not e.is_safety and e.kind not in FILE_SHOWS_IN_FULL]
        summaries, observations = list(snap.summaries), list(snap.observations)
        records, measurements, facts = list(snap.records), list(snap.measurements), list(snap.facts)
        while True:
            events = sorted([*warnings, *notes], key=lambda e: (e.occurred_at, e.id or 0))
            text = build_patient_file(
                self._doc, snap.patient.operated_side, measurements, summaries, self.today(), earlier_in_chat,
                observations, records, events,
                details=snap.details, facts=facts,
            )
            tokens = count_tokens(text)
            if tokens <= budget:
                return text
            if notes:
                notes = notes[1:]
            elif summaries:
                summaries = summaries[1:]
            elif observations:
                observations = observations[1:]
            elif records:
                records = records[1:]
            elif facts:
                facts = facts[1:]
            elif measurements:
                measurements = measurements[1:]
            else:
                raise ValueError(f"The patient's history is too long for one model turn ({tokens} tokens, limit {budget}).")

    def _coach_view(self, snap: PatientSnapshot, count_tokens: CountTokens, budget: int) -> str:
        """The program always stays; older notes, sessions and readings go first when the budget is tight."""
        warnings = [e for e in snap.events if e.is_safety][-KEPT_WARNINGS:]
        notes = [e for e in snap.events if not e.is_safety and e.kind not in FILE_SHOWS_IN_FULL]
        sessions, measurements, proposed = list(snap.sessions), list(snap.measurements), list(snap.proposed)
        records, facts = list(snap.records), list(snap.facts)
        while True:
            events = sorted([*warnings, *notes], key=lambda e: (e.occurred_at, e.id or 0))
            text = build_coach_file(self._doc, snap.patient.operated_side, snap.program, proposed, sessions,
                                    measurements, events, self.today(), records=records, facts=facts)
            tokens = count_tokens(text)
            if tokens <= budget:
                return text
            if notes:
                notes = notes[1:]
            elif records:
                records = records[1:]
            elif measurements:
                measurements = measurements[1:]
            elif sessions:
                sessions = sessions[1:]
            elif proposed:
                proposed = proposed[1:]
            elif facts:
                facts = facts[1:]
            else:
                raise ValueError(f"The rehab file is too long for one model turn ({tokens} tokens, limit {budget}).")
