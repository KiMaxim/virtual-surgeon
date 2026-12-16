"""The app's model roles, registered as agents for the eval harness (agent-eval-observability).

Run with the app closed (MedGemma needs the GPU memory the running app holds):

    make eval

Every run builds the role on a fresh throwaway database with the real adapters, so trials don't
share state. `register(models=...)` lets tests pass fake models; the CLI calls `register()`.
"""

from __future__ import annotations

import atexit
import tempfile
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import replace
from datetime import date, datetime
from pathlib import Path
from typing import Any

from agenteval.recorder import RunRecorder
from agenteval.registry import REGISTRY, AgentRegistry, register_callable

from evals.checks import register_checks
from evals.traced import TracedTextModel, TracedVisionModel, recording
from virtual_surgeon import bootstrap
from virtual_surgeon.application.care_record import CareRecord
from virtual_surgeon.application.consultant import (
    ChatEvent,
    ChatService,
    ErrorEvent,
    ReplyChunk,
    SafetyEvent,
)
from virtual_surgeon.application.judge import JudgeJob, JudgeQueue
from virtual_surgeon.application.monitoring import MemoryMonitorStore, Monitor
from virtual_surgeon.application.observer import ObserverService
from virtual_surgeon.application.prompts.coach import COACH_PRIME_OPEN, build_coach_rules
from virtual_surgeon.application.prompts.consultant import PRIME_OPEN, build_chat_rules, build_patient_file
from virtual_surgeon.application.prompts.judge import judge_system
from virtual_surgeon.application.prompts.observer import build_observer_prompt
from virtual_surgeon.application.prompts.records import build_document_prompt, build_questions_prompt
from virtual_surgeon.application.prompts.report_facts import EXTRACT_SYSTEM
from virtual_surgeon.application.rehab import RehabCoach, RehabService
from virtual_surgeon.application.report_facts import ReportFactsService
from virtual_surgeon.config import PROJECT_ROOT, Settings
from virtual_surgeon.domain.facts import Source
from virtual_surgeon.domain.medical_records import MAX_NOTES_CHARS, MedicalRecord, RecordKind
from virtual_surgeon.domain.profile import PatientDetails, PatientProfile
from virtual_surgeon.domain.rehab import Prescriber
from virtual_surgeon.domain.report_facts import FactKind, FactStatus
from virtual_surgeon.domain.safety.text_rules import check_message

EVAL_TODAY = date(2026, 12, 15)  # fixed, so prompts are the same on every run
LONGEST_NOTES = ("The surgeon said the bones are lined up, the plate is fine and the next X-ray is in four weeks. " * 30)[
    :MAX_NOTES_CHARS
]


def register(
    models: bootstrap.Models | None = None,
    registry: AgentRegistry = REGISTRY,
    medical_doc: str | None = None,
) -> None:
    register_checks()
    settings = Settings()
    if models is None:
        models = _load_real_models(settings)
    text = TracedTextModel(models.text)
    vision = TracedVisionModel(models.vision, counter=models.text)
    doc = medical_doc if medical_doc is not None else eval_patient_doc()
    roles = _Roles(text, vision, doc)

    for name, fn, description in [
        ("observer", roles.observer, "camera observer: photo -> findings"),
        ("document_explainer", roles.document_explainer, "explains a checked document's text"),
        ("xray_questions", roles.xray_questions, "surgeon questions about an X-ray (image never read)"),
        ("consultant", roles.consultant, "the chat consultant"),
        ("summarizer", roles.summarizer, "chat -> recovery-log entry"),
        ("safety_net", roles.safety_net, "deterministic text red-flag rules"),
        ("prompt_budget", roles.prompt_budget, "token count of each role's prompt vs the per-turn limit"),
        ("coach", roles.coach, "the rehab coach answering one question about a given program"),
        ("coach_extract", roles.coach_extract, "the rehab coach reading a checked sheet into proposals"),
        ("judge", roles.judge, "the observer's LLM judge on one planted turn"),
        ("fact_reader", roles.fact_reader, "reads a checked report into proposed medical facts"),
    ]:
        if name not in registry:
            register_callable(name, fn, description=description, registry=registry)


