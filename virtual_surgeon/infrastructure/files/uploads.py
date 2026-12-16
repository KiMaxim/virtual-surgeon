"""Uploaded files kept as they came (PDF, Word, photos...), on this Mac only, readable by the owner only.
Implements ports.UploadStore; the pages read from a file are medical records of their own.
"""

from __future__ import annotations

import hashlib
import mimetypes
import os
import uuid
from datetime import datetime
from pathlib import Path

from virtual_surgeon.domain.uploads import Upload, safe_file_name
from virtual_surgeon.infrastructure.persistence.database import Database
from virtual_surgeon.infrastructure.persistence.orm import UploadRow


class FilesystemUploadStore:
    def __init__(self, db: Database, root: Path) -> None:
        self._sessions = db.sessions
        self._root = root

    def save(self, patient_id: int, data: bytes, file_name: str, mime: str, pages: int) -> Upload:
        upload_id = uuid.uuid4().hex
        uploaded_at = datetime.now()
        name = safe_file_name(file_name)
        ext = (Path(name).suffix or mimetypes.guess_extension(mime) or ".bin").lower()[:10]
        relpath = f"{uploaded_at:%Y/%m}/{upload_id}{ext}"
        path = self._root / relpath
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        row = UploadRow(id=upload_id, patient_id=patient_id, file_name=name, mime=mime[:100], relpath=relpath,
                        sha256=hashlib.sha256(data).hexdigest(), uploaded_at=uploaded_at, pages=pages)
        with self._sessions.begin() as s:
            s.add(row)
        return Upload(upload_id, patient_id, name, row.mime, uploaded_at, pages)

    def get(self, upload_id: str) -> Upload | None:
        with self._sessions() as s:
            row = s.get(UploadRow, upload_id)
            return None if row is None else Upload(row.id, row.patient_id, row.file_name, row.mime, row.uploaded_at, row.pages)

    def load(self, upload_id: str) -> bytes:
        with self._sessions() as s:
            row = s.get(UploadRow, upload_id)
            if row is None:
                raise LookupError(f"no upload with id {upload_id}")
            return (self._root / row.relpath).read_bytes()
