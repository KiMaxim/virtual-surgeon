"""The rehab coach's instructions and its view of the shared record.

Like the consultant, the coach reads its context in two turns: its rules (with a tiny opening exchange),
then the patient's rehab file. Its rules are the medical knowledge's rehabilitation and treatment
sections, which the chat leaves out to stay inside the GPU's per-turn limit.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date

from virtual_surgeon.application.prompts import doc_sections
from virtual_surgeon.application.prompts.context import events_block
from virtual_surgeon.application.prompts.records import facts_block, records_block
from virtual_surgeon.domain.care import CareEvent
from virtual_surgeon.domain.medical_records import MedicalRecord
from virtual_surgeon.domain.records import Measurement
from virtual_surgeon.domain.rehab import ProgramItem, RehabSession
from virtual_surgeon.domain.report_facts import ReportFact

COACH_SECTIONS = ("## Rehabilitation Exercises and Progress Tracking", "## Treatment and Recommendation Rules")
_PATIENT_PART = "# Part 1."

COACH_PRIME_OPEN = "[The app is opening a coaching session. Reply with exactly one word: Ready]"
COACH_FILE_HEADER = (
    "[PATIENT FILE: background for this coaching session, written by the app, not a message from the patient. "
    "Do not reply to it.]"
)
COACH_FILE_FOOTER = "[END OF PATIENT FILE. Reply with exactly one word: Ready]"

_COACH_RULES = """\
# How rehab coaching works

You are virtual-surgeon's rehab coach, an AI assistant. You are not the patient's surgeon or physiotherapist. \
The patient file lists the program their surgeon or physiotherapist prescribed.

- Coach only the exercises in the program. Explain them from their written instructions and general safe form: \
slow, controlled, within comfort, never forcing.
- Never add an exercise. Never change sets, repetitions, hold time, range, frequency or load. If asked, say only \
their surgeon or physiotherapist can change it, and offer one question to ask them.
- Exercises listed as proposed are not confirmed yet: do not coach them.
- If there is no program, help them get a written one, and support only what the surgeon already said, with no numbers.
- Never give timelines or promise results. Describe progress neutrally; camera readings are approximate.
- Plain, warm, short sentences. At most one question per reply, at the end. No headings, tables or lists of more \
than three items.
- "[Explain exercise ...]" asks you to explain one program exercise step by step in under 120 words.
"""

EXTRACT_SYSTEM = """\
You read a physiotherapy sheet or a surgeon's written instructions and list the exercises written in it.
List ONLY exercises the text names. Never add, guess or improve anything.
The text may be a table read from a PDF: each numbered row is one exercise and is its own item; a name or a dose \
may continue on the next lines. Never list the whole programme as one exercise.
Step 1. The first message is the text. Answer with a JSON array of the exercise names only, in the order written, \
for example ["Finger tendon glides", "Thumb opposition"]. If the text names no exercises, answer [].
Step 2. Each later message "[Exercise N: name]" asks about that one exercise. Answer with one JSON object only:
{"name": str, "body_part": "fingers|hand|wrist|forearm|elbow|shoulder|other",
 "instructions": str, "sets": int|null, "reps": int|null, "hold_seconds": int|null,
 "sessions_per_day": int|null, "pain_limit": int|null, "limits": str}
