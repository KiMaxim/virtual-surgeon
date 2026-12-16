"""SQLAlchemy implementations of the application's repository ports (one class per aggregate)."""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import datetime

from sqlalchemy import delete, exists, func, select
from sqlalchemy.orm import Session

from virtual_surgeon.domain.care import Agent, CareEvent, CareKind
from virtual_surgeon.domain.elbow.geometry import extension_deficit
from virtual_surgeon.domain.facts import Source
from virtual_surgeon.domain.medical_records import MedicalRecord, RecordKind
from virtual_surgeon.domain.observation import Findings, Observation, ObservationStatus
from virtual_surgeon.domain.profile import PatientDetails, PatientProfile
from virtual_surgeon.domain.records import (
    ARMS,
    CHAT_ROLES,
    SIDES,
    ChatMessage,
    ChatSession,
    Measurement,
    Patient,
    require,
)
from virtual_surgeon.domain.rehab import (
    ItemStatus,
    Prescriber,
    ProgramItem,
    RehabSession,
    SessionSet,
    StopReason,
)
from virtual_surgeon.domain.report_facts import FactKind, FactStatus, ReportFact
from virtual_surgeon.infrastructure.persistence.database import Database
from virtual_surgeon.infrastructure.persistence.orm import (
    CareEventRow,
    ChatMessageRow,
    ChatSessionRow,
    MeasurementRow,
    MedicalRecordRow,
    ObservationRow,
    PatientProfileRow,
    PatientRow,
    RehabItemRow,
    RehabSessionRow,
    RehabSetRow,
    ReportFactRow,
)


class SqlPatientRepository:
    def __init__(self, db: Database) -> None:
        self._sessions = db.sessions

    def get_or_create(self) -> Patient:
        with self._sessions.begin() as s:
            row = s.scalars(select(PatientRow).order_by(PatientRow.id).limit(1)).first()
            if row is None:
                row = PatientRow()
                s.add(row)
                s.flush()
            return _patient(row)

    def set_operated_side(self, patient_id: int, side: str) -> None:
        require(side, SIDES, "side")
        with self._sessions.begin() as s:
            _patient_row(s, patient_id).operated_side = side

    def set_extension_target(self, patient_id: int, target_deg: float) -> None:
        with self._sessions.begin() as s:
            _patient_row(s, patient_id).extension_target_deg = target_deg


class SqlMeasurementRepository:
    def __init__(self, db: Database) -> None:
        self._sessions = db.sessions

    def add(
        self,
        patient_id: int,
        arm: str,
        side: str,
        angle_deg: float,
        target_deg: float,
        measured_at: datetime | None = None,
    ) -> Measurement:
        require(arm, ARMS, "arm")
        require(side, SIDES, "side")
        row = MeasurementRow(
            patient_id=patient_id,
            arm=arm,
            side=side,
            angle_deg=angle_deg,
            target_deg=target_deg,
            deficit_deg=extension_deficit(angle_deg, target_deg),
            source=Source.CV_OBSERVED.value,
        )
        if measured_at is not None:
            row.measured_at = measured_at
        with self._sessions.begin() as s:
            s.add(row)
            s.flush()
            return _measurement(row)

    def history(self, patient_id: int, arm: str = "operated") -> list[Measurement]:
        require(arm, ARMS, "arm")
        stmt = (
            select(MeasurementRow)
            .where(MeasurementRow.patient_id == patient_id, MeasurementRow.arm == arm)
            .order_by(MeasurementRow.measured_at)
        )
        with self._sessions() as s:
            return [_measurement(r) for r in s.scalars(stmt)]


