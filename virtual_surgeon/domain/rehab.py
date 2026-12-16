"""Rehabilitation in code: the program the surgeon or physio prescribed, and the rules that stop a session.

The model never chooses exercises, numbers or progressions (knowledge/core.md, "Rehabilitation Exercises
and Progress Tracking"). A program item is exercisable only once the patient confirms who prescribed it
and when; the stop rules run here, between sets and on the patient's word, never in the model.
"""

from __future__ import annotations

import enum
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime

from virtual_surgeon.domain.facts import Source

BODY_PARTS = ("fingers", "hand", "wrist", "forearm", "elbow", "shoulder", "other")  # the operated arm only
DEFAULT_PAIN_CEILING = 5  # without a prescribed limit: stop above 5/10 (medical doc; to confirm with the surgeon)
PAIN_RISE_STOP = 2  # a rise of 2+ points during a session is "rapidly rising pain"


class Prescriber(enum.StrEnum):
    SURGEON = "surgeon"
    PHYSIO = "physio"


class ItemStatus(enum.StrEnum):
    PROPOSED = "proposed"  # read from a document, waiting for the patient to confirm it
    ACTIVE = "active"
    REMOVED = "removed"


class Symptom(enum.StrEnum):
    SHARP_PAIN = "sharp_pain"
    NUMBNESS = "numbness"  # new or worse numbness, tingling or weakness
    BLOCK_OR_SNAP = "block_or_snap"  # a hard block, a click or a snap
    SWELLING_OR_WOUND = "swelling_or_wound"  # new swelling or a change in the wound


class StopReason(enum.StrEnum):
    WARNING_SIGN = "warning_sign"  # the safety net fired: urgent message, no session
    SHARP_PAIN = "sharp_pain"
    NUMBNESS = "numbness"
    BLOCK_OR_SNAP = "block_or_snap"
    SWELLING_OR_WOUND = "swelling_or_wound"
    PAIN_RISE = "pain_rise"
    PAIN_OVER_LIMIT = "pain_over_limit"
    PATIENT = "patient"  # the patient chose to stop


_SYMPTOM_STOPS = (
    (Symptom.SHARP_PAIN, StopReason.SHARP_PAIN),
    (Symptom.BLOCK_OR_SNAP, StopReason.BLOCK_OR_SNAP),
    (Symptom.NUMBNESS, StopReason.NUMBNESS),
    (Symptom.SWELLING_OR_WOUND, StopReason.SWELLING_OR_WOUND),
)


def _bounded(name: str, value: int | None, low: int, high: int) -> None:
    if value is not None and not low <= value <= high:
        raise ValueError(f"{name} must be between {low} and {high}, got {value}")


@dataclass(frozen=True)
class ProgramItem:
    """One prescribed exercise, with the numbers exactly as the prescriber wrote them."""

    id: int | None
    patient_id: int
    name: str
    body_part: str
    instructions: str  # as written by the surgeon or physio (or as the patient typed what they were told)
    sets: int | None
    reps: int | None
    hold_seconds: int | None
    sessions_per_day: int | None
    limits: str  # free text, e.g. "no forcing, stop at pain 4/10"
    pain_limit: int | None  # 0-10, when the limits give one
    approved_by: Prescriber | None
    approved_on: date | None
    source: Source  # confirmed_by_doc (from a checked document) | patient_reported (typed by the patient)
    status: ItemStatus
    source_record_id: int | None = None

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise ValueError("an exercise needs a name")
        if self.body_part not in BODY_PARTS:
            raise ValueError(f"body_part must be one of {BODY_PARTS}")
        _bounded("sets", self.sets, 1, 20)
        _bounded("reps", self.reps, 1, 100)
        _bounded("hold_seconds", self.hold_seconds, 1, 600)
        _bounded("sessions_per_day", self.sessions_per_day, 1, 12)
        _bounded("pain_limit", self.pain_limit, 0, 10)
        if self.status is ItemStatus.ACTIVE and (self.approved_by is None or self.approved_on is None):
            raise ValueError("an active exercise must say who prescribed it and when")

    @property
    def exercisable(self) -> bool:
        return self.status is ItemStatus.ACTIVE and self.approved_by is not None

    def confirmed(self, approved_by: Prescriber, approved_on: date) -> ProgramItem:
        return replace(self, approved_by=approved_by, approved_on=approved_on, status=ItemStatus.ACTIVE)


def _ceiling(pain_limit: int | None) -> int:
    return DEFAULT_PAIN_CEILING if pain_limit is None else pain_limit


def pre_check(pain: int, symptoms: set[Symptom], warning_sign: bool, pain_limit: int | None) -> StopReason | None:
    """Before a session: a reason not to start, or None to go ahead."""
    _bounded("pain", pain, 0, 10)
    if warning_sign:
        return StopReason.WARNING_SIGN
    for symptom, reason in _SYMPTOM_STOPS:
        if symptom in symptoms:
            return reason
    if pain > _ceiling(pain_limit):
        return StopReason.PAIN_OVER_LIMIT
    return None


def check_stop(pain_before: int, pain_now: int, pain_limit: int | None, symptoms: set[Symptom]) -> StopReason | None:
    """Between sets and on the patient's word: a reason to stop now, or None to go on."""
    _bounded("pain", pain_now, 0, 10)
    for symptom, reason in _SYMPTOM_STOPS:
        if symptom in symptoms:
            return reason
    if pain_now > _ceiling(pain_limit):
        return StopReason.PAIN_OVER_LIMIT
    if pain_now - pain_before >= PAIN_RISE_STOP:
        return StopReason.PAIN_RISE
    return None


@dataclass(frozen=True)
class SessionState:
    """Where a session is: which exercisable item, which set. Pure; the session player persists it."""

    items: tuple[ProgramItem, ...]
    index: int = 0
    set_no: int = 1

    @classmethod
    def begin(cls, items: Sequence[ProgramItem]) -> SessionState:
        usable = tuple(i for i in items if i.exercisable)
        if not usable:
            raise ValueError("nothing in the program is confirmed yet")
        return cls(usable)

    @property
    def done(self) -> bool:
        return self.index >= len(self.items)

    @property
    def item(self) -> ProgramItem:
        if self.done:
            raise ValueError("the session is finished")
        return self.items[self.index]

    def after_set(self) -> SessionState:
        if self.set_no < (self.item.sets or 1):
            return replace(self, set_no=self.set_no + 1)
        return replace(self, index=self.index + 1, set_no=1)


@dataclass(frozen=True)
class RehabSession:
    id: int
    patient_id: int
    started_at: datetime
    pain_before: int
    ended_at: datetime | None = None
    pain_after: int | None = None
    stop_reason: StopReason | None = None
    completed: bool = False


@dataclass(frozen=True)
class SessionSet:
    id: int | None
    session_id: int
    item_id: int
    set_no: int
    reps_done: int
    pain_during: int | None
    counted_by: str = "patient"  # patient | camera
    angle_deg: float | None = None  # camera sets: the mean held angle (holds) or the straightest angle (reps)
