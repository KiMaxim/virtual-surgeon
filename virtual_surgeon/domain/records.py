"""Plain records the application works with. Persistence maps its tables to and from these."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from virtual_surgeon.domain.facts import Source

SIDES = ("left", "right")
ARMS = ("operated", "healthy")
CHAT_ROLES = ("user", "assistant", "safety", "observation", "record")
# safety = fixed safety-net text; observation = photo analysis; record = an X-ray or document added to the records


@dataclass(frozen=True)
class Patient:
    id: int
    operated_side: str | None  # None = unknown
    extension_target_deg: float | None  # personal "fully straight" from the healthy arm; None = use 180


@dataclass(frozen=True)
class Measurement:
    id: int
    patient_id: int
    arm: str  # "operated" | "healthy"
    side: str  # "left" | "right"
    measured_at: datetime
    angle_deg: float  # best steady interior angle; 180 = straight
    target_deg: float  # what counted as fully straight at measurement time
    deficit_deg: float
    source: Source


@dataclass(frozen=True)
class ChatSession:
    id: int
    patient_id: int
    started_at: datetime
    summary: str | None  # model-written summary of what the patient reported


@dataclass(frozen=True)
class ChatMessage:
    id: int
    chat_id: int
    role: str
    content: str
    safety_flags: str  # comma-separated
    created_at: datetime
    observation_id: int | None = None  # set on "observation" messages
    record_id: int | None = None  # set on "record" messages


@dataclass(frozen=True)
class StoredPhoto:
    id: str  # random, also the file name
    patient_id: int
    taken_at: datetime
    source: str  # "camera" | "upload"


def require(value: str, allowed: tuple[str, ...], name: str) -> None:
    if value not in allowed:
        raise ValueError(f"{name} must be one of {allowed}, got {value!r}")
