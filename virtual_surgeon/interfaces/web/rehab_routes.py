"""The rehab agent's web API: the program, the session player and the coach.

Decisions (what is in the program, when a session stops) are made by the application in code; these
routes only translate. The coach talks over `/ws/rehab`, like the consultant over `/ws/chat`.
"""

from __future__ import annotations

import asyncio
import logging
import threading
from dataclasses import asdict, dataclass
from datetime import date
from typing import Any

from fastapi import APIRouter, FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field

from virtual_surgeon.application.consultant import ChatEvent, ErrorEvent, NoteEvent, ReplyChunk, SafetyEvent
from virtual_surgeon.application.exercise_tracking import ExerciseTracker
from virtual_surgeon.application.ports import MedicalRecordRepository
from virtual_surgeon.application.rehab import RehabCoach, RehabService, SessionPlayer, Step
from virtual_surgeon.domain.rehab import BODY_PARTS, Prescriber, ProgramItem, RehabSession, Symptom

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class RehabApi:
    program: RehabService
    player: SessionPlayer
    coach: RehabCoach
    records: MedicalRecordRepository
    tracker: ExerciseTracker | None = None  # the camera's rep counter and hold timer


class ItemIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    body_part: str
    instructions: str = Field(default="", max_length=4_000)
    sets: int | None = Field(default=None, ge=1, le=20)
    reps: int | None = Field(default=None, ge=1, le=100)
    hold_seconds: int | None = Field(default=None, ge=1, le=600)
    sessions_per_day: int | None = Field(default=None, ge=1, le=12)
    limits: str = Field(default="", max_length=1_000)
    pain_limit: int | None = Field(default=None, ge=0, le=10)
    prescribed_by: Prescriber
    approved_on: date


class ConfirmIn(BaseModel):
    approved_by: Prescriber
    approved_on: date
    body_part: str | None = None


class StartIn(BaseModel):
    pain: int = Field(ge=0, le=10)
    symptoms: list[Symptom] = []
    note: str = Field(default="", max_length=2_000)


class SetIn(BaseModel):
    reps: int = Field(ge=0, le=200)
    pain: int = Field(ge=0, le=10)
    symptoms: list[Symptom] = []
    counted_by: str = Field(default="patient", pattern="^(patient|camera)$")
    angle: float | None = Field(default=None, ge=0, le=360)


class TrackIn(BaseModel):
    mode: str = Field(pattern="^(reps|hold)$")
    target: int | None = Field(default=None, ge=1, le=600)
    joint: str = Field(default="elbow", pattern="^(elbow|shoulder)$")


class FinishIn(BaseModel):
    pain: int = Field(ge=0, le=10)


class ExtractIn(BaseModel):
    record_id: int


def _item(i: ProgramItem) -> dict[str, Any]:
    d = asdict(i)
    for key in ("approved_by", "source", "status"):
        d[key] = getattr(i, key).value if getattr(i, key) is not None else None
    d["approved_on"] = i.approved_on.isoformat() if i.approved_on else None
    return d


def _session(s: RehabSession) -> dict[str, Any]:
    return {"id": s.id, "started_at": s.started_at.isoformat(), "pain_before": s.pain_before, "pain_after": s.pain_after,
            "stop_reason": s.stop_reason.value if s.stop_reason else None, "completed": s.completed}


def _step(step: Step | None) -> dict[str, Any] | None:
    return asdict(step) if step else None


def _event(event: ChatEvent) -> dict[str, str]:
    kind = {SafetyEvent: "safety", ReplyChunk: "chunk", ErrorEvent: "error", NoteEvent: "note"}[type(event)]
    return {"type": kind, **asdict(event)}