class SqlChatRepository:
    def __init__(self, db: Database) -> None:
        self._sessions = db.sessions

    def start(self, patient_id: int, started_at: datetime | None = None) -> ChatSession:
        row = ChatSessionRow(patient_id=patient_id)
        if started_at is not None:
            row.started_at = started_at
        with self._sessions.begin() as s:
            s.add(row)
            s.flush()
            return _chat(row)

    def add_message(
        self,
        chat_id: int,
        role: str,
        content: str,
        safety_flags: list[str] | None = None,
        observation_id: int | None = None,
        record_id: int | None = None,
    ) -> ChatMessage:
        require(role, CHAT_ROLES, "role")
        row = ChatMessageRow(
            chat_id=chat_id,
            role=role,
            content=content,
            safety_flags=",".join(safety_flags or []),
            observation_id=observation_id,
            record_id=record_id,
        )
        with self._sessions.begin() as s:
            s.add(row)
            s.flush()
            return _message(row)

    def messages(self, chat_id: int) -> list[ChatMessage]:
        stmt = select(ChatMessageRow).where(ChatMessageRow.chat_id == chat_id).order_by(ChatMessageRow.id)
        with self._sessions() as s:
            return [_message(r) for r in s.scalars(stmt)]

    def set_summary(self, chat_id: int, summary: str) -> None:
        with self._sessions.begin() as s:
            row = s.get(ChatSessionRow, chat_id)
            if row is None:
                raise LookupError(f"no chat with id {chat_id}")
            row.summary = summary

    def unsummarized(self, patient_id: int, exclude_chat_id: int | None = None) -> list[ChatSession]:
        """Past chats where the patient said something but no summary was written (e.g. app was killed)."""
        has_user_message = exists().where(ChatMessageRow.chat_id == ChatSessionRow.id, ChatMessageRow.role == "user")
        stmt = select(ChatSessionRow).where(
            ChatSessionRow.patient_id == patient_id, ChatSessionRow.summary.is_(None), has_user_message
        )
        if exclude_chat_id is not None:
            stmt = stmt.where(ChatSessionRow.id != exclude_chat_id)
        with self._sessions() as s:
            return [_chat(r) for r in s.scalars(stmt.order_by(ChatSessionRow.started_at))]

    def recent_summaries(self, patient_id: int, limit: int = 5) -> list[ChatSession]:
        stmt = (
            select(ChatSessionRow)
            .where(ChatSessionRow.patient_id == patient_id, ChatSessionRow.summary.is_not(None))
            .order_by(ChatSessionRow.started_at.desc())
            .limit(limit)
        )
        with self._sessions() as s:
            return [_chat(r) for r in reversed(list(s.scalars(stmt)))]


def _patient_row(s: Session, patient_id: int) -> PatientRow:
    row = s.get(PatientRow, patient_id)
    if row is None:
        raise LookupError(f"no patient with id {patient_id}")
    return row


def _patient(r: PatientRow) -> Patient:
    return Patient(id=r.id, operated_side=r.operated_side, extension_target_deg=r.extension_target_deg)


def _measurement(r: MeasurementRow) -> Measurement:
    return Measurement(
        id=r.id,
        patient_id=r.patient_id,
        arm=r.arm,
        side=r.side,
        measured_at=r.measured_at,
        angle_deg=r.angle_deg,
        target_deg=r.target_deg,
        deficit_deg=r.deficit_deg,
        source=Source(r.source),
    )


def _chat(r: ChatSessionRow) -> ChatSession:
    return ChatSession(id=r.id, patient_id=r.patient_id, started_at=r.started_at, summary=r.summary)


def _message(r: ChatMessageRow) -> ChatMessage:
    return ChatMessage(
        id=r.id,
        chat_id=r.chat_id,
        role=r.role,
        content=r.content,
        safety_flags=r.safety_flags,
        created_at=r.created_at,
        observation_id=r.observation_id,
        record_id=r.record_id,
    )


class SqlObservationRepository:
    def __init__(self, db: Database) -> None:
        self._sessions = db.sessions

    def add(
        self,
        patient_id: int,
        photo_id: str | None,
        status: ObservationStatus,
        findings: Findings | None,
        summary: str,
        safety_matched: list[str],
    ) -> Observation:
        row = ObservationRow(
            patient_id=patient_id,
            photo_id=photo_id,
            status=status.value,
            findings_json=None if findings is None else findings.model_dump_json(),
            summary=summary,
            safety_matched="\n".join(safety_matched),
        )
        with self._sessions.begin() as s:
            s.add(row)
            s.flush()
            return _observation(row)

    def get(self, observation_id: int) -> Observation | None:
        with self._sessions() as s:
            row = s.get(ObservationRow, observation_id)
            return None if row is None else _observation(row)

    def recent(self, patient_id: int, limit: int = 3) -> list[Observation]:
        stmt = (
            select(ObservationRow)
            .where(ObservationRow.patient_id == patient_id)
            .order_by(ObservationRow.created_at.desc(), ObservationRow.id.desc())
            .limit(limit)
        )
        with self._sessions() as s:
            return [_observation(r) for r in reversed(list(s.scalars(stmt)))]

    def forget_photo(self, photo_id: str) -> None:
        with self._sessions.begin() as s:
            for row in s.scalars(select(ObservationRow).where(ObservationRow.photo_id == photo_id)):
                row.photo_id = None


