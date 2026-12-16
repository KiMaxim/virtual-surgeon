"""The rehab agent: the prescribed program, a deterministic session player, and a coach that only talks.

- `RehabService` keeps the program. An exercise counts only once the patient confirms who prescribed it.
- `SessionPlayer` runs a session in code: pre-check (safety net, pain, symptoms), sets in order, stop rules
  between sets. Its result goes to the shared record, so the consultant sees it.
- `RehabCoach` is a MedGemma role: it explains prescribed exercises, answers questions and reads a checked
  physio sheet into proposals. It never adds exercises or numbers; the stop rules never depend on it.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from datetime import date, datetime
from typing import Any

from virtual_surgeon.application.care_record import CareRecord
from virtual_surgeon.application.consultant import ChatEvent, ErrorEvent, ReplyChunk, SafetyEvent
from virtual_surgeon.application.monitoring import Monitor, NullMonitor
from virtual_surgeon.application.ports import Conversation, RehabRepository, TextModel
from virtual_surgeon.application.prompts.coach import (
    COACH_PRIME_OPEN,
    EXTRACT_ONE,
    EXTRACT_RETRY,
    EXTRACT_RETRY_ONE,
    EXTRACT_SPLIT,
    EXTRACT_SYSTEM,
    build_coach_rules,
    explain_request,
    numbers,
)
from virtual_surgeon.application.prompts.context import news_note
from virtual_surgeon.domain.care import Agent, CareKind
from virtual_surgeon.domain.facts import Source
from virtual_surgeon.domain.medical_records import MedicalRecord, RecordKind
from virtual_surgeon.domain.quality.checks import Facts
from virtual_surgeon.domain.rehab import (
    BODY_PARTS,
    ItemStatus,
    Prescriber,
    ProgramItem,
    RehabSession,
    SessionSet,
    SessionState,
    StopReason,
    Symptom,
    check_stop,
    pre_check,
)
from virtual_surgeon.domain.safety.text_rules import check_message

log = logging.getLogger(__name__)

STOP_PAIN = ("Stop this exercise now and rest. Your pain went up, so the session ends here for today. "
             "Tell your physiotherapist or surgeon about it.")
STOP_CHECK = ("Stop now and don't continue today. New numbness, a block or snap, or new swelling or wound changes "
              "should be checked: please contact your surgeon or the hospital today.")
REST_TODAY = ("Your pain is above the limit for exercising, so rest today. "
              "If it stays high or gets worse, contact your surgeon.")
STOPPED_BY_PATIENT = "Session stopped. Rest now."
NO_PROGRAM = ("There is no confirmed program yet. Add the exercises your surgeon or physiotherapist gave you, "
              "or upload their sheet, and confirm who prescribed them.")
_MESSAGES = {
    StopReason.SHARP_PAIN: STOP_PAIN, StopReason.PAIN_RISE: STOP_PAIN, StopReason.PAIN_OVER_LIMIT: STOP_PAIN,
    StopReason.NUMBNESS: STOP_CHECK, StopReason.BLOCK_OR_SNAP: STOP_CHECK, StopReason.SWELLING_OR_WOUND: STOP_CHECK,
    StopReason.PATIENT: STOPPED_BY_PATIENT,
}


# ---- the program ----

class RehabService:
    def __init__(self, rehab: RehabRepository, care: CareRecord) -> None:
        self._rehab = rehab
        self._care = care

    def program(self) -> list[ProgramItem]:
        return self._rehab.items(self._care.patient.id, [ItemStatus.ACTIVE])

    def proposed(self) -> list[ProgramItem]:
        return self._rehab.items(self._care.patient.id, [ItemStatus.PROPOSED])

    def add_manual(
        self, *, name: str, body_part: str, instructions: str, prescribed_by: Prescriber, approved_on: date,
        sets: int | None = None, reps: int | None = None, hold_seconds: int | None = None,
        sessions_per_day: int | None = None, limits: str = "", pain_limit: int | None = None,
    ) -> ProgramItem:
        """What the patient types in from what they were told: active at once, marked patient_reported."""
        item = self._rehab.add_item(ProgramItem(
            id=None, patient_id=self._care.patient.id, name=name, body_part=body_part, instructions=instructions,
            sets=sets, reps=reps, hold_seconds=hold_seconds, sessions_per_day=sessions_per_day, limits=limits,
            pain_limit=pain_limit, approved_by=prescribed_by, approved_on=approved_on, source=Source.PATIENT_REPORTED,
            status=ItemStatus.ACTIVE,
        ))
        self._changed(item, "Added", Source.PATIENT_REPORTED)
        return item

    def propose(
        self, *, name: str, body_part: str, instructions: str, source_record_id: int | None,
        sets: int | None = None, reps: int | None = None, hold_seconds: int | None = None,
        sessions_per_day: int | None = None, limits: str = "", pain_limit: int | None = None,
    ) -> ProgramItem:
        """Read from a checked document: waits for the patient to confirm who prescribed it and when."""
        return self._rehab.add_item(ProgramItem(
            id=None, patient_id=self._care.patient.id, name=name, body_part=body_part, instructions=instructions,
            sets=sets, reps=reps, hold_seconds=hold_seconds, sessions_per_day=sessions_per_day, limits=limits,
            pain_limit=pain_limit, approved_by=None, approved_on=None, source=Source.CONFIRMED_BY_DOC,
            status=ItemStatus.PROPOSED, source_record_id=source_record_id,
        ))

    def confirm(self, item_id: int, approved_by: Prescriber, approved_on: date, body_part: str | None = None) -> ProgramItem:
        """`body_part`: the patient's correction of the part the model read (it decides whether the camera counts)."""
        item = self._own(item_id)
        if body_part is not None:
            item = replace(item, body_part=body_part)  # validated by ProgramItem
        confirmed = self._rehab.update_item(item.confirmed(approved_by, approved_on))
        self._changed(confirmed, "Confirmed", confirmed.source)
        return confirmed

    def remove(self, item_id: int) -> ProgramItem:
        removed = self._rehab.update_item(replace(self._own(item_id), status=ItemStatus.REMOVED))
        self._changed(removed, "Removed", Source.PATIENT_REPORTED)
        return removed

    def _own(self, item_id: int) -> ProgramItem:
        item = self._rehab.get_item(item_id)
        if item is None or item.patient_id != self._care.patient.id:
            raise KeyError(f"no program item {item_id}")
        return item

    def _changed(self, item: ProgramItem, what: str, source: Source) -> None:
        who = f" ({item.approved_by.value}, {item.approved_on:%Y-%m-%d})" if item.approved_by and item.approved_on else ""
        self._care.record(CareKind.PROGRAM_CHANGE, Agent.COACH, source,
                          f"{what}: {item.name}, {numbers(item)}{who}.", ref=("rehab_program_items", item.id or 0))


