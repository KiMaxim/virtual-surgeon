"""The consultant's instructions: the medical doc (chat sections) + chat rules + the patient's own data."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date

from virtual_surgeon.application.prompts import doc_sections
from virtual_surgeon.application.prompts.context import events_block
from virtual_surgeon.application.prompts.records import facts_block, records_block
from virtual_surgeon.domain.care import CareEvent
from virtual_surgeon.domain.medical_records import MedicalRecord
from virtual_surgeon.domain.observation import CANNOT_ASSESS, Observation
from virtual_surgeon.domain.profile import PatientDetails
from virtual_surgeon.domain.records import ChatSession, Measurement
from virtual_surgeon.domain.report_facts import ReportFact

SAFETY_NOTE_PREFIX = "[Safety net already shown to the patient:"

# Sections of the medical doc a text chat does not need. Dropping them keeps the chat prompt
# well under MedGemma's GPU limit for one input turn (see TextModel.max_turn_tokens).
_CHAT_EXCLUDED_HEADINGS = (
    "# Medical Context and Master Prompt",  # note to the developer about the document
    "## How to Use the Camera",  # camera-exam guidance (keeps "What Cannot Be Reliably Determined")
    "### Before Visual Inspection",
    "### What Can Be Assessed Visually",
    "### Standard Observation Viewpoints",
    # Measured 2026-12-14: with the next two the fixed instructions were 4,188 tokens, over the 4,100 budget.
    "### What Cannot Be Reliably Determined via Camera",  # reaches the chat with every photo note (CANNOT_ASSESS)
    "## Clinical Reasoning Style",  # the chat rules below set the answer format
    "### Condition camera views",  # condition pack: camera detail, as above
    "## History and Longitudinal Tracking",  # the app keeps the timeline itself
    "## Medical Documents and X-ray Images",  # used by the document explainer; record notes carry the gist
    "## Rehabilitation Exercises and Progress Tracking",  # for the planned rehab coach; keeps the chat prompt size
    "## Voice Mode and ElevenLabs",
    "# Part 3.",  # first-launch script; in a chat the model would repeat the intro
    "# Part 4.",  # post-camera response template
    "# Part 5.",  # unknowns list; Part 1 already marks each unknown
)

_CHAT_RULES = """\
# How this chat works

You are in a text chat with the patient described above. They describe pain and symptoms and share worries \
about the injury and their mental health.

