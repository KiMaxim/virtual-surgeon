"""Photos on this Mac only: re-encoded JPEG (drops EXIF metadata such as location), files readable by
the owner only, one row per photo in the database. Implements ports.PhotoStore.
"""

from __future__ import annotations

import hashlib
import os
import uuid
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np

from virtual_surgeon.domain.records import StoredPhoto
from virtual_surgeon.infrastructure.persistence.database import Database
from virtual_surgeon.infrastructure.persistence.orm import PhotoRow

MAX_SIDE_PX = 2048
JPEG_QUALITY = 92
SOURCES = ("camera", "upload")


class FilesystemPhotoStore:
    def __init__(self, db: Database, root: Path) -> None:
        self._sessions = db.sessions
        self._root = root

    def save(self, patient_id: int, image: bytes, source: str) -> StoredPhoto:
        if source not in SOURCES:
            raise ValueError(f"source must be one of {SOURCES}, got {source!r}")
        jpeg = _normalized_jpeg(image)
        photo_id = uuid.uuid4().hex
        taken_at = datetime.now()
        relpath = f"{taken_at:%Y/%m}/{photo_id}.jpg"
        path = self._root / relpath
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(jpeg)
        row = PhotoRow(
            id=photo_id,
            patient_id=patient_id,
            taken_at=taken_at,
            source=source,
            relpath=relpath,
            sha256=hashlib.sha256(jpeg).hexdigest(),
        )
        with self._sessions.begin() as s:
            s.add(row)
        return StoredPhoto(id=photo_id, patient_id=patient_id, taken_at=taken_at, source=source)

    def load(self, photo_id: str) -> bytes:
        return self._path(photo_id).read_bytes()

    def delete(self, photo_id: str) -> None:
        with self._sessions.begin() as s:
            row = s.get(PhotoRow, photo_id)
            if row is None:
                return
            (self._root / row.relpath).unlink(missing_ok=True)
            s.delete(row)

    def _path(self, photo_id: str) -> Path:
        with self._sessions() as s:
            row = s.get(PhotoRow, photo_id)
            if row is None:
                raise LookupError(f"no photo with id {photo_id}")
            return self._root / row.relpath


def _normalized_jpeg(image: bytes) -> bytes:
    img = cv2.imdecode(np.frombuffer(image, dtype=np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        raise ValueError("That file isn't an image I can read (use a JPEG, PNG or WebP photo).")
    h, w = img.shape[:2]
    scale = min(1.0, MAX_SIDE_PX / max(h, w))
    if scale < 1.0:
        img = cv2.resize(img, (round(w * scale), round(h * scale)), interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, JPEG_QUALITY])
    if not ok:
        raise ValueError("Could not save that image.")
    return buf.tobytes()
