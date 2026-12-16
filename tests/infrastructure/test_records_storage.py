from dataclasses import replace
from datetime import date

import cv2
import numpy as np

from virtual_surgeon.domain.facts import Source
from virtual_surgeon.domain.medical_records import RecordKind


def _jpeg() -> bytes:
    ok, buf = cv2.imencode(".jpg", np.full((40, 60, 3), 128, np.uint8))
    assert ok
    return buf.tobytes()


def test_a_document_record_round_trips_with_its_text(repos):
    patient = repos.patients.get_or_create()
    photo = repos.photos.save(patient.id, _jpeg(), "upload")

    rec = repos.records.add(patient.id, RecordKind.DOCUMENT, photo.id, text="Заключение: консолидация не завершена.")

    got = repos.records.get(rec.id)
    assert got == rec
    assert got.kind is RecordKind.DOCUMENT
    assert got.text == "Заключение: консолидация не завершена."
    assert got.photo_id == photo.id
    assert (got.record_date, got.notes, got.explanation, got.text_checked) == (None, "", None, False)
    assert got.source is Source.PATIENT_REPORTED  # unchecked text is not yet a confirmed fact


def test_update_writes_the_patients_edits_and_the_explanation(repos):
    patient = repos.patients.get_or_create()
    rec = repos.records.add(patient.id, RecordKind.DOCUMENT, None, text="Date 02112/2026")

    saved = repos.records.update(
        replace(rec, text="Date 02/12/2026", text_checked=True, record_date=date(2026, 12, 2), notes="surgeon: fine", explanation="It says…")
    )

    assert repos.records.get(rec.id) == saved
    assert (saved.text, saved.text_checked, saved.record_date) == ("Date 02/12/2026", True, date(2026, 12, 2))
    assert (saved.notes, saved.explanation) == ("surgeon: fine", "It says…")
    assert saved.source is Source.CONFIRMED_BY_DOC


def test_all_lists_records_by_their_date_oldest_first_undated_by_when_added(repos):
    patient = repos.patients.get_or_create()
    late = repos.records.add(patient.id, RecordKind.XRAY, None)
    early = repos.records.add(patient.id, RecordKind.DOCUMENT, None, text="report")
    repos.records.update(replace(late, record_date=date(2026, 12, 10)))
    repos.records.update(replace(early, record_date=date(2026, 11, 28)))
    undated = repos.records.add(patient.id, RecordKind.XRAY, None)

    assert [r.id for r in repos.records.all(patient.id)] == [early.id, late.id, undated.id]


def test_forget_photo_keeps_the_record(repos):
    patient = repos.patients.get_or_create()
    photo = repos.photos.save(patient.id, _jpeg(), "upload")
    rec = repos.records.add(patient.id, RecordKind.XRAY, photo.id)

    repos.records.forget_photo(photo.id)

    assert repos.records.get(rec.id).photo_id is None


def test_chat_messages_can_point_at_a_record(repos):
    patient = repos.patients.get_or_create()
    rec = repos.records.add(patient.id, RecordKind.XRAY, None)
    chat = repos.chats.start(patient.id)

    msg = repos.chats.add_message(chat.id, "record", "saved", record_id=rec.id)

    assert repos.chats.messages(chat.id) == [msg]
    assert msg.record_id == rec.id
