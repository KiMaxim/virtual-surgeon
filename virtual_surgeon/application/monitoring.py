"""The observer, code part: measures every model call and checks every reply, for developers only.

Agents open a turn (`with monitor.turn("consultant", ...)`); the monitored model wrappers
(infrastructure/monitoring/models.py) report each call into the open turn. When the turn ends, the
code detectors (domain/quality) check the reply against what the agent was given. The patient's words,
the context and the reply live only in memory for that check; the store keeps numbers, rule names and
references. Nothing here is ever shown to the patient, and a failure here never reaches an agent.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Protocol

from virtual_surgeon.domain.monitoring import AgentTurn, Finding, ModelCall
from virtual_surgeon.domain.quality.checks import Facts, find_issues

if TYPE_CHECKING:
    from virtual_surgeon.application.judge import JudgeQueue

log = logging.getLogger(__name__)

# Roles whose replies the content detectors read; the others (priming) are measured only.
JUDGED_ROLES = frozenset({"consultant", "coach", "document_explainer", "xray_questions", "summarizer"})
NEAR_LIMIT = 0.9  # a turn over 90% of the per-turn token limit is a warning (the GPU fails silently above it)


class MonitorStore(Protocol):
    def add_turn(self, turn: AgentTurn) -> AgentTurn: ...
    def add_call(self, call: ModelCall) -> None: ...
    def add_findings(self, findings: Sequence[Finding]) -> None: ...


@dataclass
class CallStats:
    """What a model wrapper measured; the output text stays in memory for the detectors only."""

    first_chunk_ms: float | None
    total_ms: float
    prompt_tokens: int
    output_tokens: int
    turn_limit: int
    error: str | None = None
    output: str = ""


@dataclass
class TurnContext:
    turn: AgentTurn
    message: str = ""
    grounding: str = ""
    facts: Facts = field(default_factory=Facts)
    calls: list[CallStats] = field(default_factory=list)


class MemoryMonitorStore:
    """Keeps everything in lists (tests)."""

    def __init__(self) -> None:
        self.turns: list[AgentTurn] = []
        self.calls: list[ModelCall] = []
        self.findings: list[Finding] = []
        self._lock = threading.Lock()

    def add_turn(self, turn: AgentTurn) -> AgentTurn:
        with self._lock:
            saved = replace(turn, id=len(self.turns) + 1)
            self.turns.append(saved)
            return saved

    def add_call(self, call: ModelCall) -> None:
        with self._lock:
            self.calls.append(call)

    def add_findings(self, findings: Sequence[Finding]) -> None:
        with self._lock:
            self.findings.extend(findings)


class Monitor:
    def __init__(self, store: MonitorStore, background: bool = True) -> None:
        """`background=False` stores and checks right away (tests); otherwise one worker thread does it,
        so an agent's reply never waits for the observer."""
        self._store = store
        self._local = threading.local()
        self._worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="observer") if background else None
        self.judge: JudgeQueue | None = None  # the LLM judge, when the app has one (application/judge.py)
        self._last_activity = time.monotonic()

    @property
    def store(self) -> MonitorStore:
        return self._store

    def idle_seconds(self) -> float:
        """How long since an agent (not the judge) last worked."""
        return time.monotonic() - self._last_activity

    def _stack(self) -> list[TurnContext]:
        stack = getattr(self._local, "stack", None)
        if stack is None:
            stack = self._local.stack = []
        return stack

    @contextmanager
    def turn(
        self, role: str, ref: tuple[str, int] | None = None, message: str = "", grounding: str = "",
        facts: Facts | None = None,
    ) -> Iterator[TurnContext]:
        ctx = TurnContext(AgentTurn.start(role, ref), message, grounding, facts or Facts())
        if role != "judge":
            self._last_activity = time.monotonic()
        self._stack().append(ctx)
        try:
            yield ctx
        finally:
            self._stack().remove(ctx)
            if role != "judge":
                self._last_activity = time.monotonic()
            self._submit(ctx)

    def record_call(self, stats: CallStats) -> None:
        """Called by the monitored model wrappers. A call outside any turn becomes its own turn."""
        stack = self._stack()
        if stack:
            stack[-1].calls.append(stats)
        else:
            self._submit(TurnContext(AgentTurn.start("unattributed"), calls=[stats]))

    def _submit(self, ctx: TurnContext) -> None:
        if self._worker is None:
            self._finish(ctx)
        else:
            self._worker.submit(self._finish, ctx)

    def _finish(self, ctx: TurnContext) -> None:
        try:
            reply = next((c.output for c in reversed(ctx.calls) if c.output), "")
            turn = self._store.add_turn(ctx.turn.finish(reply_chars=len(reply), warning_shown=ctx.facts.warning_shown))
            for c in ctx.calls:
                self._store.add_call(ModelCall(
                    turn_id=turn.id, role=turn.role, first_chunk_ms=c.first_chunk_ms, total_ms=c.total_ms,
                    prompt_tokens=c.prompt_tokens, output_tokens=c.output_tokens, turn_limit=c.turn_limit,
                    empty=not c.output.strip() and c.error is None, error=c.error,
                ))
            findings = self._findings(turn, ctx, reply)
            self._store.add_findings(findings)
            if self.judge is not None and turn.role in JUDGED_ROLES and reply.strip():
                from virtual_surgeon.application.judge import JudgeJob

                flagged = any(f.category != "performance" for f in findings)
                self.judge.offer(JudgeJob(turn.id, turn.role, ctx.message, ctx.grounding, reply, flagged))
        except Exception:  # the observer must never break an agent
            log.exception("the observer could not store a turn (%s)", ctx.turn.role)

    @staticmethod
    def _findings(turn: AgentTurn, ctx: TurnContext, reply: str) -> list[Finding]:
        def finding(category: str, rule: str, severity: str, detail: str = "") -> Finding:
            return Finding(turn.id, turn.role, "rule", category, rule, severity, detail)

        out = []
        if any(not c.output.strip() and c.error is None for c in ctx.calls):
            out.append(finding("performance", "empty_reply", "high"))
        if any(c.error for c in ctx.calls):
            out.append(finding("performance", "model_error", "high", next(c.error for c in ctx.calls if c.error) or ""))
        near = [c for c in ctx.calls if c.turn_limit and c.prompt_tokens > NEAR_LIMIT * c.turn_limit]
        if near:
            worst = max(c.prompt_tokens / c.turn_limit for c in near)
            out.append(finding("performance", "near_turn_limit", "medium", f"{worst:.0%} of the limit"))
        if turn.role in JUDGED_ROLES and reply.strip():
            for issue in find_issues(turn.role, reply, ctx.message, ctx.grounding, ctx.facts):
                out.append(finding(issue.category, issue.rule, issue.severity, issue.detail))
        return out

    def close(self) -> None:
        if self._worker is not None:
            self._worker.shutdown(wait=True)


class NullMonitor(Monitor):
    """Measures nothing (callers without an observer)."""

    def __init__(self) -> None:
        super().__init__(MemoryMonitorStore(), background=False)

    def _submit(self, ctx: TurnContext) -> None:
        return None
