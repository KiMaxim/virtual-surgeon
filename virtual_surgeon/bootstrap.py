"""Composition root: the only place that knows which adapter implements which port."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING, Any, NamedTuple, Protocol

from virtual_surgeon.application.ports import (
    CareEventRepository,
    ChatRepository,
    MeasurementRepository,
    MedicalRecordRepository,
    ObservationRepository,
    PatientRepository,
    PhotoStore,
    ProfileRepository,
    RehabRepository,
    ReportFactRepository,
    TextModel,
    UploadStore,
    VisionModel,
)
from virtual_surgeon.config import Settings
from virtual_surgeon.infrastructure.files.uploads import FilesystemUploadStore
from virtual_surgeon.infrastructure.llm.gate import GatedTextModel, GatedVisionModel, ModelGate
from virtual_surgeon.infrastructure.persistence.database import Database
from virtual_surgeon.infrastructure.persistence.repositories import (
    SqlCareEventRepository,
    SqlChatRepository,
    SqlMeasurementRepository,
    SqlMedicalRecordRepository,
    SqlObservationRepository,
    SqlPatientRepository,
    SqlProfileRepository,
    SqlRehabRepository,
    SqlReportFactRepository,
)
from virtual_surgeon.infrastructure.photos.filesystem import FilesystemPhotoStore

if TYPE_CHECKING:
    from virtual_surgeon.application.care_record import CareRecord
    from virtual_surgeon.application.monitoring import Monitor


@dataclass(frozen=True)
class Repositories:
    patients: PatientRepository
    measurements: MeasurementRepository
    chats: ChatRepository
    observations: ObservationRepository
    photos: PhotoStore
    records: MedicalRecordRepository
    profiles: ProfileRepository
    events: CareEventRepository  # the shared record's journal
    rehab: RehabRepository
    facts: ReportFactRepository  # medical facts read from reports
    uploads: UploadStore  # uploaded files as they came (PDF, Word, photos)
    db: Database  # also holds the observer's tables


def build_repositories(db_url: str, photo_dir: Path) -> Repositories:
    db = Database(db_url)
    return Repositories(
        SqlPatientRepository(db),
        SqlMeasurementRepository(db),
        SqlChatRepository(db),
        SqlObservationRepository(db),
        FilesystemPhotoStore(db, photo_dir),
        SqlMedicalRecordRepository(db),
        SqlProfileRepository(db),
        SqlCareEventRepository(db),
        SqlRehabRepository(db),
        SqlReportFactRepository(db),
        FilesystemUploadStore(db, photo_dir.parent / "uploads"),
        db,
    )


def load_medical_doc(settings: Settings, repos: Repositories) -> str:
    """The patient's medical doc: their history + the core rules + the pack for their surgery.

    The first time, the first patient's history is imported from their original single-patient doc.
    """
    from virtual_surgeon.application.knowledge import assemble_medical_doc
    from virtual_surgeon.application.profile import ensure_profile
    from virtual_surgeon.infrastructure.knowledge.files import FileKnowledgeBase

    legacy = settings.legacy_medical_doc_path
    legacy_doc = legacy.read_text(encoding="utf-8") if legacy.exists() else None
    profile = ensure_profile(repos.profiles, repos.patients.get_or_create().id, legacy_doc)
    knowledge = FileKnowledgeBase()
    return assemble_medical_doc(knowledge.core(), knowledge.pack(profile.condition_id), profile.history_md)


def build_care_record(repos: Repositories, medical_doc: str, today: Callable[[], date] = date.today) -> CareRecord:
    """The shared patient record every agent reads its context from and writes what happened to."""
    from virtual_surgeon.application.care_record import CareRecord

    return CareRecord(
        repos.patients, repos.measurements, repos.chats, repos.observations, repos.records, repos.events, medical_doc,
        today=today, rehab=repos.rehab, profiles=repos.profiles, facts=repos.facts,
    )


def build_monitor(settings: Settings, repos: Repositories) -> Monitor:
    """The observer: measures every model call and checks every reply; developers read it with `monitor`."""
    from virtual_surgeon.application.monitoring import Monitor
    from virtual_surgeon.infrastructure.monitoring.store import SqlMonitorStore

    return Monitor(SqlMonitorStore(repos.db, settings.log_path.parent / "agents.jsonl"))


@dataclass(frozen=True)
class Models:
    text: TextModel
    vision: VisionModel
    gate: ModelGate
    close: Callable[[], None]


def build_models(settings: Settings) -> Models:
    """One MedGemma engine for both roles, behind one gate. Heavy import, so only when called."""
    from virtual_surgeon.infrastructure.llm.medgemma import MedGemmaModel

    medgemma = MedGemmaModel(settings.llm_model_path)
    gate = ModelGate()
    return Models(GatedTextModel(medgemma, gate), GatedVisionModel(medgemma, gate), gate, medgemma.close)


class _Busy(Protocol):
    @property
    def busy_with(self) -> object: ...


class _Player(Protocol):
    @property
    def active(self) -> bool: ...


class _Camera(Protocol):
    @property
    def camera_on(self) -> bool: ...
    def idle_seconds(self) -> float: ...


class _Activity(Protocol):
    def idle_seconds(self) -> float: ...


def judge_waits_for(
    gate: _Busy, player: _Player, camera: _Camera, monitor: _Activity
) -> tuple[Callable[[], bool], Callable[[], float]]:
    """(busy, idle_seconds) for the observer's judge: it uses MedGemma only while the patient isn't using the app,
    i.e. no model job, no rehab session, and no camera on or recently on."""
    def busy() -> bool:
        return gate.busy_with is not None or player.active or camera.camera_on

    def idle_seconds() -> float:
        return min(monitor.idle_seconds(), camera.idle_seconds())

    return busy, idle_seconds


class Voice(NamedTuple):
    speech_to_text: Any  # SpeechToText
    text_to_speech: Any  # TextToSpeech | None: replies, behind the patient's consent
    gate: Any  # VoiceGate
    app_lines: Any  # TextToSpeech | None: the app's fixed words (the intro), cached on disk, no consent needed


def build_voice(settings: Settings) -> Voice:
    """ElevenLabs when a key is set up (.env): replies behind the patient's consent, the intro's fixed words cached
    on disk. Without a key: typed input and the Mac's own voice everywhere."""
    from virtual_surgeon.application.intro import intro_sentences
    from virtual_surgeon.application.voice import AppLineSpeech, GatedSpeechToText, GatedTextToSpeech, VoiceGate
    from virtual_surgeon.infrastructure.voice.not_connected import NotConnectedSpeechToText

    key = settings.elevenlabs_api_key
    gate = VoiceGate(available=bool(key))
    if not key:
        return Voice(NotConnectedSpeechToText(), None, gate, None)
    from virtual_surgeon.infrastructure.voice.cache import CachedTextToSpeech
    from virtual_surgeon.infrastructure.voice.elevenlabs import ElevenLabsSpeechToText, ElevenLabsTextToSpeech

    raw = ElevenLabsTextToSpeech(key, settings.elevenlabs_voice_id, settings.elevenlabs_tts_model)
    stt = GatedSpeechToText(ElevenLabsSpeechToText(key, settings.elevenlabs_stt_model), gate)
    tts = GatedTextToSpeech(raw, gate)
    voice_key = f"{settings.elevenlabs_voice_id}/{settings.elevenlabs_tts_model}"
    app_lines = AppLineSpeech(CachedTextToSpeech(raw, settings.voice_cache_dir, voice_key), intro_sentences())
    return Voice(stt, tts, gate, app_lines)


