"""Local web app: live camera + elbow angle, the consultant chat, records and report facts.

The camera runs in a background thread (CameraWorker); the browser shows it as an MJPEG
stream and polls /api/state for the numbers. Chat streams over a WebSocket.
Everything binds to 127.0.0.1: health data never leaves the Mac.
"""

from __future__ import annotations

import asyncio
import logging
import re
import secrets
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import asynccontextmanager
from dataclasses import asdict, replace
from datetime import date, datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote, unquote

from fastapi import Body, FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, RedirectResponse, Response, StreamingResponse
from pydantic import BaseModel, Field

from virtual_surgeon.application.call import CallEvent, CallSession, Heard, Speak, State
from virtual_surgeon.application.care_record import CareRecord
from virtual_surgeon.application.consultant import (
    ChatEvent,
    ChatService,
    ErrorEvent,
    NoteEvent,
    ReplyChunk,
    SafetyEvent,
)
from virtual_surgeon.application.intro import intro_sentences
from virtual_surgeon.application.judge import JudgeQueue
from virtual_surgeon.application.measuring import MeasureController
from virtual_surgeon.application.ports import (
    ChatRepository,
    MeasurementRepository,
    ObservationRepository,
    PatientRepository,
    ProfileRepository,
    SpeechToText,
    TextToSpeech,
    VoiceFailed,
    VoiceNotConnected,
)
from virtual_surgeon.application.records import Intake, RecordsService
from virtual_surgeon.application.report_facts import ReportFactsService
from virtual_surgeon.application.voice import VoiceGate
from virtual_surgeon.domain.care import Agent, CareKind
from virtual_surgeon.domain.facts import Source
from virtual_surgeon.domain.medical_records import MedicalRecord, chat_summary
from virtual_surgeon.domain.observation import CANNOT_ASSESS, Observation, ObservationStatus
from virtual_surgeon.domain.profile import PatientDetails, PatientProfile
from virtual_surgeon.domain.report_facts import FactStatus, ReportFact
from virtual_surgeon.domain.uploads import UnsupportedFile, Upload
from virtual_surgeon.domain.voice.sanitize import speakable
from virtual_surgeon.interfaces.web.camera_worker import CameraWorker
from virtual_surgeon.interfaces.web.rehab_routes import RehabApi, add_rehab_routes

STATIC_DIR = Path(__file__).resolve().parent / "static"
# The landing site (React + React Bits), built from frontend/ by `make site`; served at `/`.
SITE_DIR = Path(__file__).resolve().parent / "site"
_SITE_ASSET = re.compile(r"^[A-Za-z0-9_.-]+\.(js|css|svg|png|woff2)$")
_SITE_TYPES = {"js": "text/javascript", "css": "text/css", "svg": "image/svg+xml", "png": "image/png", "woff2": "font/woff2"}
MAX_UPLOAD_BYTES = 15 * 1024 * 1024  # one photo
MAX_FILE_BYTES = 40 * 1024 * 1024  # any file (a long PDF)
_PHOTO_ID = re.compile(r"^[0-9a-f]{32}$")
_UPLOAD_ID = _PHOTO_ID
_ASSETS = {
    "call.js": "text/javascript",
    "rehab.js": "text/javascript",
    "app.css": "text/css",
    "app.js": "text/javascript",
    "motion.css": "text/css",
    "journey.js": "text/javascript",
    "dither-veil.js": "text/javascript",
    "heart.svg": "image/svg+xml",
    "strands.js": "text/javascript",
    "agent.png": "image/png",
}
# Third-party ES modules vendored once (licenses in static/vendor/LICENSES.md); never fetched at runtime.
_FONT = re.compile(r"^[a-z0-9-]+\.woff2$")
_VENDOR = {"react.mjs", "react-dom.mjs", "react-dom-client.mjs", "scheduler.mjs", "ogl.mjs"}  # everything else in static/ stays private
log = logging.getLogger("virtual_surgeon.web")