def add_rehab_routes(router: FastAPI | APIRouter, api: RehabApi) -> None:
    """Registered straight on the app (not as an included router) so the route table stays flat."""
    lock = threading.Lock()  # one session action or coach reply at a time

    @router.get("/api/rehab")
    def overview() -> dict[str, Any]:
        return {
            "program": [_item(i) for i in api.program.program()],
            "proposed": [_item(i) for i in api.program.proposed()],
            "session": {"active": api.player.active, "step": _step(api.player.current())},
            "recent": [_session(s) for s in api.player.recent()],
            "body_parts": list(BODY_PARTS),
        }

    @router.post("/api/rehab/items")
    def add(item: ItemIn) -> dict[str, Any]:
        try:
            return _item(api.program.add_manual(**item.model_dump()))
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @router.post("/api/rehab/items/{item_id}/confirm")
    def confirm(item_id: int, body: ConfirmIn) -> dict[str, Any]:
        try:
            return _item(api.program.confirm(item_id, body.approved_by, body.approved_on, body.body_part))
        except KeyError as exc:
            raise HTTPException(404, "no such exercise") from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @router.delete("/api/rehab/items/{item_id}")
    def remove(item_id: int) -> dict[str, Any]:
        try:
            return _item(api.program.remove(item_id))
        except KeyError as exc:
            raise HTTPException(404, "no such exercise") from exc

    @router.post("/api/rehab/extract")
    def extract(body: ExtractIn) -> dict[str, Any]:
        record = api.records.get(body.record_id)
        if record is None:
            raise HTTPException(404, "no such record")
        with lock:
            try:
                return {"proposed": [_item(i) for i in api.coach.extract_program(record)]}
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc

    @router.post("/api/rehab/session/start")
    def start(body: StartIn) -> dict[str, Any]:
        with lock:
            if api.player.active:
                raise HTTPException(409, "a session is already running")
            r = api.player.start(body.pain, set(body.symptoms), body.note)
            return {"allowed": r.allowed, "reason": r.reason.value if r.reason else None, "message": r.message,
                    "step": _step(r.step)}

    @router.post("/api/rehab/session/set")
    def log_set(body: SetIn) -> dict[str, Any]:
        with lock:
            if not api.player.active:
                raise HTTPException(409, "no session is running")
            r = api.player.log_set(body.reps, body.pain, set(body.symptoms), body.counted_by, body.angle)
            return {"step": _step(r.step), "finished": r.finished, "stopped": r.stopped.value if r.stopped else None,
                    "message": r.message}

    def _tracker() -> ExerciseTracker:
        if api.tracker is None:
            raise HTTPException(503, "The camera isn't available for exercises.")
        return api.tracker

    @router.post("/api/rehab/track/start")
    def track_start(body: TrackIn) -> dict[str, Any]:
        try:
            return _tracker().start(body.mode, body.target, body.joint)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @router.get("/api/rehab/track")
    def track() -> dict[str, Any]:
        return _tracker().snapshot()

    @router.post("/api/rehab/track/stop")
    def track_stop() -> dict[str, Any]:
        return _tracker().stop()

    @router.post("/api/rehab/session/stop")
    def stop() -> dict[str, Any]:
        with lock:
            if not api.player.active:
                raise HTTPException(409, "no session is running")
            r = api.player.stop()
            return {"stopped": r.stopped.value if r.stopped else None, "message": r.message}

    @router.post("/api/rehab/session/finish")
    def finish(body: FinishIn) -> dict[str, Any]:
        with lock:
            if not api.player.active:
                raise HTTPException(409, "no session is running")
            return _session(api.player.finish(body.pain))

    @router.websocket("/ws/rehab")
    async def coach_ws(ws: WebSocket) -> None:
        await ws.accept()
        loop = asyncio.get_running_loop()
        try:
            while True:
                request = await ws.receive_json()
                queue: asyncio.Queue[dict[str, str] | None] = asyncio.Queue()

                def produce(request: dict[str, Any] = request, queue: asyncio.Queue[dict[str, str] | None] = queue) -> None:
                    try:
                        with lock:
                            if request.get("type") == "explain":
                                events = api.coach.explain(int(request.get("item_id", 0)))
                            else:
                                events = api.coach.ask(str(request.get("text", "")))
                            for event in events:
                                loop.call_soon_threadsafe(queue.put_nowait, _event(event))
                    except Exception as exc:  # keep the connection; say what broke
                        log.exception("rehab coach crashed")
                        loop.call_soon_threadsafe(queue.put_nowait, _event(ErrorEvent(f"Something broke ({type(exc).__name__}).")))
                    finally:
                        loop.call_soon_threadsafe(queue.put_nowait, None)

                task = loop.run_in_executor(None, produce)
                while (event := await queue.get()) is not None:
                    await ws.send_json(event)
                await task
                await ws.send_json({"type": "done"})
        except WebSocketDisconnect:
            return
