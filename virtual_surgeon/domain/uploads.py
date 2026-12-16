"""Files the patient uploads (any document or image format), and the pages read from them.

One file is one `Upload` (the original is kept on this Mac). Each page becomes a record of its own, so every page
fits one model turn. Reading the formats is the job of an infrastructure converter (application/ports.py).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

MAX_PAGES = 30
READABLE_FORMATS = (
    "PDF, photos and scans (JPEG, PNG, HEIC, WebP, TIFF, GIF, BMP), Word (.doc, .docx), RTF, OpenDocument text, "
    "HTML and plain text"
)


class UnsupportedFile(ValueError):
    """A file the app can't read; the message is for the patient."""


@dataclass(frozen=True)
class PageContent:
    image_jpeg: bytes | None  # the page as a picture (photos, PDF pages); None for text-only formats
    text: str | None  # text taken from the file itself; None = read it from the picture (text recognition)


@dataclass(frozen=True)
class Upload:
    id: str
    patient_id: int
    file_name: str
    mime: str
    uploaded_at: datetime
    pages: int


def safe_file_name(name: str) -> str:
    """The name to show and store: no folders, no control characters, at most 200 characters."""
    base = name.replace("\\", "/").rsplit("/", 1)[-1]
    base = "".join(ch for ch in base if ch.isprintable()).strip()
    return (base or "file")[:200]