# ---- the session player: deterministic ----

CAMERA_BODY_PARTS = frozenset({"elbow", "shoulder"})  # what the camera counts and times (domain/elbow/exercise.py)

@dataclass(frozen=True)
class Step:
    item_id: int
    item_name: str
    instructions: str
    set_no: int
    sets: int
    reps: int | None
    hold_seconds: int | None
    body_part: str = "other"
    camera: bool = False  # the camera can count or time it: elbow bending, and raising the arm at the shoulder


@dataclass(frozen=True)
class StartResult:
    allowed: bool
    reason: StopReason | None
    message: str
    step: Step | None = None


@dataclass(frozen=True)
class SetResult:
    step: Step | None
    finished: bool
    stopped: StopReason | None
    message: str


def _step(state: SessionState) -> Step | None:
    if state.done:
        return None
    i = state.item
    assert i.id is not None
    return Step(i.id, i.name, i.instructions, state.set_no, i.sets or 1, i.reps, i.hold_seconds, i.body_part,
                i.body_part in CAMERA_BODY_PARTS)


class SessionPlayer:
    """One session at a time. Every decision here is code; the coach may talk alongside, never decide."""

    def __init__(self, rehab: RehabRepository, care: CareRecord, now: Callable[[], datetime] = datetime.now) -> None:
        self._rehab = rehab
        self._care = care
        self._now = now
        self._session: RehabSession | None = None
        self._state: SessionState | None = None
        self._stopped: tuple[StopReason, str, int] | None = None  # reason, item name, set
        self._sets_done: dict[int, int] = {}

    @property
    def active(self) -> bool:
        return self._session is not None

    def start(self, pain: int, symptoms: set[Symptom], note: str) -> StartResult:
        if self._session is not None:
            raise RuntimeError("a session is already running")
        program = self._rehab.items(self._care.patient.id, [ItemStatus.ACTIVE])
        if not program:
            return StartResult(False, None, NO_PROGRAM)
        safety = check_message(note) if note.strip() else None
        limits = [i.pain_limit for i in program if i.pain_limit is not None]
        reason = pre_check(pain, symptoms, warning_sign=bool(safety and safety.flags),
                           pain_limit=min(limits) if limits else None)
        if reason is StopReason.WARNING_SIGN:
            assert safety is not None
            labels = "; ".join(safety.matched)
            self._care.record(CareKind.SAFETY_FLAG, Agent.COACH, Source.PATIENT_REPORTED,
                              f"Warning sign before rehab ({', '.join(sorted(f.value for f in safety.flags))}): {labels}. "
                              "No session; the urgent message was shown.")
            return StartResult(False, reason, safety.response() or STOP_CHECK)
        if reason is not None:
            self._care.record(CareKind.COACH_NOTE, Agent.COACH, Source.PATIENT_REPORTED,
                              f"Rehab session not started ({reason.value}); pain {pain}/10.")
            return StartResult(False, reason, REST_TODAY if reason is StopReason.PAIN_OVER_LIMIT else STOP_CHECK)
        self._session = self._rehab.start_session(self._care.patient.id, pain, self._now())
        self._state = SessionState.begin(program)
        self._stopped, self._sets_done = None, {}
        return StartResult(True, None, "Let's begin.", _step(self._state))

    def current(self) -> Step | None:
        return _step(self._state) if self._state else None

    def recent(self, limit: int = 10) -> list[RehabSession]:
        return self._rehab.recent_sessions(self._care.patient.id, limit=limit)

    def log_set(
        self, reps_done: int, pain_now: int, symptoms: set[Symptom], counted_by: str = "patient",
        angle_deg: float | None = None,
    ) -> SetResult:
        """`counted_by` "camera" when the camera counted the reps or timed the hold (the patient confirmed the number);
        the stop rules run the same either way."""
        session, state = self._require()
        item = state.item
        assert item.id is not None
        self._rehab.add_set(SessionSet(None, session.id, item.id, state.set_no, max(0, reps_done), pain_now,
                                       "camera" if counted_by == "camera" else "patient", angle_deg))
        self._sets_done[item.id] = self._sets_done.get(item.id, 0) + 1
        reason = check_stop(session.pain_before, pain_now, item.pain_limit, symptoms)
        if reason is not None:
            self._stopped = (reason, item.name, state.set_no)
            return SetResult(None, False, reason, _MESSAGES[reason])
        nxt = self._state = state.after_set()
        return SetResult(_step(nxt), nxt.done, None, "Well done." if nxt.done else "Next set.")

    def stop(self) -> SetResult:
        _, state = self._require()
        if self._stopped is None:
            self._stopped = (StopReason.PATIENT, state.item.name if not state.done else "", state.set_no)
        return SetResult(None, False, self._stopped[0], _MESSAGES[self._stopped[0]])

    def finish(self, pain_after: int) -> RehabSession:
        session, state = self._require()
        reason = self._stopped[0] if self._stopped else None
        completed = state.done and reason is None
        done = self._rehab.finish_session(session.id, pain_after, reason, completed, self._now())
        progress = ", ".join(f"{i.name} {self._sets_done.get(i.id or 0, 0)}/{i.sets or 1} sets" for i in state.items)
        outcome = "completed" if completed else f"stopped ({reason.value})" if reason else "ended early"
        self._care.record(CareKind.REHAB_SESSION, Agent.COACH, Source.PATIENT_REPORTED,
                          f"Rehab session {outcome}: {progress}; pain {session.pain_before} → {pain_after}.",
                          data={"pain_before": session.pain_before, "pain_after": pain_after,
                                "stop_reason": reason.value if reason else None},
                          ref=("rehab_sessions", session.id))
        if self._stopped is not None and reason is not None and reason is not StopReason.PATIENT:
            _, name, set_no = self._stopped
            self._care.record(CareKind.COACH_NOTE, Agent.COACH, Source.PATIENT_REPORTED,
                              f"Stopped for {reason.value} during {name} (set {set_no}). Worth raising in consultation.",
                              ref=("rehab_sessions", session.id))
        elif pain_after - session.pain_before >= 2:
            self._care.record(CareKind.COACH_NOTE, Agent.COACH, Source.PATIENT_REPORTED,
                              f"Pain rose from {session.pain_before} to {pain_after} over the session.",
                              ref=("rehab_sessions", session.id))
        self._session, self._state, self._stopped = None, None, None
        return done

    def _require(self) -> tuple[RehabSession, SessionState]:
        if self._session is None or self._state is None:
            raise RuntimeError("no session is running")
        return self._session, self._state