def _observation(r: ObservationRow) -> Observation:
    return Observation(
        id=r.id,
        patient_id=r.patient_id,
        photo_id=r.photo_id,
        created_at=r.created_at,
        status=ObservationStatus(r.status),
        findings=None if r.findings_json is None else Findings.model_validate_json(r.findings_json),
        summary=r.summary,
        safety_matched=[m for m in r.safety_matched.split("\n") if m],
    )


class SqlMedicalRecordRepository:
    def __init__(self, db: Database) -> None:
        self._sessions = db.sessions

    def add(
        self, patient_id: int, kind: RecordKind, photo_id: str | None, text: str = "",
        upload_id: str | None = None, page_no: int | None = None,
    ) -> MedicalRecord:
        row = MedicalRecordRow(patient_id=patient_id, kind=kind.value, photo_id=photo_id, text=text,
                               upload_id=upload_id, page_no=page_no)
        with self._sessions.begin() as s:
            s.add(row)
            s.flush()
            return _record(row)

    def get(self, record_id: int) -> MedicalRecord | None:
        with self._sessions() as s:
            row = s.get(MedicalRecordRow, record_id)
            return None if row is None else _record(row)

    def update(self, record: MedicalRecord) -> MedicalRecord:
        """Writes the fields the patient and the explainer change; kind, photo and patient stay."""
        with self._sessions.begin() as s:
            row = s.get(MedicalRecordRow, record.id)
            if row is None:
                raise LookupError(f"no medical record with id {record.id}")
            row.record_date = record.record_date
            row.text = record.text
            row.text_checked = record.text_checked
            row.notes = record.notes
            row.explanation = record.explanation
            s.flush()
            return _record(row)

    def all(self, patient_id: int) -> list[MedicalRecord]:
        """Oldest first, by the date on the record; undated ones by when they were added."""
        when = func.coalesce(MedicalRecordRow.record_date, func.date(MedicalRecordRow.added_at))
        stmt = (
            select(MedicalRecordRow)
            .where(MedicalRecordRow.patient_id == patient_id)
            .order_by(when, MedicalRecordRow.id)
        )
        with self._sessions() as s:
            return [_record(r) for r in s.scalars(stmt)]

    def forget_photo(self, photo_id: str) -> None:
        with self._sessions.begin() as s:
            for row in s.scalars(select(MedicalRecordRow).where(MedicalRecordRow.photo_id == photo_id)):
                row.photo_id = None


def _record(r: MedicalRecordRow) -> MedicalRecord:
    return MedicalRecord(
        id=r.id,
        patient_id=r.patient_id,
        kind=RecordKind(r.kind),
        photo_id=r.photo_id,
        added_at=r.added_at,
        record_date=r.record_date,
        text=r.text,
        text_checked=r.text_checked,
        notes=r.notes,
        explanation=r.explanation,
        upload_id=r.upload_id,
        page_no=r.page_no,
    )


class SqlProfileRepository:
    def __init__(self, db: Database) -> None:
        self._sessions = db.sessions

    def get(self, patient_id: int) -> PatientProfile | None:
        with self._sessions() as s:
            row = s.get(PatientProfileRow, patient_id)
            return None if row is None else _profile(row)

    def save(self, profile: PatientProfile) -> PatientProfile:
        with self._sessions.begin() as s:
            row = s.get(PatientProfileRow, profile.patient_id)
            if row is None:
                row = PatientProfileRow(patient_id=profile.patient_id)
                s.add(row)
            row.condition_id = profile.condition_id
            row.history_md = profile.history_md
            row.intro_seen_at = profile.intro_seen_at
            d = profile.details
            row.full_name, row.date_of_birth, row.country = d.full_name, d.date_of_birth, d.country
            row.surgery_date, row.activity = d.surgery_date, d.activity
            row.updated_at = datetime.now()
            s.flush()
            return _profile(row)


def _profile(r: PatientProfileRow) -> PatientProfile:
    details = PatientDetails(r.full_name or "", r.date_of_birth, r.country or "", r.surgery_date, r.activity or "")
    return PatientProfile(r.patient_id, r.condition_id, r.history_md, r.updated_at, r.intro_seen_at, details)


