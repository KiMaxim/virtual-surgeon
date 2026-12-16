"""What the application needs from the outside world. Adapters in `infrastructure` implement these;
`bootstrap` wires them together. Nothing here imports a database, model runtime or camera library.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from datetime import datetime
from typing import Protocol

import numpy as np

from virtual_surgeon.domain.care import CareEvent, CareKind
from virtual_surgeon.domain.elbow.checks import ArmObservation
from virtual_surgeon.domain.knowledge import ConditionPack
from virtual_surgeon.domain.medical_records import MedicalRecord, RecordKind
from virtual_surgeon.domain.observation import Findings, Observation, ObservationStatus
from virtual_surgeon.domain.profile import PatientProfile
from virtual_surgeon.domain.records import ChatMessage, ChatSession, Measurement, Patient, StoredPhoto
from virtual_surgeon.domain.rehab import ItemStatus, ProgramItem, RehabSession, SessionSet, StopReason
from virtual_surgeon.domain.report_facts import FactKind, FactStatus, ReportFact
from virtual_surgeon.domain.uploads import PageContent, Upload

# --- language model ---


class Conversation(Protocol):
    def stream(self, message: str) -> Iterator[str]: ...
    def close(self) -> None: ...


class TextModel(Protocol):
    max_turn_tokens: int  # most tokens the model can safely read in one input turn
    max_context_tokens: int  # most tokens one conversation can hold in total
    max_output_tokens: int  # longest reply the model will write

    def start(self, system_prompt: str) -> Conversation: ...
    def count_tokens(self, text: str) -> int: ...


class TextReader(Protocol):
    def read_text(self, image_jpeg: bytes) -> str:
        """The printed or written text in an image, one line per text line; "" if there is none."""
        ...


class VisionModel(Protocol):
    def describe_image(self, image_jpeg: bytes, system_prompt: str, instruction: str) -> str:
        """One image + instruction in a fresh conversation; returns the model's raw text."""
        ...


# --- storage ---


class PatientRepository(Protocol):
    def get_or_create(self) -> Patient: ...
    def set_operated_side(self, patient_id: int, side: str) -> None: ...
    def set_extension_target(self, patient_id: int, target_deg: float) -> None: ...


class MeasurementRepository(Protocol):
    def add(
        self,
        patient_id: int,
        arm: str,
        side: str,
        angle_deg: float,
        target_deg: float,
        measured_at: datetime | None = None,
    ) -> Measurement: ...
    def history(self, patient_id: int, arm: str = "operated") -> list[Measurement]: ...


class ChatRepository(Protocol):
    def start(self, patient_id: int, started_at: datetime | None = None) -> ChatSession: ...
    def add_message(
        self,
        chat_id: int,
        role: str,
        content: str,
        safety_flags: list[str] | None = None,
        observation_id: int | None = None,
        record_id: int | None = None,
    ) -> ChatMessage: ...
    def messages(self, chat_id: int) -> list[ChatMessage]: ...
    def set_summary(self, chat_id: int, summary: str) -> None: ...
    def unsummarized(self, patient_id: int, exclude_chat_id: int | None = None) -> list[ChatSession]: ...
    def recent_summaries(self, patient_id: int, limit: int = 5) -> list[ChatSession]: ...


class PhotoStore(Protocol):
    def save(self, patient_id: int, image: bytes, source: str) -> StoredPhoto:
        """Accepts any common image format; raises ValueError if it isn't a readable image."""
        ...
    def load(self, photo_id: str) -> bytes: ...  # JPEG
    def delete(self, photo_id: str) -> None: ...


class ObservationRepository(Protocol):
    def add(
        self,
        patient_id: int,
        photo_id: str | None,
        status: ObservationStatus,
        findings: Findings | None,
        summary: str,
        safety_matched: list[str],
    ) -> Observation: ...
    def get(self, observation_id: int) -> Observation | None: ...
    def recent(self, patient_id: int, limit: int = 3) -> list[Observation]: ...
    def forget_photo(self, photo_id: str) -> None: ...


class ProfileRepository(Protocol):
    def get(self, patient_id: int) -> PatientProfile | None: ...
    def save(self, profile: PatientProfile) -> PatientProfile: ...


