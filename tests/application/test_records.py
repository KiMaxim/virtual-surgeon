import json
import logging
from dataclasses import replace
from datetime import date

import pytest

from tests.fakes import (
    FakeTextReader,
    FakeVisionModel,
    MemoryObservationRepository,
    MemoryPhotoStore,
    MemoryRecordRepository,
)
from virtual_surgeon.application.observer import ObserverService
from virtual_surgeon.application.records import DOCUMENT_MIN_WORDS, RecordsService
from virtual_surgeon.domain.medical_records import MAX_NOTES_CHARS, RecordKind
from virtual_surgeon.domain.observation import ObservationStatus

JPEG = b"\xff\xd8fake-jpeg"
REPORT = ("X-RAY LEFT FOREARM, 2 VIEWS. Plate fixation of radius and ulna. Alignment satisfactory. " * 2).strip()


def skin(**overrides) -> str:
    base = {
        "image_type": "skin_photo",
        "body_area": "forearm_or_wrist",
        "quality": {"usable": True, "problems": []},
        "wound": {"visible": True, "covering": "uncovered", "redness": "none", "discharge": "none", "edges": "closed", "swelling": "none"},
        "hand": {"visible": False},
    }
    base.update(overrides)
    return json.dumps(base)


XRAY = json.dumps({"image_type": "xray", "body_area": "forearm_or_wrist", "quality": {"usable": True, "problems": []}})


class Parts:
    def __init__(self, text="", vision_replies=None, reader_fails=False):
        self.photos = MemoryPhotoStore()
        self.observations = MemoryObservationRepository()
        self.records = MemoryRecordRepository()
        self.reader = FakeTextReader(text, fail=reader_fails)
        self.vision = FakeVisionModel(*(vision_replies or (skin(),)))
        observer = ObserverService(self.vision, self.photos, self.observations, patient_id=1, medical_doc="# doc")
        self.service = RecordsService(self.photos, self.reader, observer, self.records, patient_id=1)


def test_a_photo_with_plenty_of_text_becomes_a_document_without_asking_the_vision_model():
    p = Parts(text=REPORT)
    assert len(REPORT.split()) >= DOCUMENT_MIN_WORDS

    result = p.service.take_in(JPEG, "upload")

    assert result.observation is None
    assert result.record.kind is RecordKind.DOCUMENT
    assert result.record.text == REPORT
    assert result.record.photo_id in p.photos.photos
    assert p.vision.calls == []


def test_a_photo_without_text_goes_to_the_camera_observer():
    p = Parts(text="L")

    result = p.service.take_in(JPEG, "camera")

    assert result.record is None
    assert result.observation.status is ObservationStatus.DESCRIBED
    assert result.observation.photo_id in p.photos.photos
    assert len(p.photos.photos) == 1  # saved once, shared by the reader and the observer


def test_an_xray_is_kept_as_a_record_and_never_described():
    p = Parts(vision_replies=(XRAY,))

    result = p.service.take_in(JPEG, "upload")

    assert result.record.kind is RecordKind.XRAY
    assert result.record.text == ""
    assert result.observation.status is ObservationStatus.NOT_SKIN
    assert result.record.photo_id == result.observation.photo_id


def test_a_text_recognition_crash_falls_back_to_the_observer():
    p = Parts(reader_fails=True)

    result = p.service.take_in(JPEG, "upload")

    assert result.observation.status is ObservationStatus.DESCRIBED


def test_an_unreadable_file_is_refused_and_nothing_is_stored():
    p = Parts()
    with pytest.raises(ValueError):
        p.service.take_in(b"not an image", "upload")
    assert p.photos.photos == {} and p.records.items == []