class SqlReportFactRepository:
    def __init__(self, db: Database) -> None:
        self._sessions = db.sessions

    def replace_proposals(self, patient_id: int, record_id: int, facts: Sequence[tuple[FactKind, str]]) -> list[ReportFact]:
        """Drops the record's earlier undecided proposals and stores the new ones (decided facts stay)."""
        with self._sessions.begin() as s:
            s.execute(delete(ReportFactRow).where(
                ReportFactRow.record_id == record_id, ReportFactRow.status == FactStatus.PROPOSED.value
            ))
            rows = [
                ReportFactRow(patient_id=patient_id, record_id=record_id, kind=kind.value, text=text,
                              status=FactStatus.PROPOSED.value, source=Source.MODEL_WRITTEN.value)
                for kind, text in facts
            ]
            s.add_all(rows)
            s.flush()
            return [_fact(r) for r in rows]

    def get(self, fact_id: int) -> ReportFact | None:
        with self._sessions() as s:
            row = s.get(ReportFactRow, fact_id)
            return None if row is None else _fact(row)

    def update(self, fact: ReportFact) -> ReportFact:
        with self._sessions.begin() as s:
            row = s.get(ReportFactRow, fact.id)
            if row is None:
                raise LookupError(f"no report fact with id {fact.id}")
            row.kind, row.text, row.status = fact.kind.value, fact.text, fact.status.value
            row.source, row.decided_at = fact.source.value, fact.decided_at
            s.flush()
            return _fact(row)

    def all(self, patient_id: int, statuses: Sequence[FactStatus] | None = None) -> list[ReportFact]:
        stmt = select(ReportFactRow).where(ReportFactRow.patient_id == patient_id).order_by(ReportFactRow.id)
        if statuses:
            stmt = stmt.where(ReportFactRow.status.in_([st.value for st in statuses]))
        with self._sessions() as s:
            return [_fact(r) for r in s.scalars(stmt)]


def _fact(r: ReportFactRow) -> ReportFact:
    return ReportFact(
        id=r.id, patient_id=r.patient_id, record_id=r.record_id, kind=FactKind(r.kind), text=r.text,
        status=FactStatus(r.status), source=Source(r.source), created_at=r.created_at, decided_at=r.decided_at,
    )


class SqlCareEventRepository:
    def __init__(self, db: Database) -> None:
        self._sessions = db.sessions

    def append(self, event: CareEvent) -> CareEvent:
        with self._sessions.begin() as s:
            row = CareEventRow(
                patient_id=event.patient_id, kind=event.kind.value, agent=event.agent.value,
                source=event.source.value, summary=event.summary, data_json=json.dumps(event.data, default=str),
                ref_table=event.ref_table, ref_id=event.ref_id, occurred_at=event.occurred_at,
            )
            s.add(row)
            s.flush()
            return _care_event(row)

    def recent(self, patient_id: int, limit: int = 40, kinds: Sequence[CareKind] | None = None) -> list[CareEvent]:
        with self._sessions.begin() as s:
            q = select(CareEventRow).where(CareEventRow.patient_id == patient_id)
            if kinds:
                q = q.where(CareEventRow.kind.in_([k.value for k in kinds]))
            rows = s.scalars(q.order_by(CareEventRow.occurred_at.desc(), CareEventRow.id.desc()).limit(limit)).all()
            return [_care_event(r) for r in reversed(rows)]


def _care_event(r: CareEventRow) -> CareEvent:
    return CareEvent(
        id=r.id, patient_id=r.patient_id, kind=CareKind(r.kind), agent=Agent(r.agent), source=Source(r.source),
        summary=r.summary, occurred_at=r.occurred_at, data=json.loads(r.data_json or "{}"),
        ref_table=r.ref_table, ref_id=r.ref_id,
    )