instructions: at most 25 words, from the text. Copy numbers exactly as written ("3 sets of 10, hold 5 s" = sets 3, \
reps 10, hold_seconds 5); null when the text gives none. body_part is the part that moves (elbow bending = elbow; \
turning the palm = forearm).
"""
# MedGemma stops every answer at 600 output tokens (infrastructure/llm/medgemma.py): six exercises as one JSON array
# did not fit (measured 2026-12-16). Names first, then one small object per exercise, whatever the sheet's length.
EXTRACT_RETRY = "Answer again with the JSON array of names only."
EXTRACT_SPLIT = ("You listed the whole programme as one exercise. List each numbered exercise's name as its own item. "
                 "Answer with the JSON array of names only.")
EXTRACT_ONE = "[Exercise {n}: {name}] Answer with one JSON object for this exercise only."
EXTRACT_RETRY_ONE = "Answer again with one JSON object only."


def build_coach_rules(medical_doc: str) -> str:
    """Turn 1 (system prompt): the rehab and treatment rules from the medical knowledge, and how coaching works."""
    _, rules = doc_sections.split_part(medical_doc, _PATIENT_PART)
    return f"{doc_sections.only(rules, COACH_SECTIONS)}\n\n{_COACH_RULES}"


def numbers(item: ProgramItem) -> str:
    parts = []
    if item.sets and item.reps:
        parts.append(f"{item.sets} sets × {item.reps} reps")
    elif item.reps:
        parts.append(f"{item.reps} reps")
    elif item.sets:
        parts.append(f"{item.sets} sets")
    if item.hold_seconds:
        parts.append(f"hold {item.hold_seconds} s")
    if item.sessions_per_day:
        parts.append(f"{item.sessions_per_day} times a day")
    return ", ".join(parts) or "no numbers given"


def _item_line(item: ProgramItem) -> str:
    who = f"prescribed by the {item.approved_by.value} on {item.approved_on:%Y-%m-%d}" if item.approved_by and item.approved_on else "not confirmed"
    limits = f"; limits: {item.limits}" if item.limits else ""
    return (f"- #{item.id} {item.name} ({item.body_part}): {numbers(item)}{limits}; {who} "
            f"(source: {item.source.value}). Instructions: {item.instructions or 'none written'}")


def _session_line(s: RehabSession) -> str:
    outcome = "completed" if s.completed else f"stopped ({s.stop_reason.value})" if s.stop_reason else "not finished"
    after = f" → {s.pain_after}" if s.pain_after is not None else ""
    return f"- {s.started_at:%Y-%m-%d %H:%M}: {outcome}; pain {s.pain_before}{after}"


def build_coach_file(
    medical_doc: str,
    operated_side: str | None,
    program: Sequence[ProgramItem],
    proposed: Sequence[ProgramItem],
    sessions: Sequence[RehabSession],
    measurements: Sequence[Measurement],
    events: Sequence[CareEvent],
    today: date,
    *,
    records: Sequence[MedicalRecord] = (),
    facts: Sequence[ReportFact] = (),
) -> str:
    """Turn 2: what the coach knows about this patient's rehab, what the consultant learned, and the patient's
    papers (records and confirmed report facts: restrictions matter for every exercise)."""
    history, _ = doc_sections.split_part(medical_doc, _PATIENT_PART)
    parts = [COACH_FILE_HEADER]
    if history:
        parts.append(history)
    lines = ["# Rehab data from this app", "", f"Today: {today.isoformat()}", f"Operated side: {operated_side or 'unknown'}", ""]
    lines.append("## Program (prescribed by the surgeon or physiotherapist; these are the only exercises)")
    lines.extend(map(_item_line, program) if program else [
        "No program yet: no exercise has been confirmed by the surgeon or physiotherapist."])
    if proposed:
        lines += ["", "## Proposed from a document, NOT confirmed yet (do not coach these)", *map(_item_line, proposed)]
    lines += ["", "## Recent sessions (source: patient_reported)"]
    lines.extend(map(_session_line, sessions) if sessions else ["No sessions yet."])
    if measurements:
        lines += ["", "## Elbow extension (source: cv_observed, approximate; lower deficit = better)",
                  *(f"- {m.measured_at:%Y-%m-%d}: {m.deficit_deg:.0f} deg short of straight" for m in measurements)]
    parts.append("\n".join(lines))
    if facts:
        parts.append(facts_block(facts))
    if records:
        parts.append(records_block(records))
    if events:
        parts.append(events_block(events))
    parts.append(COACH_FILE_FOOTER)
    return "\n\n".join(parts)


def explain_request(item: ProgramItem) -> str:
    return f"[Explain exercise #{item.id}: {item.name}. Program numbers: {numbers(item)}.]"