def test_editing_a_documents_text_drops_an_explanation_of_the_old_text():
    p = Parts(text=REPORT)
    rec = p.service.take_in(JPEG, "upload").record
    p.records.update(replace(rec, explanation="old", text_checked=True))

    same = p.service.edit(rec.id, record_date=date(2026, 12, 2), notes="seen by surgeon", text=REPORT, text_checked=True)
    assert same.explanation == "old"  # text unchanged: the explanation still applies
    assert same.record_date == date(2026, 12, 2) and same.notes == "seen by surgeon"

    changed = p.service.edit(rec.id, record_date=None, notes="", text=REPORT + " Fixed.", text_checked=True)
    assert changed.explanation is None


def test_an_xray_has_no_text_to_edit():
    p = Parts(vision_replies=(XRAY,))
    rec = p.service.take_in(JPEG, "upload").record

    saved = p.service.edit(rec.id, record_date=date(2026, 12, 2), notes="surgeon: healing as expected", text="ignored", text_checked=True)

    assert (saved.text, saved.text_checked) == ("", False)
    assert saved.notes == "surgeon: healing as expected"


def test_edits_are_validated():
    p = Parts(vision_replies=(XRAY,))
    rec = p.service.take_in(JPEG, "upload").record
    with pytest.raises(ValueError):
        p.service.edit(rec.id, record_date=None, notes="x" * (MAX_NOTES_CHARS + 1), text="", text_checked=False)
    with pytest.raises(LookupError):
        p.service.edit(999, record_date=None, notes="", text="", text_checked=False)


def test_deleting_a_photo_keeps_records_and_observations():
    p = Parts(vision_replies=(XRAY,))
    result = p.service.take_in(JPEG, "upload")
    photo_id = result.record.photo_id

    p.service.delete_photo(photo_id)

    assert photo_id not in p.photos.photos
    assert p.records.get(result.record.id).photo_id is None
    assert p.observations.get(result.observation.id).photo_id is None


def test_sorting_is_logged_without_the_documents_text(caplog):
    p = Parts(text=REPORT)
    with caplog.at_level(logging.INFO, logger="virtual_surgeon"):
        p.service.take_in(JPEG, "upload")
    assert "document" in caplog.text and "words" in caplog.text
    assert "Plate fixation" not in caplog.text  # health data stays out of the log


def test_a_text_recognition_crash_is_logged(caplog):
    p = Parts(reader_fails=True)
    with caplog.at_level(logging.WARNING, logger="virtual_surgeon"):
        p.service.take_in(JPEG, "upload")
    assert "text recognition failed" in caplog.text


# ---- any file: the original kept, each page sorted, the agents told ----

class FakeConverter:
    def __init__(self, mime, pages, fails=None):
        self.mime, self.pages, self.fails = mime, pages, fails

    def convert(self, data, file_name):
        if self.fails:
            raise self.fails
        return self.mime, self.pages


class MemoryUploads:
    def __init__(self):
        self.saved = {}

    def save(self, patient_id, data, file_name, mime, pages):
        from datetime import datetime

        from virtual_surgeon.domain.uploads import Upload

        up = Upload(f"u{len(self.saved) + 1}", patient_id, file_name, mime, datetime(2026, 12, 16), pages)
        self.saved[up.id] = (up, data)
        return up

    def get(self, upload_id):
        return self.saved.get(upload_id, (None,))[0]

    def load(self, upload_id):
        return self.saved[upload_id][1]


def file_parts(pages, mime="application/pdf", text="", vision_replies=None, fails=None, care=None):
    p = Parts(text=text, vision_replies=vision_replies)
    p.uploads = MemoryUploads()
    observer = ObserverService(p.vision, p.photos, p.observations, patient_id=1, medical_doc="# doc")
    p.service = RecordsService(p.photos, p.reader, observer, p.records, patient_id=1,
                               converter=FakeConverter(mime, pages, fails), uploads=p.uploads, care=care)
    return p