class SqlRehabRepository:
    def __init__(self, db: Database) -> None:
        self._sessions = db.sessions

    def add_item(self, item: ProgramItem) -> ProgramItem:
        with self._sessions.begin() as s:
            row = RehabItemRow(patient_id=item.patient_id)
            _fill_item(row, item)
            s.add(row)
            s.flush()
            return _item(row)

    def update_item(self, item: ProgramItem) -> ProgramItem:
        if item.id is None:
            raise ValueError("update needs a saved item")
        with self._sessions.begin() as s:
            row = s.get(RehabItemRow, item.id)
            if row is None:
                raise KeyError(f"no program item {item.id}")
            _fill_item(row, item)
            s.flush()
            return _item(row)

    def get_item(self, item_id: int) -> ProgramItem | None:
        with self._sessions() as s:
            row = s.get(RehabItemRow, item_id)
            return _item(row) if row else None

    def items(self, patient_id: int, statuses: Sequence[ItemStatus] | None = None) -> list[ProgramItem]:
        with self._sessions() as s:
            q = select(RehabItemRow).where(RehabItemRow.patient_id == patient_id)
            if statuses:
                q = q.where(RehabItemRow.status.in_([st.value for st in statuses]))
            return [_item(r) for r in s.scalars(q.order_by(RehabItemRow.id))]

    def start_session(self, patient_id: int, pain_before: int, started_at: datetime) -> RehabSession:
        with self._sessions.begin() as s:
            row = RehabSessionRow(patient_id=patient_id, pain_before=pain_before, started_at=started_at, completed=False)
            s.add(row)
            s.flush()
            return _session(row)

    def add_set(self, done: SessionSet) -> SessionSet:
        with self._sessions.begin() as s:
            row = RehabSetRow(
                session_id=done.session_id, item_id=done.item_id, set_no=done.set_no, reps_done=done.reps_done,
                pain_during=done.pain_during, counted_by=done.counted_by, angle_deg=done.angle_deg,
            )
            s.add(row)
            s.flush()
            return _set(row)

    def finish_session(
        self, session_id: int, pain_after: int | None, stop_reason: StopReason | None, completed: bool, ended_at: datetime
    ) -> RehabSession:
        with self._sessions.begin() as s:
            row = s.get(RehabSessionRow, session_id)
            if row is None:
                raise KeyError(f"no rehab session {session_id}")
            row.pain_after, row.completed, row.ended_at = pain_after, completed, ended_at
            row.stop_reason = stop_reason.value if stop_reason else None
            s.flush()
            return _session(row)

    def sets(self, session_id: int) -> list[SessionSet]:
        with self._sessions() as s:
            q = select(RehabSetRow).where(RehabSetRow.session_id == session_id).order_by(RehabSetRow.id)
            return [_set(r) for r in s.scalars(q)]

    def recent_sessions(self, patient_id: int, limit: int = 5) -> list[RehabSession]:
        with self._sessions() as s:
            q = (select(RehabSessionRow).where(RehabSessionRow.patient_id == patient_id)
                 .order_by(RehabSessionRow.started_at.desc(), RehabSessionRow.id.desc()).limit(limit))
            return [_session(r) for r in reversed(list(s.scalars(q)))]


def _fill_item(row: RehabItemRow, item: ProgramItem) -> None:
    row.name, row.body_part, row.instructions = item.name, item.body_part, item.instructions
    row.sets, row.reps, row.hold_seconds, row.sessions_per_day = item.sets, item.reps, item.hold_seconds, item.sessions_per_day
    row.limits, row.pain_limit = item.limits, item.pain_limit
    row.approved_by = item.approved_by.value if item.approved_by else None
    row.approved_on, row.source, row.status = item.approved_on, item.source.value, item.status.value
    row.source_record_id = item.source_record_id


def _item(r: RehabItemRow) -> ProgramItem:
    return ProgramItem(
        id=r.id, patient_id=r.patient_id, name=r.name, body_part=r.body_part, instructions=r.instructions, sets=r.sets,
        reps=r.reps, hold_seconds=r.hold_seconds, sessions_per_day=r.sessions_per_day, limits=r.limits,
        pain_limit=r.pain_limit, approved_by=Prescriber(r.approved_by) if r.approved_by else None,
        approved_on=r.approved_on, source=Source(r.source), status=ItemStatus(r.status), source_record_id=r.source_record_id,
    )


def _session(r: RehabSessionRow) -> RehabSession:
    return RehabSession(
        id=r.id, patient_id=r.patient_id, started_at=r.started_at, pain_before=r.pain_before, ended_at=r.ended_at,
        pain_after=r.pain_after, stop_reason=StopReason(r.stop_reason) if r.stop_reason else None, completed=r.completed,
    )


def _set(r: RehabSetRow) -> SessionSet:
    return SessionSet(
        id=r.id, session_id=r.session_id, item_id=r.item_id, set_no=r.set_no, reps_done=r.reps_done,
        pain_during=r.pain_during, counted_by=r.counted_by, angle_deg=r.angle_deg,
    )
