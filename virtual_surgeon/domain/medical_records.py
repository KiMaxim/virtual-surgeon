"""Medical records the patient adds by photo: X-rays (kept, never read by a model) and documents
(radiology reports, discharge letters, surgeon's instructions: their text is read and explained).

See the medical doc, "Medical Documents and X-ray Images".
"""

from __future__ import annotations

import enum
from dataclasses import dataclass
from datetime import date, datetime

from virtual_surgeon.domain.facts import Source

MAX_TEXT_CHARS = 12_000  # one photographed page is far below this
MAX_NOTES_CHARS = 2_000


class RecordKind(enum.StrEnum):
    XRAY = "xray"
    DOCUMENT = "document"


@dataclass(frozen=True)
class MedicalRecord:
    id: int
    patient_id: int
    kind: RecordKind
    photo_id: str | None  # None after the patient deleted the photo
    added_at: datetime
    record_date: date | None  # the date on the X-ray or document, as the patient entered it; None = unknown
    text: str  # documents: text read from the photo, as corrected by the patient; X-rays: ""
    text_checked: bool  # the patient compared the text with the paper
    notes: str  # the patient's own words: what the surgeon or the report said
    explanation: str | None  # the model's plain-language explanation of a document; None = not explained yet
    upload_id: str | None = None  # the uploaded file this page came from (PDF, Word, photo...); None = older records
    page_no: int | None = None  # 1-based page within that file

    @property
    def source(self) -> Source:
        """A document's text counts as confirmed only once the patient has checked it against the paper."""
        if self.kind is RecordKind.DOCUMENT and self.text_checked:
            return Source.CONFIRMED_BY_DOC
        return Source.PATIENT_REPORTED


XRAY_SAVED = (
    "This looks like an X-ray, so I saved it to your records. I don't read X-ray images: a small model can't judge "
    "bone healing or the plate and screws, and it may invent things. The radiologist's report and your surgeon say "
    "what it shows. Add the date and what they said, or photograph the report."
)
DOCUMENT_SAVED = (
    "This looks like a document. Here is the text I read from it. Please check it against the paper, "
    "especially dates, numbers and sides (left or right), then ask me to explain it."
)


def chat_summary(record: MedicalRecord) -> str:
    """The fixed text stored in the chat for a record (the card shows the details)."""
    return XRAY_SAVED if record.kind is RecordKind.XRAY else DOCUMENT_SAVED


def validate_edit(text: str, notes: str) -> None:
    if len(text) > MAX_TEXT_CHARS:
        raise ValueError(f"The text is too long ({len(text)} characters, {MAX_TEXT_CHARS} at most).")
    if len(notes) > MAX_NOTES_CHARS:
        raise ValueError(f"The notes are too long ({len(notes)} characters, {MAX_NOTES_CHARS} at most).")