# ---- the coach: talks, never prescribes ----

_NUMBERED_ROW = re.compile(r"^\s*\d{1,2}[.)]?\s+[A-Za-zА-Яа-яЁё]", re.M)
MAX_EXERCISES = 15


def _ask(conversation: Conversation, message: str, retry: str, parse: Callable[[str], Any]) -> Any:
    """One question, with one retry when the answer can't be parsed."""
    try:
        return parse("".join(conversation.stream(message)))
    except (ValueError, json.JSONDecodeError):
        return parse("".join(conversation.stream(retry)))


def _parse_names(text: str) -> list[str]:
    """The exercise names, in order. Objects with a "name" are accepted too (a model that answered with details)."""
    match = re.search(r"\[.*\]", text, re.S)
    if not match:
        raise ValueError("no JSON array in the answer")
    data = json.loads(match.group(0))
    if not isinstance(data, list):
        raise ValueError("the answer is not a list of exercise names")
    names: list[str] = []
    for entry in data:
        name = str(entry.get("name", "") if isinstance(entry, dict) else entry).strip()
        if name and name.lower() not in {x.lower() for x in names}:
            names.append(name[:120])
    return names


def _parse_one(text: str, n: int, name: str) -> dict[str, Any]:
    """One exercise's details. A whole array is accepted too: the entry with this name, else the n-th."""
    array = re.search(r"\[.*\]", text, re.S)
    if array:
        try:
            data = json.loads(array.group(0))
        except json.JSONDecodeError:
            data = None
        if isinstance(data, list):
            entries = [d for d in data if isinstance(d, dict)]
            same = [d for d in entries if str(d.get("name", "")).strip().lower() == name.lower()]
            if same or len(entries) >= n:
                return {**(same[0] if same else entries[n - 1]), "name": name}
    match = re.search(r"\{.*\}", text, re.S)
    if not match:
        raise ValueError("no JSON object in the answer")
    data = json.loads(match.group(0))
    if not isinstance(data, dict):
        raise ValueError("the answer is not one exercise")
    return {**data, "name": name}


