"""Medical facts read from a checked report by MedGemma, which the patient confirms, fixes or removes one by one.

Only confirmed (or patient-fixed) facts reach the agents. The model's reading is a proposal, never a fact.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import replace
from datetime import datetime
from typing import TYPE_CHECKING, Any

from virtual_surgeon.application.monitoring import Monitor, NullMonitor
from virtual_surgeon.application.ports import MedicalRecordRepository, ReportFactRepository, TextModel
from virtual_surgeon.application.prompts.report_facts import EXTRACT_RETRY, EXTRACT_SYSTEM
from virtual_surgeon.domain.care import Agent, CareKind
from virtual_surgeon.domain.facts import Source
from virtual_surgeon.domain.medical_records import RecordKind
from virtual_surgeon.domain.report_facts import (
    MAX_FACT_CHARS,
    MAX_FACTS_PER_REPORT,
    FactKind,
    FactStatus,
    ReportFact,
    clean_text,
    decided_source,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from virtual_surgeon.application.care_record import CareRecord

log = logging.getLogger(__name__)

NOT_CHECKED = "Check the document's text against the paper first, then I can read the medical facts from it."
TOO_LONG = "This document is too long for me to read in one go. Split it into pages and add them one by one."
NOT_READ = "I couldn't read the facts from this document. Please try again."


class ReportFactsService:
    def __init__(
        self,
        facts: ReportFactRepository,
        records: MedicalRecordRepository,
        model: TextModel,
        patient_id: int,
        care: CareRecord | None = None,
        monitor: Monitor | None = None,
        now: Callable[[], datetime] = datetime.now,
    ) -> None:
        self._facts = facts
        self._records = records
        self._model = model
        self._patient_id = patient_id
        self._care = care
        self._monitor = monitor or NullMonitor()
        self._now = now

    def extract(self, record_id: int) -> list[ReportFact]:
        """Reads the record's checked text into proposals, replacing its earlier undecided ones.

        Raises ValueError with a message for the patient when the record can't be read.
        """
        record = self._records.get(record_id)
        if record is None or record.patient_id != self._patient_id:
            raise LookupError(f"no medical record with id {record_id}")
        if record.kind is not RecordKind.DOCUMENT or not record.text_checked or not record.text.strip():
            raise ValueError(NOT_CHECKED)
        tokens = self._model.count_tokens(EXTRACT_SYSTEM) + self._model.count_tokens(record.text)
        if tokens > self._model.max_turn_tokens:
            log.warning("report facts: text too long (%d tokens, limit %d)", tokens, self._model.max_turn_tokens)
            raise ValueError(TOO_LONG)
        conversation = self._model.start(EXTRACT_SYSTEM)
        try:
            with self._monitor.turn("fact_reader", ("medical_records", record.id), grounding=record.text):
                try:
                    rows = parse_facts("".join(conversation.stream(record.text)))
                except ValueError:
                    rows = parse_facts("".join(conversation.stream(EXTRACT_RETRY)))
        except ValueError as exc:
            log.warning("report facts: record %d not read (%s)", record.id, exc)
            raise ValueError(NOT_READ) from exc
        finally:
            conversation.close()
        proposals = self._facts.replace_proposals(self._patient_id, record.id, rows)
        log.info("report facts: record %d, %d proposed", record.id, len(proposals))
        return proposals

    def decide(self, fact_id: int, status: FactStatus, text: str | None = None) -> ReportFact:
        """Confirm (optionally with the patient's own wording) or reject a fact. A decided fact can be changed again."""
        fact = self._facts.get(fact_id)
        if fact is None or fact.patient_id != self._patient_id:
            raise LookupError(f"no report fact with id {fact_id}")
        if status is FactStatus.PROPOSED:
            raise ValueError("A fact can only be confirmed or removed.")
        new_text = None if text is None else clean_text(text)
        if status is FactStatus.CONFIRMED:
            reworded = decided_source(fact.text, new_text) is Source.PATIENT_REPORTED
            # Unchanged wording keeps what it was: a fresh proposal becomes confirmed_by_doc, an earlier fix stays
            # patient_reported. New wording is always the patient's own.
            if reworded:
                source = Source.PATIENT_REPORTED
            elif fact.status is FactStatus.PROPOSED or fact.source is Source.MODEL_WRITTEN:
                source = Source.CONFIRMED_BY_DOC
            else:
                source = fact.source
            fact = replace(fact, text=new_text or fact.text, status=status, source=source, decided_at=self._now())
        else:
            fact = replace(fact, status=status, decided_at=self._now())
        saved = self._facts.update(fact)
        if self._care is not None and saved.status is FactStatus.CONFIRMED:
            self._care.record(
                CareKind.REPORT_FACT, Agent.SYSTEM, saved.source, f"From a report ({saved.kind.value}): {saved.text}",
                ref=("report_facts", saved.id),
            )
        return saved

    def all(self) -> list[ReportFact]:
        return self._facts.all(self._patient_id)

    def confirmed(self) -> list[ReportFact]:
        return self._facts.all(self._patient_id, [FactStatus.CONFIRMED])


def parse_facts(answer: str) -> list[tuple[FactKind, str]]:
    """The model's JSON array → (kind, text) pairs. Unknown kinds become `other`; empty or overlong items are cut."""
    match = re.search(r"\[.*\]", answer, re.S)
    if not match:
        raise ValueError("no JSON array in the answer")
    try:
        data: Any = json.loads(match.group(0))
    except json.JSONDecodeError as exc:
        raise ValueError(f"the answer is not JSON: {exc.msg}") from exc
    if not isinstance(data, list):
        raise ValueError("the answer is not a list")
    facts: list[tuple[FactKind, str]] = []
    seen: set[str] = set()
    for item in data:
        if not isinstance(item, dict):
            continue
        text = " ".join(str(item.get("text") or "").split())[:MAX_FACT_CHARS]
        if not text or text.lower() in seen:
            continue
        seen.add(text.lower())
        kind = str(item.get("kind") or "").lower()
        facts.append((FactKind(kind) if kind in FactKind._value2member_map_ else FactKind.OTHER, text))
    return facts[:MAX_FACTS_PER_REPORT]
