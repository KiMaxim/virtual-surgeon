"""SQLAlchemy tables. Private to the persistence adapter: the rest of the app sees `domain.records`.

SQLite for the single-user MVP; every row carries patient_id so the same schema works for multiple
patients on PostgreSQL later (only the URL changes). Schema changes go through Alembic migrations.
"""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import ForeignKey, Index, String, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class PatientRow(Base):
    __tablename__ = "patients"

    id: Mapped[int] = mapped_column(primary_key=True)
    operated_side: Mapped[str | None] = mapped_column(String(5))
    extension_target_deg: Mapped[float | None]
    created_at: Mapped[datetime] = mapped_column(default=datetime.now)


class MeasurementRow(Base):
    __tablename__ = "elbow_measurements"

    id: Mapped[int] = mapped_column(primary_key=True)
    patient_id: Mapped[int] = mapped_column(ForeignKey("patients.id"), index=True)
    arm: Mapped[str] = mapped_column(String(8))
    side: Mapped[str] = mapped_column(String(5))
    measured_at: Mapped[datetime] = mapped_column(default=datetime.now, index=True)
    angle_deg: Mapped[float]
    target_deg: Mapped[float]
    deficit_deg: Mapped[float]
    source: Mapped[str] = mapped_column(String(20), default="cv_observed")


class ChatSessionRow(Base):
    __tablename__ = "chat_sessions"

    id: Mapped[int] = mapped_column(primary_key=True)
    patient_id: Mapped[int] = mapped_column(ForeignKey("patients.id"), index=True)
    started_at: Mapped[datetime] = mapped_column(default=datetime.now, index=True)
    summary: Mapped[str | None] = mapped_column(Text)


class ChatMessageRow(Base):
    __tablename__ = "chat_messages"

    id: Mapped[int] = mapped_column(primary_key=True)
    chat_id: Mapped[int] = mapped_column(ForeignKey("chat_sessions.id"), index=True)
    role: Mapped[str] = mapped_column(String(10))
    content: Mapped[str] = mapped_column(Text)
    safety_flags: Mapped[str] = mapped_column(String(100), default="")
    created_at: Mapped[datetime] = mapped_column(default=datetime.now)
    observation_id: Mapped[int | None] = mapped_column(
        ForeignKey("observations.id", name="fk_chat_messages_observation_id")
    )
    record_id: Mapped[int | None] = mapped_column(ForeignKey("medical_records.id", name="fk_chat_messages_record_id"))


class PhotoRow(Base):
    __tablename__ = "photos"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    patient_id: Mapped[int] = mapped_column(ForeignKey("patients.id"), index=True)
    taken_at: Mapped[datetime] = mapped_column(default=datetime.now)
    source: Mapped[str] = mapped_column(String(10))
    relpath: Mapped[str] = mapped_column(String(200))  # under the photo directory
    sha256: Mapped[str] = mapped_column(String(64))


class ObservationRow(Base):
    __tablename__ = "observations"

    id: Mapped[int] = mapped_column(primary_key=True)
    patient_id: Mapped[int] = mapped_column(ForeignKey("patients.id"), index=True)
    photo_id: Mapped[str | None] = mapped_column(ForeignKey("photos.id"))
    created_at: Mapped[datetime] = mapped_column(default=datetime.now, index=True)
    status: Mapped[str] = mapped_column(String(12))
    findings_json: Mapped[str | None] = mapped_column(Text)
    summary: Mapped[str] = mapped_column(Text)
    safety_matched: Mapped[str] = mapped_column(Text, default="")  # newline-separated


class PatientProfileRow(Base):
    __tablename__ = "patient_profiles"

    patient_id: Mapped[int] = mapped_column(ForeignKey("patients.id"), primary_key=True)
    condition_id: Mapped[str | None] = mapped_column(String(64))
    history_md: Mapped[str] = mapped_column(Text, default="")
    updated_at: Mapped[datetime] = mapped_column(default=datetime.now, onupdate=datetime.now)
    intro_seen_at: Mapped[datetime | None]
    full_name: Mapped[str] = mapped_column(String(120), default="")
    date_of_birth: Mapped[date | None]
    country: Mapped[str] = mapped_column(String(120), default="")
    surgery_date: Mapped[date | None]
    activity: Mapped[str] = mapped_column(String(120), default="")


class UploadRow(Base):
    """A file the patient uploaded, kept as it came (any format); its pages become medical records."""

    __tablename__ = "uploads"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    patient_id: Mapped[int] = mapped_column(ForeignKey("patients.id"), index=True)
    file_name: Mapped[str] = mapped_column(String(200))
    mime: Mapped[str] = mapped_column(String(100))
    relpath: Mapped[str] = mapped_column(String(200))  # under the uploads directory
    sha256: Mapped[str] = mapped_column(String(64))
    uploaded_at: Mapped[datetime] = mapped_column(default=datetime.now)
    pages: Mapped[int]


class MedicalRecordRow(Base):
    __tablename__ = "medical_records"

    id: Mapped[int] = mapped_column(primary_key=True)
    patient_id: Mapped[int] = mapped_column(ForeignKey("patients.id"), index=True)
    kind: Mapped[str] = mapped_column(String(10))
    photo_id: Mapped[str | None] = mapped_column(ForeignKey("photos.id"))
    added_at: Mapped[datetime] = mapped_column(default=datetime.now)
    record_date: Mapped[date | None]
    text: Mapped[str] = mapped_column(Text, default="")
    text_checked: Mapped[bool] = mapped_column(default=False)
    notes: Mapped[str] = mapped_column(Text, default="")
    explanation: Mapped[str | None] = mapped_column(Text)
    upload_id: Mapped[str | None] = mapped_column(ForeignKey("uploads.id", name="fk_medical_records_upload_id"))
    page_no: Mapped[int | None]