def _int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


class RehabCoach:
    def __init__(self, care: CareRecord, rehab: RehabRepository, model: TextModel, medical_doc: str,
                 monitor: Monitor | None = None) -> None:
        self._care = care
        self._rehab = rehab
        self._model = model
        self._rules = build_coach_rules(medical_doc)
        self._monitor = monitor or NullMonitor()
        self._conversation: Conversation | None = None
        self._file = ""
        self._seen_event = 0  # the newest shared-record entry this conversation already knows
        self.questions = 0

    def open(self) -> None:
        """Prime a coaching conversation in two turns: the rules, then the rehab file. A failure is logged;
        the next question tries again."""
        self.close()
        budget = self._model.max_turn_tokens
        self._seen_event = self._care.latest_event_id()
        self._file = self._care.context_for("coach", self._model.count_tokens, budget)
        self._conversation = self._model.start(self._rules)
        try:
            with self._monitor.turn("coach_prime"):
                for message in (COACH_PRIME_OPEN, self._file):
                    if not "".join(self._conversation.stream(message)).strip():
                        raise RuntimeError("the model returned an empty answer")
        except Exception:
            log.warning("priming the rehab coach failed; the next question tries again", exc_info=True)
            self.close()

    def close(self) -> None:
        if self._conversation is not None:
            self._conversation.close()
            self._conversation = None

    def ask(self, question: str) -> Iterator[ChatEvent]:
        safety = check_message(question)
        text = safety.response()
        if text is not None:
            self._care.record(CareKind.SAFETY_FLAG, Agent.COACH, Source.PATIENT_REPORTED,
                              f"Warning sign raised with the coach ({', '.join(sorted(f.value for f in safety.flags))}): "
                              f"{'; '.join(safety.matched)}. The urgent message was shown.")
            yield SafetyEvent(text)
            return  # no coaching after a warning sign
        self.questions += 1
        yield from self._reply(question, question)

    def explain(self, item_id: int) -> Iterator[ChatEvent]:
        item = self._rehab.get_item(item_id)
        if item is None or not item.exercisable or item.patient_id != self._care.patient.id:
            yield ErrorEvent("That exercise is not in your confirmed program.")
            return
        yield from self._reply(explain_request(item), "")

    def _reply(self, message: str, patient_words: str) -> Iterator[ChatEvent]:
        if self._conversation is None:
            self.open()
        if self._conversation is None:
            yield ErrorEvent("The coach is not available right now. Please try again in a moment.")
            return
        news = self._care.news_since(self._seen_event)  # sessions, program changes and the consultant's notes
        if news:
            message = f"{news_note(news)}\n{message}"
            self._seen_event = max(e.id or 0 for e in news)
        with self._monitor.turn("coach", message=patient_words, grounding=f"{self._rules}\n{self._file}\n{message}",
                                facts=Facts(operated_side=self._care.patient.operated_side)):
            try:
                for chunk in self._conversation.stream(message):
                    yield ReplyChunk(chunk)
            except Exception as exc:  # native model code
                log.exception("the rehab coach's model failed")
                self.close()
                yield ErrorEvent(f"The model failed to answer ({type(exc).__name__}). Please try again.")

    def extract_program(self, record: MedicalRecord) -> list[ProgramItem]:
        """A checked physio sheet or surgeon's note → proposed items the patient must confirm one by one."""
        if record.kind is not RecordKind.DOCUMENT or not record.text_checked:
            raise ValueError("only a document whose text the patient checked can be read into a program")
        service = RehabService(self._rehab, self._care)
        conversation = self._model.start(EXTRACT_SYSTEM)
        try:
            with self._monitor.turn("coach_extract", grounding=record.text):
                names = _ask(conversation, record.text, EXTRACT_RETRY, _parse_names)
                if len(names) == 1 and len(_NUMBERED_ROW.findall(record.text)) >= 2:
                    names = _ask(conversation, EXTRACT_SPLIT, EXTRACT_RETRY, _parse_names)
                rows = []
                for n, name in enumerate(names[:MAX_EXERCISES], 1):
                    try:
                        rows.append(_ask(conversation, EXTRACT_ONE.format(n=n, name=name), EXTRACT_RETRY_ONE,
                                         lambda text, n=n, name=name: _parse_one(text, n, name)))
                    except (ValueError, json.JSONDecodeError):
                        log.warning("exercise %d of the sheet not read; proposed with its name only", n)
                        rows.append({"name": name})
        except (ValueError, json.JSONDecodeError) as exc:
            raise ValueError(f"could not read exercises from the document: {exc}") from exc
        finally:
            conversation.close()
        proposed = []
        for row in rows:
            part = str(row.get("body_part", "other")).lower()
            proposed.append(service.propose(
                name=str(row["name"]).strip()[:120], body_part=part if part in BODY_PARTS else "other",
                instructions=str(row.get("instructions") or ""), source_record_id=record.id,
                sets=_int(row.get("sets")), reps=_int(row.get("reps")), hold_seconds=_int(row.get("hold_seconds")),
                sessions_per_day=_int(row.get("sessions_per_day")), limits=str(row.get("limits") or ""),
                pain_limit=_int(row.get("pain_limit")),
            ))
        return proposed