class FailureLog:
    """Logs every HTTP request that fails (status >= 400, or a crash with its traceback).

    Plain ASGI rather than BaseHTTPMiddleware, so the MJPEG stream passes through untouched.
    Paths only: request bodies (photos, messages) never go into the log.
    """

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        status = 500
        start = time.monotonic()

        async def send_and_note_status(message: Any) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        try:
            await self.app(scope, receive, send_and_note_status)
        except Exception:
            log.exception("500 %s %s crashed", scope["method"], scope["path"])
            raise
        if status >= 400:
            ms = (time.monotonic() - start) * 1000
            log.warning("%d %s %s (%.0f ms)", status, scope["method"], scope["path"], ms)


class SpeakRequest(BaseModel):
    text: str = Field(max_length=20_000)


class RecordEdit(BaseModel):
    """The record form as the patient saves it (every field, every time)."""

    record_date: date | None = None  # the date on the X-ray or document
    notes: str = ""
    text: str = ""  # documents only: the text, checked or corrected against the paper
    text_checked: bool = False


class DetailsBody(BaseModel):
    """The patient's own details form (every field, every time; empty = not given)."""

    full_name: str = Field("", max_length=200)
    date_of_birth: date | None = None
    country: str = Field("", max_length=200)
    surgery_date: date | None = None
    activity: str = Field("", max_length=200)


class CheckInBody(BaseModel):
    pain: int = Field(ge=0, le=10)


SEVERE_PAIN = 8
SEVERE_PAIN_NOTE = ("That is severe pain. If it is new or getting worse, contact your surgeon today. With warning signs "
                    "(cold or bluish fingers, numbness, fast swelling), get urgent help now.")


class FactDecision(BaseModel):
    status: str  # confirmed | rejected
    text: str | None = Field(None, max_length=1000)  # the patient's own wording, when they fix the fact