class DocumentConverter(Protocol):
    def convert(self, data: bytes, file_name: str) -> tuple[str, list[PageContent]]:
        """(mime type, pages) of any document or image; raises UnsupportedFile (message for the patient)."""
        ...


class UploadStore(Protocol):
    def save(self, patient_id: int, data: bytes, file_name: str, mime: str, pages: int) -> Upload: ...
    def get(self, upload_id: str) -> Upload | None: ...
    def load(self, upload_id: str) -> bytes: ...


class ReportFactRepository(Protocol):
    def replace_proposals(
        self, patient_id: int, record_id: int, facts: Sequence[tuple[FactKind, str]]
    ) -> list[ReportFact]:
        """Drops the record's earlier undecided proposals and stores the new ones (decided facts stay)."""
        ...
    def get(self, fact_id: int) -> ReportFact | None: ...
    def update(self, fact: ReportFact) -> ReportFact: ...
    def all(self, patient_id: int, statuses: Sequence[FactStatus] | None = None) -> list[ReportFact]: ...


class KnowledgeBase(Protocol):
    """The shipped medical knowledge: core rules for every patient and one pack per surgery."""

    def core(self) -> str: ...
    def packs(self) -> list[ConditionPack]: ...
    def pack(self, condition_id: str | None) -> ConditionPack | None: ...


class MedicalRecordRepository(Protocol):
    def add(
        self, patient_id: int, kind: RecordKind, photo_id: str | None, text: str = "",
        upload_id: str | None = None, page_no: int | None = None,
    ) -> MedicalRecord: ...
    def get(self, record_id: int) -> MedicalRecord | None: ...
    def update(self, record: MedicalRecord) -> MedicalRecord: ...
    def all(self, patient_id: int) -> list[MedicalRecord]: ...
    def forget_photo(self, photo_id: str) -> None: ...


# --- camera ---


class FrameSource(Protocol):
    def read(self) -> tuple[bool, np.ndarray | None]: ...
    def release(self) -> None: ...


class PoseEstimator(Protocol):
    def detect(self, frame: np.ndarray, timestamp_ms: int, side: str) -> ArmObservation | None: ...
    def close(self) -> None: ...


class CareEventRepository(Protocol):
    """The shared record's journal (domain/care.py): appended by every agent, read by every agent."""

    def append(self, event: CareEvent) -> CareEvent: ...
    def recent(self, patient_id: int, limit: int = 40, kinds: Sequence[CareKind] | None = None) -> list[CareEvent]:
        """Newest last."""
        ...


class RehabRepository(Protocol):
    """The prescribed program and the sessions done (domain/rehab.py)."""

    def add_item(self, item: ProgramItem) -> ProgramItem: ...
    def update_item(self, item: ProgramItem) -> ProgramItem: ...
    def get_item(self, item_id: int) -> ProgramItem | None: ...
    def items(self, patient_id: int, statuses: Sequence[ItemStatus] | None = None) -> list[ProgramItem]: ...
    def start_session(self, patient_id: int, pain_before: int, started_at: datetime) -> RehabSession: ...
    def add_set(self, done: SessionSet) -> SessionSet: ...
    def finish_session(
        self, session_id: int, pain_after: int | None, stop_reason: StopReason | None, completed: bool, ended_at: datetime
    ) -> RehabSession: ...
    def sets(self, session_id: int) -> list[SessionSet]: ...
    def recent_sessions(self, patient_id: int, limit: int = 5) -> list[RehabSession]:
        """Newest last."""
        ...


class VoiceNotConnected(RuntimeError):
    """Raised by a speech adapter that is not set up yet (voice input waits for ElevenLabs)."""


class SpeechToText(Protocol):
    def transcribe(self, audio: bytes, mime: str) -> str:
        """The words spoken in `audio`. Raises VoiceNotConnected when no recogniser is set up."""
        ...


class VoiceFailed(RuntimeError):
    """A connected voice service failed (refused key, quota, network); the message is for the patient."""


class TextToSpeech(Protocol):
    def synthesize(self, text: str) -> bytes:
        """`text` spoken, as MP3 audio. Raises VoiceNotConnected (not set up or no consent) or VoiceFailed."""
        ...