- Plain, warm, short paragraphs (usually under 150 words); no tables or headings.
- Ask at most ONE question per reply (one question at a time), at the end.
- Do not call a symptom "common", "normal" or "expected"; say what it may mean, what a chat cannot tell, \
and what change would matter.
- For symptoms, briefly apply the protocols and clinical reasoning structure above.
- For feelings, acknowledge them first and follow "Emotional Wellbeing and Mental Health". If they mention low \
mood, anxiety or poor sleep, note that Lyrica (pregabalin) can affect mood and sleep and suggest telling the \
prescribing doctor promptly.
- Durations in the history were true only on the day they were said, and you must never work out dates \
yourself. If the patient data gives the day after surgery (computed by the app), use exactly that number; if it \
gives no surgery date, never say how long ago the surgery was, and ask for the date when it matters.
- Facts "From the patient's reports" were checked by the patient: use them to answer questions about their \
operation and say they come from the report. Whatever is not there is unknown: say so and suggest asking the surgeon.
- Say where a fact comes from when it matters (camera, earlier chat, medical document). Earlier-chat summaries \
were written by a model and may be wrong; if something seems off, ask.
- A message starting with "{prefix} ...]" means the app already showed a fixed urgent-care or crisis message: \
do not repeat it or give rehab advice; support them in getting help now.
- "[Live camera right now ...]" is the app's current, unsaved, approximate camera reading.
- "[Camera observation ...]" is a separate model's description of a photo the patient just took. It may be \
wrong. Explain it in plain words, say what change would matter, and ask one question. Never read X-rays.
"""


def chat_view_of_doc(medical_doc: str) -> str:
    return doc_sections.without(medical_doc, _CHAT_EXCLUDED_HEADINGS)


# The chat's context goes to the model in two turns, because one input turn is limited (TextModel.max_turn_tokens)
# while a conversation can hold much more: the rules with a tiny opening exchange, then the patient's file.
PRIME_OPEN = "[The app is opening a conversation. Reply with exactly one word: Ready]"
FILE_HEADER = (
    "[PATIENT FILE: background for this conversation, written by the app, not a message from the patient. "
    "Do not reply to it.]"
)
FILE_FOOTER = "[END OF PATIENT FILE. Reply with exactly one word: Ready]"
_PATIENT_PART = "# Part 1."


def build_chat_rules(medical_doc: str) -> str:
    """Turn 1 (system prompt): the medical rules the chat uses, and how this chat works."""
    _, rules = doc_sections.split_part(medical_doc, _PATIENT_PART)
    return f"{chat_view_of_doc(rules)}\n\n{_CHAT_RULES.format(prefix=SAFETY_NOTE_PREFIX)}"


def build_patient_file(
    medical_doc: str,
    operated_side: str | None,
    measurements: Sequence[Measurement],
    summaries: Sequence[ChatSession],
    today: date,
    earlier_in_chat: str | None = None,
    observations: Sequence[Observation] = (),
    records: Sequence[MedicalRecord] = (),
    events: Sequence[CareEvent] = (),
    *,
    details: PatientDetails | None = None,
    facts: Sequence[ReportFact] = (),
) -> str:
    """Turn 2: the patient's history, data and memory. `earlier_in_chat` summarises the start of a chat that grew
    too long for one model conversation. `facts` are report facts the patient confirmed."""
    history, _ = doc_sections.split_part(medical_doc, _PATIENT_PART)
    parts = [FILE_HEADER]
    if history:
        parts.append(chat_view_of_doc(history))
    parts.append(_patient_data(operated_side, measurements, summaries, today, details))
    if facts:
        parts.append(facts_block(facts))
    if events:
        parts.append(events_block(events))
    if observations:
        parts.append(
            "## Camera observations (source: cv_observed, from photos, described by a model, may be wrong)\n"
            + "\n".join(f"- {o.created_at:%Y-%m-%d %H:%M}: {o.summary}" for o in observations)
        )
    if records:
        parts.append(records_block(records))
    if earlier_in_chat:
        parts.append(
            "## Earlier in this conversation (source: patient_reported, summarised by a model)\n"
            "The start of this chat was summarised to make room. Continue from it naturally.\n"
            f"{earlier_in_chat}"
        )
    parts.append(FILE_FOOTER)
    return "\n\n".join(parts)


def build_system_prompt(
    medical_doc: str,
    operated_side: str | None,
    measurements: Sequence[Measurement],
    summaries: Sequence[ChatSession],
    today: date,
    earlier_in_chat: str | None = None,
    observations: Sequence[Observation] = (),
    records: Sequence[MedicalRecord] = (),
) -> str:
    """Everything the chat model is given (both turns), for reading and tests; ChatService sends it in two turns."""
    file_turn = build_patient_file(
        medical_doc, operated_side, measurements, summaries, today, earlier_in_chat, observations, records
    )
    return f"{build_chat_rules(medical_doc)}\n\n{file_turn}"


def _patient_data(
    operated_side: str | None,
    measurements: Sequence[Measurement],
    summaries: Sequence[ChatSession],
    today: date,
    details: PatientDetails | None = None,
) -> str:
    lines = ["# Patient data from this app", "", f"Today: {today.isoformat()}", f"Operated side: {operated_side or 'unknown'}", ""]
    if details is not None and not details.is_empty:
        lines += [*_about(details, today), ""]

    lines.append("## Elbow extension (source: cv_observed, laptop camera, approximate to a few degrees)")
    if measurements:
        lines.append("180 deg = fully straight. Lower deficit = better.")
        for m in measurements:
            lines.append(f"- {m.measured_at:%Y-%m-%d}: angle {m.angle_deg:.1f} deg, {m.deficit_deg:.1f} deg short of straight")
    else:
        lines.append("No elbow measurements saved yet.")
    lines.append("")

    lines.append("## Earlier conversations (source: patient_reported, summarised by a model)")
    if summaries:
        for s in summaries:
            lines.append(f"- {s.started_at:%Y-%m-%d}: {s.summary}")
    else:
        lines.append("This is the first conversation.")
    return "\n".join(lines)


def _about(d: PatientDetails, today: date) -> list[str]:
    """The patient's own details; the app does the date arithmetic (the model can't)."""
    lines = ["## About the patient (source: patient_reported, entered by the patient)"]
    if d.full_name:
        lines.append(f"- Name: {d.full_name}")
    age = d.age(today)
    if age is not None:
        lines.append(f"- Age: {age} (computed by the app)")
    if d.country:
        lines.append(f"- Country: {d.country}")
    days = d.days_since_surgery(today)
    if d.surgery_date is not None and days is not None:
        lines.append(f"- Surgery date: {d.surgery_date.isoformat()}; today is day {days} after surgery (computed by the app)")
    if d.activity:
        lines.append(f"- Main sport or activity: {d.activity}")
    return lines


def observation_note(observation: Observation) -> str:
    """What the consultant reads about a photo the patient just took."""
    return (
        f"[Camera observation {observation.created_at:%H:%M}, from a photo the patient just took, described by a "
        f"separate model that may be wrong: {observation.summary} Cannot be judged from a photo: "
        f"{', '.join(CANNOT_ASSESS)}.]"
    )
