"""Instructions for explaining a document and preparing surgeon questions about an X-ray, plus what the
consultant reads about records. The rules come from the medical doc, "Medical Documents and X-ray Images".

Both tasks run in their own short conversation: a report page (500-2,000 tokens) can't share one input
turn with the consultant's ~4k-token instructions (see TextModel.max_turn_tokens).
"""

from __future__ import annotations

from collections.abc import Sequence

from virtual_surgeon.application.prompts import doc_sections
from virtual_surgeon.domain.medical_records import MedicalRecord, RecordKind
from virtual_surgeon.domain.report_facts import ReportFact

_SECTIONS = (
    "## 1. Primary Injury and Surgery",
    "## Medical Documents and X-ray Images",
    "## Treatment and Recommendation Rules",
)
_QUESTION_SECTIONS = (*_SECTIONS, "# Part 5.")

_DOCUMENT_ROLE = """\
You help a patient understand one of their medical documents. They had plate fixation of both forearm \
bones (radius and ulna). You explain what the document says; you never diagnose. Follow the rules below exactly.

Write plain text for the patient, no tables and no # headings, under 300 words:
1. What this document is, in one sentence (its type, and its date if one is written on it).
2. What it says, point by point, in plain words, with key original terms in brackets.
3. Anything the rules say to discuss with the surgeon soon.
4. The line "Questions for your surgeon:" followed by 3-5 short questions, one per line, each starting with "- ".
If part of the text is garbled or cut off, say so instead of guessing.
"""

_QUESTIONS_ROLE = """\
You help a patient prepare for their next visit to the surgeon. They had plate fixation of both forearm bones \
(radius and ulna) and added an X-ray to their records. Never interpret X-ray images and never guess what an \
X-ray shows. Follow the rules below exactly.

Write plain text, under 150 words: one short sentence, then the line "Questions for your surgeon:" followed by \
3-5 short questions, one per line, each starting with "- ". Base them on what the patient wrote and on the open \
points in their history (for example whether the bone is joining, which movements and how much loading are \
allowed, when the next X-ray is).
"""


def _dated(record: MedicalRecord) -> str:
    return f"dated {record.record_date.isoformat()}" if record.record_date else "date not given"


def build_document_prompt(medical_doc: str, record: MedicalRecord) -> tuple[str, str]:
    """(system prompt, message) for explaining one checked document."""
    message = (
        f"Document photographed by the patient ({_dated(record)}); the patient checked this text against the paper:\n"
        f'"""\n{record.text}\n"""'
    )
    if record.notes:
        message += f"\nThe patient's own note: {record.notes}"
    return _DOCUMENT_ROLE + "\n" + doc_sections.only(medical_doc, _SECTIONS), message


def build_questions_prompt(medical_doc: str, record: MedicalRecord) -> tuple[str, str]:
    """(system prompt, message) for surgeon questions about an X-ray the model never sees."""
    notes = record.notes or "none yet"
    message = f"The patient added an X-ray ({_dated(record)}). What they wrote the surgeon or the report said: {notes}"
    return _QUESTIONS_ROLE + "\n" + doc_sections.only(medical_doc, _QUESTION_SECTIONS), message


def _trim(text: str, chars: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= chars else text[: chars - 1].rstrip() + "…"


def record_note(record: MedicalRecord, with_text: bool) -> str:
    """What the consultant reads about a record added since its last reply. Self-explaining, so the
    consultant's fixed instructions don't grow (they sit close to the per-turn limit)."""
    when = record.record_date.isoformat() if record.record_date else "undated"
    parts = []
    if record.kind is RecordKind.XRAY:
        parts.append(
            f"[Added since your last reply, outside this conversation: an X-ray ({when}) is now in the patient's "
            "records. No model reads X-ray images: never say what it shows."
        )
        if record.notes and with_text:
            parts.append(f"The patient's notes on what the surgeon or report said: {_trim(record.notes, 300)}")
    else:
        checked = "checked by the patient against the paper" if record.text_checked else "not yet checked by the patient"
        parts.append(
            f"[Added since your last reply, outside this conversation: a medical document ({when}) photographed by "
            f"the patient, text {checked}."
        )
        if record.explanation:
            parts.append("A separate assistant has explained it to them.")
        if with_text:
            parts.append(f"Its text: {_trim(record.text, 600)}")
    return " ".join(parts) + "]"


def records_block(records: Sequence[MedicalRecord]) -> str:
    """The consultant's long-term memory of records, one line each."""
    lines = ["## Medical records the patient added (X-ray images are never read by a model)"]
    for r in records:
        when = r.record_date.isoformat() if r.record_date else f"added {r.added_at:%Y-%m-%d}"
        page = f", page {r.page_no}" if r.page_no else ""
        if r.kind is RecordKind.XRAY:
            notes = f" The patient's notes: {_trim(r.notes, 150)}" if r.notes else ""
            lines.append(f"- {when} X-ray (source: patient_reported).{notes}")
        elif r.text_checked:
            lines.append(f"- {when} document{page} (source: {r.source.value}): {_trim(r.text, 600)}")
        else:
            lines.append(f"- {when} document{page}, text NOT checked by the patient yet (may be misread): {_trim(r.text, 200)}")
    return "\n".join(lines)


def facts_block(facts: Sequence[ReportFact]) -> str:
    lines = ["## From the patient's reports (checked by the patient against the paper)"]
    for f in facts:
        lines.append(f"- {f.kind.value}: {f.text} (source: {f.source.value})")
    return "\n".join(lines)