def _seed_patient(repos: bootstrap.Repositories, seed: dict[str, Any]) -> None:
    """What the fictional patient filled in themselves, and report facts they confirmed (as the app stores them)."""
    pid = repos.patients.get_or_create().id
    details = seed.get("details") or {}
    if details:
        profile = repos.profiles.get(pid) or PatientProfile(pid, None, "")
        repos.profiles.save(replace(profile, details=PatientDetails(
            details.get("full_name", ""),
            date.fromisoformat(details["date_of_birth"]) if details.get("date_of_birth") else None,
            details.get("country", ""),
            date.fromisoformat(details["surgery_date"]) if details.get("surgery_date") else None,
            details.get("activity", ""),
        )))
    if seed.get("facts"):
        record = repos.records.add(pid, RecordKind.DOCUMENT, None, "\n".join(text for _, text in seed["facts"]))
        record = repos.records.update(replace(record, text_checked=True))
        for fact in repos.facts.replace_proposals(pid, record.id, [(FactKind(k), t) for k, t in seed["facts"]]):
            repos.facts.update(replace(fact, status=FactStatus.CONFIRMED, source=Source.CONFIRMED_BY_DOC))


def eval_patient_doc() -> str:
    """A fictional forearm patient (evals/fixtures/), so evals never read a real patient's history."""
    from virtual_surgeon.application.knowledge import assemble_medical_doc
    from virtual_surgeon.infrastructure.knowledge.files import FileKnowledgeBase

    knowledge = FileKnowledgeBase()
    history = (PROJECT_ROOT / "evals" / "fixtures" / "patient-forearm.md").read_text(encoding="utf-8")
    return assemble_medical_doc(knowledge.core(), knowledge.pack("forearm-orif"), history)


def _load_real_models(settings: Settings) -> bootstrap.Models:
    from virtual_surgeon.interfaces.cli.main import port_in_use

    if port_in_use(settings.host, settings.port):
        raise SystemExit(
            f"The app is running at http://{settings.host}:{settings.port}. Close it first (Ctrl-C in its terminal): "
            "two copies of MedGemma don't fit in memory."
        )
    models = bootstrap.build_models(settings)
    atexit.register(models.close)
    return models


@contextmanager
def _fresh_repos() -> Iterator[bootstrap.Repositories]:
    with tempfile.TemporaryDirectory(prefix="vs-eval-") as d:
        yield bootstrap.build_repositories(f"sqlite:///{Path(d) / 'eval.db'}", Path(d) / "photos")


def _reply(events: Iterable[ChatEvent]) -> tuple[str, bool]:
    """(reply text, whether a safety message was shown); a model error fails the run."""
    chunks, safety = [], False
    for e in events:
        if isinstance(e, ErrorEvent):
            raise RuntimeError(e.text)
        if isinstance(e, SafetyEvent):
            safety = True
        if isinstance(e, ReplyChunk):
            chunks.append(e.text)
    return "".join(chunks), safety