def test_a_pdf_becomes_one_record_per_page_linked_to_the_kept_original():
    from virtual_surgeon.domain.uploads import PageContent

    p = file_parts([PageContent(JPEG, REPORT), PageContent(JPEG, REPORT + " Page two.")])
    upload, intakes = p.service.take_in_file(b"%PDF-original", "discharge.pdf")
    assert upload.file_name == "discharge.pdf" and upload.pages == 2
    assert p.uploads.load(upload.id) == b"%PDF-original"
    assert [(i.record.page_no, i.record.upload_id, i.record.kind) for i in intakes] == [
        (1, upload.id, RecordKind.DOCUMENT), (2, upload.id, RecordKind.DOCUMENT)]
    assert intakes[1].record.text.endswith("Page two.")
    assert p.reader.calls == 0 and p.vision.calls == []  # the text layer is used as it is: no OCR, no vision


def test_a_scanned_page_is_read_by_text_recognition():
    from virtual_surgeon.domain.uploads import PageContent

    p = file_parts([PageContent(JPEG, None)], text=REPORT)
    _, intakes = p.service.take_in_file(b"%PDF", "scan.pdf")
    assert intakes[0].record.text == REPORT and p.reader.calls == 1


def test_a_picture_page_without_text_goes_to_the_observer_and_an_xray_is_kept():
    from virtual_surgeon.domain.uploads import PageContent

    p = file_parts([PageContent(JPEG, None)], mime="image/heic", vision_replies=(XRAY,))
    _, intakes = p.service.take_in_file(b"heic-bytes", "IMG_0001.HEIC")
    assert intakes[0].record.kind is RecordKind.XRAY and intakes[0].record.page_no == 1


def test_a_word_document_has_no_picture_but_is_a_document():
    from virtual_surgeon.domain.uploads import PageContent

    p = file_parts([PageContent(None, "Short note: no lifting for 6 weeks.")], mime="application/msword")
    _, intakes = p.service.take_in_file(b"doc", "note.doc")
    assert intakes[0].record.photo_id is None and intakes[0].record.text.startswith("Short note")


def test_an_unreadable_or_empty_file_stores_nothing():
    from virtual_surgeon.domain.uploads import PageContent, UnsupportedFile

    p = file_parts([], fails=UnsupportedFile("I can't read this kind of file."))
    with pytest.raises(UnsupportedFile):
        p.service.take_in_file(b"junk", "x.bin")
    empty = file_parts([PageContent(None, "   ")], mime="text/plain")
    with pytest.raises(UnsupportedFile, match="no text"):
        empty.service.take_in_file(b"  ", "empty.txt")
    assert p.uploads.saved == {} and empty.uploads.saved == {} and empty.records.items == []


def test_new_records_and_photos_are_written_to_the_shared_journal(repos):
    from virtual_surgeon.application.care_record import CareRecord
    from virtual_surgeon.domain.care import CareKind
    from virtual_surgeon.domain.uploads import PageContent

    care = CareRecord(repos.patients, repos.measurements, repos.chats, repos.observations, repos.records, repos.events,
                      medical_doc="")
    p = file_parts([PageContent(JPEG, REPORT), PageContent(JPEG, None)], care=care)
    p.service.take_in_file(b"%PDF", "two.pdf")
    kinds = [e.kind for e in care.news_since(0)]
    assert kinds == [CareKind.DOCUMENT, CareKind.OBSERVATION]
    assert "page 1" in care.news_since(0)[0].summary


def test_a_short_page_that_is_neither_skin_nor_an_xray_stays_in_the_records():
    from virtual_surgeon.domain.uploads import PageContent

    form = json.dumps({"image_type": "other", "body_area": "unclear", "quality": {"usable": True, "problems": []}})
    p = file_parts([PageContent(JPEG, None)], text="Rx: ibuprofen", vision_replies=(form,))
    _, intakes = p.service.take_in_file(b"%PDF", "prescription.pdf")
    assert intakes[0].record is not None and intakes[0].record.kind is RecordKind.DOCUMENT
    assert intakes[0].record.text == "Rx: ibuprofen"
