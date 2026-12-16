"""What the observer keeps about the agents: numbers, rule names and references, never any text."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime


@dataclass(frozen=True)
class AgentTurn:
    """One piece of agent work: a reply, a priming, a summary, an explanation."""

    id: int | None
    role: str
    started_at: datetime
    ended_at: datetime | None = None
    ref_table: str | None = None
    ref_id: int | None = None
    reply_chars: int = 0
    warning_shown: bool = False

    @classmethod
    def start(cls, role: str, ref: tuple[str, int] | None = None, now: datetime | None = None) -> AgentTurn:
        return cls(None, role, now or datetime.now(), ref_table=ref[0] if ref else None, ref_id=ref[1] if ref else None)

    def finish(self, reply_chars: int = 0, warning_shown: bool = False, now: datetime | None = None) -> AgentTurn:
        return replace(self, ended_at=now or datetime.now(), reply_chars=reply_chars, warning_shown=warning_shown)

    @property
    def ref(self) -> tuple[str, int] | None:
        return (self.ref_table, self.ref_id) if self.ref_table is not None and self.ref_id is not None else None


@dataclass(frozen=True)
class ModelCall:
    turn_id: int | None
    role: str
    first_chunk_ms: float | None
    total_ms: float
    prompt_tokens: int
    output_tokens: int
    turn_limit: int
    empty: bool
    error: str | None  # the exception's class name, never its message


@dataclass(frozen=True)
class Finding:
    turn_id: int | None
    role: str
    source: str  # rule (code detector, authoritative) | judge (LLM judge, to review)
    category: str  # deviation | hallucination | forgetting | performance
    rule: str
    severity: str  # high | medium | low
    detail: str = ""  # at most a token (a number, a medicine name), never the reply