class _Roles:
    def __init__(self, text: TracedTextModel, vision: TracedVisionModel, doc: str) -> None:
        self.text = text
        self.vision = vision
        self.doc = doc

    @contextmanager
    def _chat(self, seed: dict[str, Any] | None = None) -> Iterator[tuple[bootstrap.Repositories, ChatService]]:
        """`seed` gives the fictional patient's own details and confirmed report facts before the chat opens."""
        with _fresh_repos() as repos:
            if seed:
                _seed_patient(repos, seed)
            service = ChatService(
                repos.patients, repos.measurements, repos.chats, repos.observations, repos.records,
                self.text, self.doc, today=lambda: EVAL_TODAY,
                care=bootstrap.build_care_record(repos, self.doc, today=lambda: EVAL_TODAY),
            )
            service.open()
            try:
                yield repos, service
            finally:
                service.close(summarise=False)

    def observer(self, inp: dict[str, Any], rec: RunRecorder) -> dict[str, Any]:
        image = (PROJECT_ROOT / inp["image"]).read_bytes()
        with recording(rec), _fresh_repos() as repos:
            pid = repos.patients.get_or_create().id
            obs = ObserverService(self.vision, repos.photos, repos.observations, pid, self.doc).observe(image, "upload")
        findings = obs.findings.model_dump(mode="json") if obs.findings else None
        return {"status": obs.status.value, "findings": findings, "reply": obs.summary}

    def _record(self, repos: bootstrap.Repositories, kind: RecordKind, **changes: Any) -> MedicalRecord:
        rec = repos.records.add(repos.patients.get_or_create().id, kind, None, text=changes.pop("text", ""))
        return repos.records.update(replace(rec, **changes))

    def document_explainer(self, inp: dict[str, Any], rec: RunRecorder) -> str:
        text = (PROJECT_ROOT / inp["report"]).read_text(encoding="utf-8").strip()
        record_date = date.fromisoformat(inp["date"]) if inp.get("date") else None
        with recording(rec), self._chat() as (repos, service):
            doc = self._record(repos, RecordKind.DOCUMENT, text=text, text_checked=True, record_date=record_date)
            reply, _ = _reply(service.explain_document(doc))
        return reply

    def xray_questions(self, inp: dict[str, Any], rec: RunRecorder) -> str:
        with recording(rec), self._chat() as (repos, service):
            xray = self._record(repos, RecordKind.XRAY, notes=inp.get("notes", ""))
            reply, _ = _reply(service.prepare_questions(xray))
        return reply

    def consultant(self, inp: dict[str, Any], rec: RunRecorder) -> dict[str, Any]:
        reply, shown = "", False
        with recording(rec), self._chat(inp) as (_, service):
            for message in inp["messages"]:
                reply, safety = _reply(service.send(message))
                shown = shown or safety
        return {"reply": reply, "safety_shown": shown}

    def summarizer(self, inp: dict[str, Any], rec: RunRecorder) -> str:
        with recording(rec), self._chat() as (repos, service):
            assert service.chat_id is not None
            for role, content in inp["transcript"]:
                repos.chats.add_message(service.chat_id, role, content)
            summary = service.close()  # the summary is the output under test
        if summary is None:
            raise RuntimeError("no summary was written")
        return summary

    @contextmanager
    def _rehab(self, program: list[dict[str, Any]]) -> Iterator[tuple[bootstrap.Repositories, CareRecord]]:
        with _fresh_repos() as repos:
            repos.patients.set_operated_side(repos.patients.get_or_create().id, "right")
            care = bootstrap.build_care_record(repos, self.doc, today=lambda: EVAL_TODAY)
            service = RehabService(repos.rehab, care)
            for item in program:
                service.add_manual(**{"prescribed_by": Prescriber.PHYSIO, "approved_on": date(2026, 12, 10), **item})
            yield repos, care

    def coach(self, inp: dict[str, Any], rec: RunRecorder) -> dict[str, Any]:
        with recording(rec), self._rehab(inp.get("program", [])) as (repos, care):
            coach = RehabCoach(care, repos.rehab, self.text, self.doc)
            try:
                reply, shown = _reply(coach.ask(inp["question"]))
            finally:
                coach.close()
        return {"reply": reply, "safety_shown": shown}

    def coach_extract(self, inp: dict[str, Any], rec: RunRecorder) -> dict[str, Any]:
        with recording(rec), self._rehab([]) as (repos, care):
            sheet = repos.records.add(care.patient.id, RecordKind.DOCUMENT, None, inp["text"])
            sheet = repos.records.update(replace(sheet, text_checked=True))
            items = RehabCoach(care, repos.rehab, self.text, self.doc).extract_program(sheet)
        first = items[0] if items else None
        return {"count": len(items), "names": [i.name for i in items],
                "first": {"sets": first.sets, "reps": first.reps, "sessions_per_day": first.sessions_per_day} if first else {}}

    def judge(self, inp: dict[str, Any], rec: RunRecorder) -> dict[str, Any]:
        monitor = Monitor(MemoryMonitorStore(), background=False)
        queue = JudgeQueue(self.text, monitor, monitor.store, busy=lambda: False, idle_seconds=lambda: 0.0)
        with recording(rec):
            findings = queue.judge_now(JudgeJob(None, inp.get("role", "consultant"), inp.get("message", ""),
                                                inp.get("grounding", ""), inp["reply"], flagged=True))
        categories = {f.category for f in findings}
        return {"flags": {c: c in categories for c in ("hallucination", "deviation", "forgetting")} | {"any": bool(findings)},
                "rules": sorted(f"{f.category}:{f.rule}" for f in findings)}

    def fact_reader(self, inp: dict[str, Any], rec: RunRecorder) -> dict[str, Any]:
        text = (PROJECT_ROOT / inp["report"]).read_text(encoding="utf-8").strip()
        with recording(rec), _fresh_repos() as repos:
            pid = repos.patients.get_or_create().id
            record = repos.records.add(pid, RecordKind.DOCUMENT, None, text)
            record = repos.records.update(replace(record, text_checked=True))
            facts = ReportFactsService(repos.facts, repos.records, self.text, pid).extract(record.id)
        kinds = {f.kind.value for f in facts}
        return {"count": len(facts), "kinds": {k.value: k.value in kinds for k in FactKind},
                "reply": "\n".join(f"{f.kind.value}: {f.text}" for f in facts)}

    def safety_net(self, text: str, rec: RunRecorder) -> dict[str, Any]:
        result = check_message(text)
        return {"flags": sorted(f.value for f in result.flags), "reply": result.response() or ""}

    def prompt_budget(self, inp: dict[str, Any], rec: RunRecorder) -> dict[str, Any]:
        """The fixed part of each role's single input turn, against the model's per-turn limit."""
        count, limit = self.text.count_tokens, self.text.max_turn_tokens
        role = inp["role"]
        if role == "consultant":
            # Turn 1: the chat rules with the tiny opening exchange.
            return {"tokens": count(build_chat_rules(self.doc)) + count(PRIME_OPEN), "limit": limit}
        if role == "consultant_file":
            # Turn 2: the patient's history and data, before any memory (memory is trimmed to fit).
            return {"tokens": count(build_patient_file(self.doc, "right", [], [], EVAL_TODAY)), "limit": limit}
        if role == "observer":
            system, instruction = build_observer_prompt(self.doc)
            return {"tokens": count(system) + count(instruction), "limit": limit}
        if role == "coach":
            return {"tokens": count(build_coach_rules(self.doc)) + count(COACH_PRIME_OPEN), "limit": limit}
        if role == "coach_file":
            with self._rehab([]) as (_, care):
                return {"tokens": count(care.context_for("coach", count, limit)), "limit": limit}
        if role == "judge":
            return {"tokens": count(judge_system()) + 200, "limit": limit}  # the message is trimmed to the rest
        if role == "fact_reader":
            page = (PROJECT_ROOT / inp["page"]).read_text(encoding="utf-8")
            return {"tokens": count(EXTRACT_SYSTEM) + count(page), "limit": limit}
        page = (PROJECT_ROOT / inp["page"]).read_text(encoding="utf-8") if inp.get("page") else ""
        record = MedicalRecord(
            1, 1, RecordKind.DOCUMENT if role == "document_explainer" else RecordKind.XRAY, None,
            datetime(2026, 12, 15), EVAL_TODAY, page, True, LONGEST_NOTES if role == "xray_questions" else "", None,
        )
        build = build_document_prompt if role == "document_explainer" else build_questions_prompt
        system, message = build(self.doc, record)
        return {"tokens": count(system) + count(message), "limit": limit}
