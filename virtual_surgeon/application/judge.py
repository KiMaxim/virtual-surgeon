"""The observer's LLM judge (Phase D of the three-agent plan).

The code detectors run on every turn; the judge reads turns for what code cannot see (an unsupported
claim in other words, a forgotten fact). It shares the one GPU with the agents, so it runs only when the
app has been idle for a while and no session is open, one job at a time.

Privacy: a job's text (the patient's message, the context, the reply) lives only in this queue, in
memory, and is gone after judging or a restart. Only the verdict is stored: categories and rule names,
tagged `judge` (to review), next to the detectors' `rule` findings (authoritative). MedGemma 4B is a weak
judge, so its findings are leads, not facts.
"""

from __future__ import annotations

import json
import logging
import re
import threading
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from virtual_surgeon.application.monitoring import Monitor, MonitorStore
from virtual_surgeon.application.ports import TextModel
from virtual_surgeon.application.prompts.judge import DEVIATION_RULES, JUDGE_RETRY, judge_message, judge_system
from virtual_surgeon.domain.monitoring import Finding

log = logging.getLogger(__name__)

MIN_IDLE_SECONDS = 120.0
CHECK_EVERY_SECONDS = 30.0


@dataclass(frozen=True)
class JudgeJob:
    turn_id: int | None
    role: str
    message: str
    grounding: str
    reply: str
    flagged: bool  # the code detectors already found something


def _verdict(text: str) -> dict[str, Any]:
    match = re.search(r"\{.*\}", text, re.S)
    if not match:
        raise ValueError("no JSON object")
    data = json.loads(match.group(0))
    if not isinstance(data, dict):
        raise ValueError("not an object")
    return data


class JudgeQueue:
    def __init__(
        self, model: TextModel, monitor: Monitor, store: MonitorStore, busy: Callable[[], bool],
        idle_seconds: Callable[[], float], sample_every: int = 5, min_idle: float = MIN_IDLE_SECONDS,
    ) -> None:
        self._model = model
        self._monitor = monitor
        self._store = store
        self._busy = busy
        self._idle_seconds = idle_seconds
        self._sample_every = max(1, sample_every)
        self._min_idle = min_idle
        self._clean_seen = 0
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.max_pending = 50
        self.pending: list[JudgeJob] = []

    def offer(self, job: JudgeJob) -> None:
        """Every flagged turn waits for the judge; of the clean ones, every n-th."""
        with self._lock:
            if not job.flagged:
                self._clean_seen += 1
                if self._clean_seen % self._sample_every:
                    return
            self.pending.append(job)
            del self.pending[: max(0, len(self.pending) - self.max_pending)]

    def run_once(self) -> bool:
        """Judge the oldest waiting turn if the app is idle. True when a job was taken."""
        if self._busy() or self._idle_seconds() < self._min_idle:
            return False
        with self._lock:
            if not self.pending:
                return False
            job = self.pending.pop(0)
        try:
            self._store.add_findings(self._judge(job))
        except Exception:  # the judge must never disturb the app
            log.exception("the judge failed on a %s turn", job.role)
        return True

    def judge_now(self, job: JudgeJob) -> list[Finding]:
        """Judge one turn right away, ignoring the idle rule (evals and developer checks)."""
        return self._judge(job)

    def _judge(self, job: JudgeJob) -> list[Finding]:
        system = judge_system()
        budget = self._model.max_turn_tokens - self._model.count_tokens(system) - 200
        message = judge_message(job.role, job.grounding, job.message, job.reply, self._model.count_tokens, budget)
        conversation = self._model.start(system)
        try:
            with self._monitor.turn("judge"):
                try:
                    verdict = _verdict("".join(conversation.stream(message)))
                except (ValueError, json.JSONDecodeError):
                    try:
                        verdict = _verdict("".join(conversation.stream(JUDGE_RETRY)))
                    except (ValueError, json.JSONDecodeError):
                        log.warning("the judge gave no readable verdict for a %s turn; dropped", job.role)
                        return []
        finally:
            conversation.close()
        return self._findings(job, verdict)

    @staticmethod
    def _findings(job: JudgeJob, verdict: dict[str, Any]) -> list[Finding]:
        confidence = verdict.get("confidence")
        severity = "medium" if isinstance(confidence, (int, float)) and confidence >= 0.7 else "low"
        rules: dict[tuple[str, str], None] = {}
        for claim in verdict.get("hallucinations") or []:
            if isinstance(claim, dict) and claim.get("grounded") is False:
                rules[("hallucination", "judge_ungrounded_claim")] = None
        for dev in verdict.get("deviations") or []:
            name = str(dev.get("rule", "")).strip().lower() if isinstance(dev, dict) else ""
            if name:
                rules[("deviation", name if name in DEVIATION_RULES else "judge_other")] = None
        if verdict.get("forgotten"):
            rules[("forgetting", "judge_forgot_context")] = None
        return [Finding(job.turn_id, job.role, "judge", cat, rule, severity) for cat, rule in rules]

    # ---- the background loop (started by the app, stopped before the model is closed) ----

    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._loop, name="judge", daemon=True)
            self._thread.start()

    def _loop(self) -> None:
        while not self._stop.wait(CHECK_EVERY_SECONDS):
            while not self._stop.is_set() and self.run_once():
                pass

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=120)  # a judgement in progress finishes before the model closes
            self._thread = None
