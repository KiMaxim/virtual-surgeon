"""Files and photos the patient adds, sorted page by page by what they show: a document (its text is read), an
X-ray (kept in the records, never interpreted), or a wound/hand photo (the camera observer describes it).

Any format comes in (PDF, Word, HEIC...; ports.DocumentConverter); the original file is kept and each page becomes
a record of its own. Sorting by text first is cheap (under a second) and spares the ~20 s vision call for documents.
A new record or photo is written to the shared journal, so every agent hears about it.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, replace
from datetime import date
from typing import TYPE_CHECKING

from virtual_surgeon.application.observer import ObserverService
from virtual_surgeon.application.ports import (
    DocumentConverter,
    MedicalRecordRepository,
    PhotoStore,
    TextReader,
    UploadStore,
)
from virtual_surgeon.domain.care import Agent, CareKind
from virtual_surgeon.domain.facts import Source
from virtual_surgeon.domain.medical_records import MedicalRecord, RecordKind, validate_edit
from virtual_surgeon.domain.observation import ImageType, Observation, ObservationStatus
from virtual_surgeon.domain.uploads import PageContent, UnsupportedFile, Upload

if TYPE_CHECKING:
    from virtual_surgeon.application.care_record import CareRecord

# The eval X-rays and skin photos had no readable words; a photographed report page has hundreds.
DOCUMENT_MIN_WORDS = 20
log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Intake:
    observation: Observation | None  # wound/hand photos; also X-rays (only to record that it was one)
    record: MedicalRecord | None  # documents and X-rays


class RecordsService:
    def __init__(
        self,
        photos: PhotoStore,
        reader: TextReader,
        observer: ObserverService,
        records: MedicalRecordRepository,
        patient_id: int,
        converter: DocumentConverter | None = None,
        uploads: UploadStore | None = None,
        care: CareRecord | None = None,
    ) -> None:
        self._photos = photos
        self._reader = reader
        self._observer = observer
        self._records = records
        self._patient_id = patient_id
        self._converter = converter
        self._uploads = uploads
        self._care = care

    def take_in(self, image: bytes, source: str) -> Intake:
        """One photo (camera or an image upload). Raises ValueError if `image` isn't a readable image."""
        return self._take_in_page(PageContent(image, None), source, None, None)

    def take_in_file(self, data: bytes, file_name: str, source: str = "upload") -> tuple[Upload, list[Intake]]:
        """Any document or image file: the original is kept, every page sorted. Raises UnsupportedFile (a ValueError)
        with a message for the patient when the file can't be read; nothing is stored then."""
        if self._converter is None or self._uploads is None:
            raise UnsupportedFile("Adding files isn't available right now.")
        start = time.monotonic()
        mime, pages = self._converter.convert(data, file_name)
        if all(p.image_jpeg is None and not (p.text or "").strip() for p in pages):
            raise UnsupportedFile("I found no text in this document. If it is a scan, add it as a PDF or a photo.")
        upload = self._uploads.save(self._patient_id, data, file_name, mime, len(pages))
        intakes = [self._take_in_page(page, source, upload.id, no) for no, page in enumerate(pages, 1)]
        log.info("upload %s (%s, %d pages): %d records, %d photos, %.1f s", upload.id, mime, len(pages),
                 sum(i.record is not None for i in intakes), sum(i.record is None for i in intakes), time.monotonic() - start)
        return upload, intakes

    def _take_in_page(self, page: PageContent, source: str, upload_id: str | None, page_no: int | None) -> Intake:
        start = time.monotonic()
        photo = self._photos.save(self._patient_id, page.image_jpeg, source) if page.image_jpeg is not None else None
        text = (page.text or "").strip() if page.text is not None else (
            self._read_text(self._photos.load(photo.id)) if photo is not None else "")
        words = len(text.split())
        if photo is None or words >= DOCUMENT_MIN_WORDS:
            record = self._records.add(self._patient_id, RecordKind.DOCUMENT, photo.id if photo else None, text=text,
                                       upload_id=upload_id, page_no=page_no)
            log.info("page %s/%s (%s): document, %d words read, record %d, %.1f s", upload_id, page_no, source, words,
                     record.id, time.monotonic() - start)
            self._noted(record)
            return Intake(None, record)

        observation = self._observer.observe_photo(photo.id)
        if observation.findings is not None and observation.findings.image_type is ImageType.XRAY:
            record = self._records.add(self._patient_id, RecordKind.XRAY, photo.id, upload_id=upload_id, page_no=page_no)
            log.info("photo %s (%s): X-ray, record %d, %.1f s", photo.id, source, record.id, time.monotonic() - start)
            self._noted(record)
            return Intake(observation, record)
        if upload_id is not None and observation.status is ObservationStatus.NOT_SKIN:
            # A page of an uploaded file that is neither skin nor an X-ray (a short prescription, a form): it stays
            # in the records as a document, so nothing the patient uploaded goes missing.
            record = self._records.add(self._patient_id, RecordKind.DOCUMENT, photo.id, text=text,
                                       upload_id=upload_id, page_no=page_no)
            log.info("page %s/%s (%s): short document, %d words, record %d", upload_id, page_no, source, words, record.id)
            self._noted(record)
            return Intake(observation, record)
        log.info(
            "photo %s (%s): %d words read, observer status %s, observation %d, %.1f s",
            photo.id, source, words, observation.status.value, observation.id, time.monotonic() - start,
        )
        if self._care is not None:
            self._care.record(CareKind.OBSERVATION, Agent.SYSTEM, Source.CV_OBSERVED,
                              f"A photo was added and described: {observation.summary}"[:300],
                              ref=("observations", observation.id))
        return Intake(observation, None)

    def _noted(self, record: MedicalRecord) -> None:
        """The journal entry that tells open conversations a record arrived (they read its text from the records)."""
        if self._care is None:
            return
        what = "An X-ray (kept, never read by a model)" if record.kind is RecordKind.XRAY else "A medical document"
        page = f", page {record.page_no}" if record.page_no else ""
        self._care.record(CareKind.DOCUMENT, Agent.SYSTEM, record.source,
                          f"{what} was added to the records (record {record.id}{page}); its text still needs the "
                          "patient's check." if record.kind is RecordKind.DOCUMENT else f"{what} was added to the records "
                          f"(record {record.id}{page}).", ref=("medical_records", record.id))

    def edit(self, record_id: int, record_date: date | None, notes: str, text: str, text_checked: bool) -> MedicalRecord:
        record = self.get(record_id)
        if record.kind is RecordKind.XRAY:
            text, text_checked = "", False  # an X-ray's text is never read
        validate_edit(text, notes)
        explanation = record.explanation if text == record.text else None  # it explained the old text
        return self._records.update(
            replace(record, record_date=record_date, notes=notes.strip(), text=text, text_checked=text_checked, explanation=explanation)
        )

    def get(self, record_id: int) -> MedicalRecord:
        record = self._records.get(record_id)
        if record is None or record.patient_id != self._patient_id:
            raise LookupError(f"no medical record with id {record_id}")
        return record

    def all(self) -> list[MedicalRecord]:
        return self._records.all(self._patient_id)

    def upload(self, upload_id: str) -> Upload | None:
        """The uploaded file a record came from (its name and page count), if it is this patient's."""
        found = self._uploads.get(upload_id) if self._uploads is not None else None
        return found if found is not None and found.patient_id == self._patient_id else None

    def original(self, upload_id: str) -> tuple[Upload, bytes]:
        """The uploaded file exactly as it came, to open or save it again."""
        found = self.upload(upload_id)
        if found is None or self._uploads is None:
            raise LookupError(f"no upload with id {upload_id}")
        return found, self._uploads.load(upload_id)

    def photo(self, photo_id: str) -> bytes:
        return self._photos.load(photo_id)

    def delete_photo(self, photo_id: str) -> None:
        """The records and written findings stay (marked as having no photo); the image file is removed."""
        self._records.forget_photo(photo_id)
        self._observer.delete_photo(photo_id)

    def _read_text(self, jpeg: bytes) -> str:
        try:
            return self._reader.read_text(jpeg).strip()
        except Exception:  # native code; without text the photo still goes to the observer
            log.warning("text recognition failed; the photo goes to the camera observer", exc_info=True)
            return ""