def build_web_app(settings: Settings, repos: Repositories, models: Models, medical_doc: str):  # -> (FastAPI, CameraWorker)
    from virtual_surgeon.application.consultant import ChatService
    from virtual_surgeon.application.measuring import MeasureController
    from virtual_surgeon.application.observer import ObserverService
    from virtual_surgeon.application.records import RecordsService
    from virtual_surgeon.infrastructure.camera import opencv_source
    from virtual_surgeon.infrastructure.camera.pose_mediapipe import MediaPipePoseEstimator
    from virtual_surgeon.infrastructure.monitoring.models import MonitoredTextModel, MonitoredVisionModel
    from virtual_surgeon.infrastructure.ocr.apple_vision import AppleVisionTextReader
    from virtual_surgeon.interfaces.web.app import create_app
    from virtual_surgeon.interfaces.web.camera_worker import CameraWorker

    care = build_care_record(repos, medical_doc)
    monitor = build_monitor(settings, repos)
    text = MonitoredTextModel(models.text, monitor)
    vision = MonitoredVisionModel(models.vision, monitor)
    ctrl = MeasureController(repos.patients, repos.measurements, care=care)
    patient_id = repos.patients.get_or_create().id
    chat = ChatService(
        repos.patients, repos.measurements, repos.chats, repos.observations, repos.records, text, medical_doc,
        care=care, monitor=monitor,
    )
    observer = ObserverService(vision, repos.photos, repos.observations, patient_id, medical_doc)
    from virtual_surgeon.application.exercise_tracking import ExerciseTracker
    from virtual_surgeon.application.rehab import RehabCoach, RehabService, SessionPlayer
    from virtual_surgeon.interfaces.web.rehab_routes import RehabApi

    tracker = ExerciseTracker()
    ctrl.on_frame = tracker.feed  # every trusted camera angle reaches the rehab set's counter or timer
    rehab = RehabApi(
        RehabService(repos.rehab, care), SessionPlayer(repos.rehab, care),
        RehabCoach(care, repos.rehab, text, medical_doc, monitor=monitor), repos.records, tracker,
    )
    from virtual_surgeon.application.judge import JudgeQueue
    from virtual_surgeon.infrastructure.documents.macos import MacDocumentConverter

    records = RecordsService(repos.photos, AppleVisionTextReader(), observer, repos.records, patient_id,
                             converter=MacDocumentConverter(), uploads=repos.uploads, care=care)
    from virtual_surgeon.application.report_facts import ReportFactsService

    facts = ReportFactsService(repos.facts, repos.records, text, patient_id, care=care, monitor=monitor)
    # The camera opens only while the page shows the video (see CameraWorker).
    worker = CameraWorker(
        ctrl,
        open_source=lambda: opencv_source.open_camera(settings.camera_index),
        make_estimator=lambda: MediaPipePoseEstimator(settings.pose_model_path, settings.pose_model_cpu_path),
    )
    # The judge uses MedGemma only while the patient isn't using the app: no model job, no rehab session,
    # and no camera on or just closed (measured 2026-12-16: a judge job started 6 s after the camera opened
    # and kept the model busy for 3 minutes while the patient measured and took a photo).
    busy, idle_seconds = judge_waits_for(models.gate, rehab.player, worker, monitor)
    judge = JudgeQueue(text, monitor, monitor.store, idle_seconds=idle_seconds, busy=busy)
    monitor.judge = judge
    voice = build_voice(settings)
    app = create_app(
        ctrl, chat, worker, repos.patients, repos.measurements, repos.chats, records=records, observations=repos.observations, profiles=repos.profiles,
        rehab=rehab, judge=judge, speech_to_text=voice.speech_to_text, text_to_speech=voice.text_to_speech,
        voice_gate=voice.gate, app_speech=voice.app_lines,
        facts=facts, care=care,
    )
    return app, worker