class ReportFactRow(Base):
    __tablename__ = "report_facts"

    id: Mapped[int] = mapped_column(primary_key=True)
    patient_id: Mapped[int] = mapped_column(ForeignKey("patients.id"), index=True)
    record_id: Mapped[int] = mapped_column(ForeignKey("medical_records.id"), index=True)
    kind: Mapped[str] = mapped_column(String(12))
    text: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(10))
    source: Mapped[str] = mapped_column(String(20))
    created_at: Mapped[datetime] = mapped_column(default=datetime.now)
    decided_at: Mapped[datetime | None]


class CareEventRow(Base):
    __tablename__ = "care_events"
    __table_args__ = (Index("ix_care_events_patient_id_occurred_at", "patient_id", "occurred_at"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    patient_id: Mapped[int] = mapped_column(ForeignKey("patients.id"))
    kind: Mapped[str] = mapped_column(String(24))
    agent: Mapped[str] = mapped_column(String(16))
    source: Mapped[str] = mapped_column(String(20))
    summary: Mapped[str] = mapped_column(Text)
    data_json: Mapped[str] = mapped_column(Text, default="{}")
    ref_table: Mapped[str | None] = mapped_column(String(40))
    ref_id: Mapped[int | None]
    occurred_at: Mapped[datetime] = mapped_column(default=datetime.now)


# ---- the observer's tables (developers only; numbers, rule names and references, never text) ----


class AgentTurnRow(Base):
    __tablename__ = "agent_turns"

    id: Mapped[int] = mapped_column(primary_key=True)
    role: Mapped[str] = mapped_column(String(32))
    started_at: Mapped[datetime] = mapped_column(index=True)
    ended_at: Mapped[datetime | None]
    ref_table: Mapped[str | None] = mapped_column(String(40))
    ref_id: Mapped[int | None]
    reply_chars: Mapped[int] = mapped_column(default=0)
    warning_shown: Mapped[bool] = mapped_column(default=False)


class AgentCallRow(Base):
    __tablename__ = "agent_calls"

    id: Mapped[int] = mapped_column(primary_key=True)
    turn_id: Mapped[int] = mapped_column(ForeignKey("agent_turns.id"), index=True)
    role: Mapped[str] = mapped_column(String(32))
    first_chunk_ms: Mapped[float | None]
    total_ms: Mapped[float]
    prompt_tokens: Mapped[int]
    output_tokens: Mapped[int]
    turn_limit: Mapped[int]
    empty: Mapped[bool]
    error: Mapped[str | None] = mapped_column(String(80))


class AgentFindingRow(Base):
    __tablename__ = "agent_findings"

    id: Mapped[int] = mapped_column(primary_key=True)
    turn_id: Mapped[int] = mapped_column(ForeignKey("agent_turns.id"), index=True)
    role: Mapped[str] = mapped_column(String(32))
    source: Mapped[str] = mapped_column(String(8))
    category: Mapped[str] = mapped_column(String(16))
    rule: Mapped[str] = mapped_column(String(40))
    severity: Mapped[str] = mapped_column(String(8))
    detail: Mapped[str] = mapped_column(String(40), default="")
    created_at: Mapped[datetime] = mapped_column(default=datetime.now)


# ---- rehabilitation ----


class RehabItemRow(Base):
    __tablename__ = "rehab_program_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    patient_id: Mapped[int] = mapped_column(ForeignKey("patients.id"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    body_part: Mapped[str] = mapped_column(String(16))
    instructions: Mapped[str] = mapped_column(Text, default="")
    sets: Mapped[int | None]
    reps: Mapped[int | None]
    hold_seconds: Mapped[int | None]
    sessions_per_day: Mapped[int | None]
    limits: Mapped[str] = mapped_column(Text, default="")
    pain_limit: Mapped[int | None]
    approved_by: Mapped[str | None] = mapped_column(String(10))
    approved_on: Mapped[date | None]
    source: Mapped[str] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(10))
    source_record_id: Mapped[int | None] = mapped_column(ForeignKey("medical_records.id"))
    created_at: Mapped[datetime] = mapped_column(default=datetime.now)


class RehabSessionRow(Base):
    __tablename__ = "rehab_sessions"

    id: Mapped[int] = mapped_column(primary_key=True)
    patient_id: Mapped[int] = mapped_column(ForeignKey("patients.id"), index=True)
    started_at: Mapped[datetime] = mapped_column(default=datetime.now)
    ended_at: Mapped[datetime | None]
    pain_before: Mapped[int]
    pain_after: Mapped[int | None]
    stop_reason: Mapped[str | None] = mapped_column(String(20))
    completed: Mapped[bool] = mapped_column(default=False)


class RehabSetRow(Base):
    __tablename__ = "rehab_sets"

    id: Mapped[int] = mapped_column(primary_key=True)
    session_id: Mapped[int] = mapped_column(ForeignKey("rehab_sessions.id"), index=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("rehab_program_items.id"))
    set_no: Mapped[int]
    reps_done: Mapped[int]
    pain_during: Mapped[int | None]
    counted_by: Mapped[str] = mapped_column(String(8), default="patient")
    angle_deg: Mapped[float | None]