def create_app(
    ctrl: MeasureController,
    service: ChatService,
    worker: CameraWorker | None,
    patients: PatientRepository,
    measurements: MeasurementRepository,
    chats: ChatRepository,
    records: RecordsService | None = None,
    observations: ObservationRepository | None = None,
    profiles: ProfileRepository | None = None,
    rehab: RehabApi | None = None,
    judge: JudgeQueue | None = None,
    speech_to_text: SpeechToText | None = None,
    facts: ReportFactsService | None = None,
    care: CareRecord | None = None,
    text_to_speech: TextToSpeech | None = None,
    voice_gate: VoiceGate | None = None,
    app_speech: TextToSpeech | None = None,
) -> FastAPI:
    chat_lock = threading.Lock()  # the chat service handles one message at a time

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        try:
            await asyncio.to_thread(service.open)
        except Exception:
            # uvicorn reports this only to the terminal; the app log must show why it didn't start
            log.exception("startup failed: the chat could not open")
            raise
        if judge is not None:
            judge.start()  # the observer's LLM judge: works only while the app is idle
        yield
        if judge is not None:
            await asyncio.to_thread(judge.stop)  # before any conversation or the model closes
        await asyncio.to_thread(service.close)
        if rehab is not None:
            await asyncio.to_thread(rehab.coach.close)  # close conversations before the engine (shutdown segfault)

    # The call is the same consultant as the chat, spoken: same conversation, same lock.
    call = CallSession(service, speech_to_text) if speech_to_text is not None else None
    app = FastAPI(title="Virtual Surgeon", lifespan=lifespan)
    app.add_middleware(FailureLog)
    if rehab is not None:
        add_rehab_routes(app, rehab)
    # Changes on every start, so a page loaded from an earlier run can tell it is out of date.
    app_version = secrets.token_hex(4)

    @app.get("/", response_model=None)
    def site() -> FileResponse | RedirectResponse:
        """The landing site; the app itself lives at /app. Without a built site, open the app."""
        page = SITE_DIR / "index.html"
        if not page.is_file():
            return RedirectResponse("/app")
        return FileResponse(page, headers={"Cache-Control": "no-cache"})

    @app.get("/site/assets/{name}")
    def site_asset(name: str) -> FileResponse:
        path = SITE_DIR / "assets" / name
        match = _SITE_ASSET.match(name)
        if not match or not path.is_file():
            raise HTTPException(404, "no such file")
        # Vite puts a content hash in every file name, so these never change in place.
        return FileResponse(path, media_type=_SITE_TYPES[match.group(1)],
                            headers={"Cache-Control": "public, max-age=31536000, immutable"})

    @app.get("/app")
    def index() -> FileResponse:
        # Revalidate on every load, so a new tab never runs a cached page from an older version.
        return FileResponse(STATIC_DIR / "index.html", headers={"Cache-Control": "no-cache"})

    @app.get("/static/fonts/{name}")
    def font(name: str) -> FileResponse:
        """Self-hosted fonts (no Google Fonts at runtime); they change only with the app, so they cache."""
        path = STATIC_DIR / "fonts" / name
        if not _FONT.match(name) or not path.is_file():
            raise HTTPException(404, "no such file")
        return FileResponse(path, media_type="font/woff2", headers={"Cache-Control": "max-age=86400"})

    @app.get("/static/vendor/{name}")
    def vendor(name: str) -> FileResponse:
        path = STATIC_DIR / "vendor" / name
        if name not in _VENDOR or not path.is_file():
            raise HTTPException(404, "no such file")
        return FileResponse(path, media_type="text/javascript", headers={"Cache-Control": "no-cache"})

    @app.get("/static/{name}")
    def asset(name: str) -> FileResponse:
        """The page's own stylesheet and scripts; revalidated on every load, like the page."""
        path = STATIC_DIR / name
        if name not in _ASSETS or not path.is_file():
            raise HTTPException(404, "no such file")
        return FileResponse(path, media_type=_ASSETS[name], headers={"Cache-Control": "no-cache"})

    @app.post("/api/observations/capture")
    @app.post("/api/observations/upload")
    def out_of_date_page() -> None:
        """Photo routes before 2026-12-13. Pages from then show `detail` as a chat note, so it tells them to reload."""
        raise HTTPException(410, "This page is out of date: the app was updated. Reload the page (Cmd+R) and try again.")

    @app.get("/favicon.ico")
    def favicon() -> Response:
        return Response(status_code=204)  # browsers ask on every load; a 404 would fill the log

    @app.get("/video")
    def video() -> StreamingResponse:
        if worker is None:
            raise HTTPException(503, "camera not running")
        camera = worker

        def mjpeg() -> Iterator[bytes]:
            for jpeg in camera.frames():
                yield b"--frame\r\nContent-Type: image/jpeg\r\n\r\n" + jpeg + b"\r\n"

        return StreamingResponse(mjpeg(), media_type="multipart/x-mixed-replace; boundary=frame")

    @app.get("/snapshot.jpg")
    def snapshot() -> Response:
        jpeg = worker.latest_jpeg() if worker else None
        if jpeg is None:
            raise HTTPException(503, "no frame yet")
        return Response(jpeg, media_type="image/jpeg")

    def state() -> dict[str, Any]:
        return {
            **ctrl.snapshot(),
            "camera_on": worker.camera_on if worker else False,
            "camera_error": worker.error if worker else "camera not running",
            "app_version": app_version,
        }

    @app.get("/api/state")
    def get_state() -> dict[str, Any]:
        return state()

    @app.post("/api/save")
    def save() -> dict[str, Any]:
        ctrl.save()
        return state()

    @app.post("/api/reset")
    def reset() -> dict[str, Any]:
        ctrl.reset()
        return state()

    @app.post("/api/operated-side")
    def set_operated_side(side: str = Body(embed=True)) -> dict[str, Any]:
        try:
            ctrl.set_operated_side(side)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        return state()

    @app.post("/api/toggle-arm")
    def toggle_arm() -> dict[str, Any]:
        ctrl.toggle_arm()
        return state()

    def _profile() -> PatientProfile:
        pid = patients.get_or_create().id
        found = profiles.get(pid) if profiles is not None else None
        return found or PatientProfile(pid, None, "")

    def _profile_json(profile: PatientProfile) -> dict[str, Any]:
        d = profile.details
        return {
            "intro_seen": profile.intro_seen_at is not None,
            "condition_id": profile.condition_id,
            "details": {
                "full_name": d.full_name,
                "date_of_birth": d.date_of_birth.isoformat() if d.date_of_birth else None,
                "country": d.country,
                "surgery_date": d.surgery_date.isoformat() if d.surgery_date else None,
                "activity": d.activity,
            },
            "details_given": not d.is_empty,
            "operated_side": patients.get_or_create().operated_side,
        }

    def _note_details_changed() -> None:
        if care is not None:
            care.record(CareKind.PATIENT_DETAILS, Agent.SYSTEM, Source.PATIENT_REPORTED,
                        "The patient updated their details.")

    def _checkin_today() -> dict[str, Any] | None:
        if care is None:
            return None
        today = date.today()
        mine = [e for e in care.news_since(0, [CareKind.CHECK_IN]) if e.occurred_at.date() == today]
        return {"pain": mine[-1].data.get("pain"), "at": mine[-1].occurred_at.isoformat()} if mine else None

    @app.get("/api/checkin")
    def get_checkin() -> dict[str, Any]:
        return {"today": _checkin_today()}

    @app.post("/api/checkin")
    def post_checkin(body: CheckInBody) -> dict[str, Any]:
        """The daily pain score. The agents read it from the shared record; nothing here judges it, except that
        severe pain gets the same pointer to the surgeon the medical rules give (core.md, red flags)."""
        if care is None:
            raise HTTPException(503, "Check-ins are not available.")
        care.record(CareKind.CHECK_IN, Agent.SYSTEM, Source.PATIENT_REPORTED, f"Daily check-in: pain {body.pain}/10.",
                    data={"pain": body.pain})
        note = SEVERE_PAIN_NOTE if body.pain >= SEVERE_PAIN else None
        return {"today": _checkin_today(), "note": note}

    @app.get("/api/profile")
    def get_profile() -> dict[str, Any]:
        return _profile_json(_profile())

    @app.put("/api/profile/details")
    def save_details(body: DetailsBody) -> dict[str, Any]:
        if profiles is None:
            raise HTTPException(503, "Profiles are not available.")
        try:
            details = PatientDetails(
                body.full_name, body.date_of_birth, body.country, body.surgery_date, body.activity
            ).validated(date.today())
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        profile = profiles.save(replace(_profile(), details=details))
        _note_details_changed()
        return _profile_json(profile)

    @app.post("/api/profile/intro-seen")
    def intro_seen() -> dict[str, Any]:
        profile = _profile()
        if profiles is not None and profile.intro_seen_at is None:
            profile = profiles.save(replace(profile, intro_seen_at=datetime.now()))
        return {"intro_seen": True, "condition_id": profile.condition_id}

    def _voice_status() -> dict[str, Any]:
        gate = voice_gate
        return {"available": bool(gate and gate.available), "consent": bool(gate and gate.consent),
                "service": "ElevenLabs" if gate and gate.available else None}

    @app.get("/api/voice/status")
    def voice_status() -> dict[str, Any]:
        return _voice_status()

    @app.post("/api/voice/consent")
    def voice_consent(on: bool = Body(embed=True)) -> dict[str, Any]:
        """The patient's yes (or no) to sending their voice and the replies to ElevenLabs; until the app stops."""
        if voice_gate is None:
            raise HTTPException(400, "No outside voice is set up.")
        try:
            voice_gate.set_consent(on)
        except VoiceNotConnected as exc:
            raise HTTPException(400, str(exc)) from exc
        return _voice_status()

    @app.get("/api/intro")
    def intro() -> dict[str, Any]:
        """The intro's sentences, and whether the outside voice can read them (fixed app text, cached on this Mac)."""
        return {"sentences": intro_sentences(), "voice": "ElevenLabs" if app_speech is not None else None}

    @app.post("/api/voice/app-line")
    def voice_app_line(body: SpeakRequest) -> Response:
        """One of the app's own fixed sentences (the intro) in the outside voice; any other text is refused."""
        if app_speech is None:
            raise HTTPException(400, "No outside voice is set up.")
        try:
            audio = app_speech.synthesize(body.text)
        except VoiceNotConnected as exc:
            raise HTTPException(403, str(exc)) from exc
        except VoiceFailed as exc:
            raise HTTPException(502, str(exc)) from exc
        return Response(audio, media_type="audio/mpeg", headers={"Cache-Control": "no-store"})

    @app.post("/api/voice/speak")
    def voice_speak(body: SpeakRequest) -> Response:
        """One sentence of a reply, spoken by ElevenLabs (MP3). Only with the patient's consent."""
        if text_to_speech is None:
            raise HTTPException(400, "No outside voice is set up.")
        try:
            audio = text_to_speech.synthesize(body.text)
        except VoiceNotConnected as exc:
            raise HTTPException(403, str(exc)) from exc
        except VoiceFailed as exc:
            raise HTTPException(502, str(exc)) from exc
        return Response(audio, media_type="audio/mpeg", headers={"Cache-Control": "no-store"})

    @app.post("/api/voice/sentences")
    def voice_sentences(body: SpeakRequest) -> dict[str, list[str]]:
        """Any text as the short, plain sentences the voice may speak (domain/voice/sanitize.py)."""
        return {"sentences": speakable(body.text)}

    @app.get("/api/history")
    def history() -> list[dict[str, Any]]:
        patient = patients.get_or_create()
        return [
            {"date": m.measured_at.isoformat(), "angle": m.angle_deg, "deficit": m.deficit_deg}
            for m in measurements.history(patient.id, "operated")
        ]

    @app.get("/api/chat/messages")
    def chat_messages() -> list[dict[str, Any]]:
        if service.chat_id is None:
            return []
        out: list[dict[str, Any]] = []
        for m in chats.messages(service.chat_id):
            item: dict[str, Any] = {"role": m.role, "content": m.content}
            if m.observation_id is not None and observations is not None:
                obs = observations.get(m.observation_id)
                if obs is not None:
                    item["observation"] = _observation_json(obs)
            if m.record_id is not None and records is not None:
                rec = _find_record(m.record_id)
                if rec is not None:
                    item["record"] = _record_json(rec)
            out.append(item)
        return out

    def _records() -> RecordsService:
        if records is None:
            raise HTTPException(503, "photos and records are not available")
        return records

    def _find_record(record_id: Any) -> MedicalRecord | None:
        try:
            return _records().get(int(record_id))
        except (LookupError, TypeError, ValueError):
            return None

    @app.post("/api/images/capture")
    async def capture_image() -> dict[str, Any]:
        """Photo from the live camera: the sharpest of the next few frames, then sorting and analysis."""
        jpeg = await asyncio.to_thread(worker.capture_best) if worker else None
        if jpeg is None:
            raise HTTPException(409, "Turn the camera on to take a photo, or upload one instead.")
        return _intake_json(await asyncio.to_thread(_records().take_in, jpeg, "camera"))

    @app.post("/api/images/upload")
    async def upload_image(request: Request) -> dict[str, Any]:
        """A photo or scan sent as the raw request body (JPEG, PNG or WebP): wound, X-ray or document."""
        body = await request.body()
        if not body:
            raise HTTPException(400, "The file was empty.")
        if len(body) > MAX_UPLOAD_BYTES:
            raise HTTPException(413, "That file is too large (15 MB at most).")
        try:
            intake = await asyncio.to_thread(_records().take_in, body, "upload")
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        return _intake_json(intake)

    @app.post("/api/records/upload")
    async def upload_file(request: Request) -> dict[str, Any]:
        """Any document or image as the raw request body; its name in the X-File-Name header (URL-encoded)."""
        body = await request.body()
        if not body:
            raise HTTPException(400, "The file was empty.")
        if len(body) > MAX_FILE_BYTES:
            raise HTTPException(413, "That file is too large (40 MB at most).")
        name = unquote(request.headers.get("x-file-name", "")) or "file"
        try:
            upload, intakes = await asyncio.to_thread(_records().take_in_file, body, name, "upload")
        except UnsupportedFile as exc:
            raise HTTPException(415, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        return {"upload_id": upload.id, "file_name": upload.file_name, "pages": upload.pages,
                "intakes": [_intake_json(i, upload) for i in intakes]}

    @app.get("/api/uploads/{upload_id}")
    def original_file(upload_id: str) -> Response:
        if not _UPLOAD_ID.match(upload_id):
            raise HTTPException(404, "no such file")
        try:
            upload, data = _records().original(upload_id)
        except (LookupError, FileNotFoundError) as exc:
            raise HTTPException(404, "no such file") from exc
        disposition = f"inline; filename*=UTF-8''{quote(upload.file_name)}"
        return Response(data, media_type=upload.mime, headers={"Content-Disposition": disposition,
                                                               "X-Content-Type-Options": "nosniff"})

    @app.get("/api/observations")
    def list_observations() -> list[dict[str, Any]]:
        """The wound and hand photos the camera observer described, newest first (shown on the Records page)."""
        if observations is None:
            return []
        found = observations.recent(patients.get_or_create().id, limit=200)  # oldest first
        # X-rays and other non-skin pictures are in the records (or were refused); only wound and hand photos here.
        return [_observation_json(o) for o in reversed(found) if o.status is not ObservationStatus.NOT_SKIN]

    @app.get("/api/records")
    def list_records() -> list[dict[str, Any]]:
        service = _records()
        return [_record_json(r, service.upload(r.upload_id) if r.upload_id else None) for r in service.all()]

    @app.patch("/api/records/{record_id}")
    def edit_record(record_id: int, edit: RecordEdit) -> dict[str, Any]:
        """The patient's edits: the date on the record, their notes, and a document's checked text."""
        try:
            rec = _records().edit(record_id, edit.record_date, edit.notes, edit.text, edit.text_checked)
        except LookupError as exc:
            raise HTTPException(404, "no such record") from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        return _record_json(rec)

    def _facts() -> ReportFactsService:
        if facts is None:
            raise HTTPException(503, "Reading facts from reports is not available.")
        return facts

    @app.post("/api/records/{record_id}/facts")
    def read_facts(record_id: int) -> list[dict[str, Any]]:
        try:
            return [_fact_json(f) for f in _facts().extract(record_id)]
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.get("/api/facts")
    def list_facts() -> list[dict[str, Any]]:
        return [_fact_json(f) for f in _facts().all() if f.status is not FactStatus.REJECTED]

    @app.patch("/api/facts/{fact_id}")
    def decide_fact(fact_id: int, body: FactDecision) -> dict[str, Any]:
        try:
            return _fact_json(_facts().decide(fact_id, FactStatus(body.status), body.text))
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.get("/api/photos/{photo_id}")
    def photo(photo_id: str) -> Response:
        if not _PHOTO_ID.match(photo_id):
            raise HTTPException(404, "no such photo")
        try:
            data = _records().photo(photo_id)
        except (LookupError, FileNotFoundError) as exc:
            raise HTTPException(404, "no such photo") from exc
        return Response(data, media_type="image/jpeg", headers={"Cache-Control": "no-store"})

    @app.delete("/api/photos/{photo_id}")
    def delete_photo(photo_id: str) -> dict[str, bool]:
        if not _PHOTO_ID.match(photo_id):
            raise HTTPException(404, "no such photo")
        _records().delete_photo(photo_id)
        return {"deleted": True}

    def _side_answer(record_id: int, run: Callable[[MedicalRecord], Iterator[ChatEvent]]) -> dict[str, Any]:
        """A one-off model answer about a record, returned whole (shown on the Records page, not in the chat)."""
        rec = _find_record(record_id) if records is not None else None
        if rec is None:
            raise HTTPException(404, "no such record")
        with chat_lock:
            chunks, error = [], None
            for event in run(rec):
                if isinstance(event, ReplyChunk):
                    chunks.append(event.text)
                elif isinstance(event, ErrorEvent):
                    error = event.text
        if error is not None or not "".join(chunks).strip():
            raise HTTPException(503, error or "The model returned an empty answer. Please try again.")
        return {"text": "".join(chunks).strip(), "record": _record_json(_find_record(record_id) or rec)}

    @app.post("/api/records/{record_id}/explain")
    def explain_record(record_id: int) -> dict[str, Any]:
        return _side_answer(record_id, service.explain_document)

    @app.post("/api/records/{record_id}/questions")
    def record_questions(record_id: int) -> dict[str, Any]:
        return _side_answer(record_id, service.prepare_questions)

    @app.post("/api/chat/end")
    def end_chat() -> dict[str, str | None]:
        with chat_lock:
            summary = service.close()
            service.open()
        return {"summary": summary}

    def _chat_turn(request: dict[str, Any]) -> Callable[[], Iterator[ChatEvent]] | None:
        """What one WebSocket request asks for: a text message, discussing a stored observation,
        or a record action (add it to the chat, explain a document, prepare surgeon questions)."""
        if request.get("type") == "record":
            rec = _find_record(request.get("id")) if records is not None else None
            action = {
                "add": service.add_record,
                "explain": service.explain_document,
                "questions": service.prepare_questions,
            }.get(str(request.get("action")))
            if rec is None or action is None:
                return None
            return lambda: action(rec)
        if request.get("type") == "observation":
            obs = observations.get(int(request.get("id", 0))) if observations is not None else None
            if obs is None:
                return None
            return lambda: service.discuss_observation(obs)
        text = str(request.get("text", "")).strip()
        if not text:
            return None
        return lambda: service.send(text, live_context=ctrl.live_context())

    @app.websocket("/ws/chat")
    async def chat_ws(ws: WebSocket) -> None:
        await ws.accept()
        loop = asyncio.get_running_loop()
        try:
            while True:
                request = await ws.receive_json()
                events = _chat_turn(request)
                if events is None:
                    await ws.send_json({"type": "done"})
                    continue
                queue: asyncio.Queue[dict[str, str] | None] = asyncio.Queue()

                what = _describe_turn(request)

                def produce(events=events, queue: asyncio.Queue[dict[str, str] | None] = queue, what=what) -> None:
                    try:
                        with chat_lock:
                            for event in events():
                                if isinstance(event, ErrorEvent):
                                    log.warning("chat %s: %s", what, event.text)
                                loop.call_soon_threadsafe(queue.put_nowait, _event_json(event))
                    except Exception as exc:  # keep the connection; tell the page what broke
                        log.exception("chat %s crashed", what)
                        crash = ErrorEvent(f"Something broke while answering ({type(exc).__name__}: {exc}). The terminal shows the details.")
                        loop.call_soon_threadsafe(queue.put_nowait, _event_json(crash))
                    finally:
                        loop.call_soon_threadsafe(queue.put_nowait, None)

                task = loop.run_in_executor(None, produce)
                while (event := await queue.get()) is not None:
                    await ws.send_json(event)
                await task
                await ws.send_json({"type": "done"})
        except WebSocketDisconnect:
            return

    @app.websocket("/ws/call")
    async def call_ws(ws: WebSocket) -> None:
        await ws.accept()
        if call is None:
            await ws.close(code=1011, reason="calls are not set up")
            return
        loop = asyncio.get_running_loop()
        try:
            while True:
                request = await ws.receive_json()
                queue: asyncio.Queue[dict[str, str] | None] = asyncio.Queue()

                def produce(
                    request: dict[str, Any] = request, queue: asyncio.Queue[dict[str, str] | None] = queue,
                    session: CallSession = call,
                ) -> None:
                    try:
                        with chat_lock:
                            if request.get("type") == "audio":
                                import base64

                                audio = base64.b64decode(str(request.get("data", "")), validate=False)
                                events = session.hear(audio, str(request.get("mime", "")))
                            else:
                                events = session.say(str(request.get("text", ""))[:4_000])
                            for event in events:
                                loop.call_soon_threadsafe(queue.put_nowait, _call_event_json(event))
                    except Exception as exc:  # keep the call; say what broke
                        log.exception("call turn crashed")
                        crash = ErrorEvent(f"Something broke ({type(exc).__name__}). The terminal shows the details.")
                        loop.call_soon_threadsafe(queue.put_nowait, _event_json(crash))
                    finally:
                        loop.call_soon_threadsafe(queue.put_nowait, None)

                task = loop.run_in_executor(None, produce)
                while (event := await queue.get()) is not None:
                    await ws.send_json(event)
                await task
                await ws.send_json({"type": "done"})
        except WebSocketDisconnect:
            return

    return app


def _call_event_json(event: CallEvent) -> dict[str, str]:
    if isinstance(event, Heard):
        return {"type": "heard", "text": event.text}
    if isinstance(event, Speak):
        return {"type": "speak", "text": event.text}
    if isinstance(event, State):
        return {"type": "state", "state": event.state}
    return _event_json(event)


def _describe_turn(request: dict[str, Any]) -> str:
    """What a chat request was, for the log (never the patient's words)."""
    if request.get("type") == "record":
        return f"record {request.get('action')} (record {request.get('id')})"
    if request.get("type") == "observation":
        return f"observation (observation {request.get('id')})"
    return f"message ({len(str(request.get('text', '')))} characters)"


def _intake_json(intake: Intake, upload: Upload | None = None) -> dict[str, Any]:
    kind = intake.record.kind.value if intake.record else "observation"
    return {
        "kind": kind,
        "observation": _observation_json(intake.observation) if intake.observation else None,
        "record": _record_json(intake.record, upload) if intake.record else None,
    }


def _fact_json(f: ReportFact) -> dict[str, Any]:
    return {"id": f.id, "record_id": f.record_id, "kind": f.kind.value, "text": f.text, "status": f.status.value,
            "source": f.source.value}


def _record_json(rec: MedicalRecord, upload: Upload | None = None) -> dict[str, Any]:
    return {
        "upload_id": rec.upload_id,
        "file_name": upload.file_name if upload else None,
        "file_url": f"/api/uploads/{upload.id}" if upload else None,
        "page_no": rec.page_no,
        "pages": upload.pages if upload else None,
        "id": rec.id,
        "kind": rec.kind.value,
        "summary": chat_summary(rec),
        "photo_url": f"/api/photos/{rec.photo_id}" if rec.photo_id else None,
        "photo_id": rec.photo_id,
        "added_at": rec.added_at.isoformat(),
        "record_date": rec.record_date.isoformat() if rec.record_date else None,
        "text": rec.text,
        "text_checked": rec.text_checked,
        "notes": rec.notes,
        "explanation": rec.explanation,
        "source": rec.source.value,
    }


def _observation_json(obs: Observation) -> dict[str, Any]:
    return {
        "id": obs.id,
        "status": obs.status.value,
        "summary": obs.summary,
        "photo_url": f"/api/photos/{obs.photo_id}" if obs.photo_id else None,
        "photo_id": obs.photo_id,
        "safety": obs.safety_matched,
        "cannot_assess": list(CANNOT_ASSESS),
        "created_at": obs.created_at.isoformat(),
    }


def _event_json(event: ChatEvent) -> dict[str, str]:
    kind = {SafetyEvent: "safety", ReplyChunk: "chunk", ErrorEvent: "error", NoteEvent: "note"}[type(event)]
    return {"type": kind, **asdict(event)}
