"""The medical doc a patient's model roles read: their history + the core rules + their condition pack.

The result keeps the original document's headings ("# Part 1.", "## Role", "# Part 5." ...) because every
prompt builder cuts it by heading (`prompts/doc_sections`).
"""

from __future__ import annotations

from virtual_surgeon.application.prompts import doc_sections
from virtual_surgeon.domain.knowledge import ConditionPack

CONDITION_MARKER = "<!-- condition pack -->"
NO_PACK_NOTICE = (
    "No guidance specific to this patient's type of surgery is loaded. Use the general rules, say that "
    "guidance for their surgery isn't available here, and follow their surgeon's instructions."
)
EMPTY_HISTORY = (
    "# Part 1. Patient History and Current Situation\n\n"
    "No history recorded yet. Every fact about this patient is unknown until they tell you or a checked "
    "document confirms it.\n"
)
_PART_5 = "# Part 5."


def assemble_medical_doc(core: str, pack: ConditionPack | None, history: str) -> str:
    part1, part5 = _split_history(history)
    condition = pack.body if pack else f"## Condition\n\n{NO_PACK_NOTICE}"
    body = core.replace(CONDITION_MARKER, condition.strip() + "\n")
    if part5:
        body = "".join(part5 + "\n\n" if sec.startswith(_PART_5) else sec for sec in doc_sections.sections(body))
    return f"{(part1 or EMPTY_HISTORY).strip()}\n\n---\n\n{body.strip()}\n"


def _split_history(history: str) -> tuple[str, str]:
    """(Part 1 and anything before Part 5, Part 5) of a patient's history."""
    i = history.find(_PART_5)
    if i < 0:
        return history.strip(), ""
    return history[:i].strip(), history[i:].strip()


def history_from_legacy_doc(doc: str) -> str:
    """The patient's own parts (Part 1 and Part 5) of a single-patient medical doc, verbatim."""
    kept: list[str] = []
    part = ""
    for sec in doc_sections.sections(doc):
        if sec.startswith("# "):
            part = sec.split("\n", 1)[0]
        if part.startswith(("# Part 1.", _PART_5)):
            kept.append(sec)
    if not kept:
        raise ValueError("the legacy document has no '# Part 1.' or '# Part 5.' section")
    return "".join(kept).replace("\n---\n", "\n").strip() + "\n"
