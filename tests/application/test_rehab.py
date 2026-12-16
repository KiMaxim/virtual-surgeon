"""The rehab agent: the prescribed program, a deterministic session player, and a coach that only talks."""

import json
import re
from datetime import date, datetime

import pytest

from tests.fakes import FakeModel
from virtual_surgeon.application.care_record import CareRecord
from virtual_surgeon.application.consultant import ErrorEvent, ReplyChunk, SafetyEvent
from virtual_surgeon.application.rehab import RehabCoach, RehabService, SessionPlayer
from virtual_surgeon.domain.care import Agent, CareKind
from virtual_surgeon.domain.facts import Source
from virtual_surgeon.domain.medical_records import RecordKind
from virtual_surgeon.domain.rehab import ItemStatus, Prescriber, StopReason, Symptom

DOC = (
    "# Part 1. History\nSurgeon said: mobilise the arm and gradually straighten the elbow.\n"
    "# Part 2. Master Prompt\n## Red Flags\n- pus\n"
    "## Rehabilitation Exercises and Progress Tracking\nNever invent a program, add exercises, or increase sets.\n"
    "## Treatment and Recommendation Rules\n- Do not prescribe medications.\n"
)
NOW = datetime(2026, 12, 15, 9, 0)


def care(repos) -> CareRecord:
    repos.patients.set_operated_side(repos.patients.get_or_create().id, "right")
    return CareRecord(repos.patients, repos.measurements, repos.chats, repos.observations, repos.records, repos.events,
                      medical_doc=DOC, today=lambda: date(2026, 12, 15), rehab=repos.rehab)


def program(repos, record: CareRecord) -> RehabService:
    service = RehabService(repos.rehab, record)
    service.add_manual(name="Elbow bends", body_part="elbow", instructions="Bend and straighten slowly, no forcing.",
                       sets=2, reps=10, sessions_per_day=3, limits="stop at pain 4/10", pain_limit=4,
                       prescribed_by=Prescriber.PHYSIO, approved_on=date(2026, 12, 10))
    return service


# ---- the program ----

def test_an_exercise_the_patient_types_in_is_active_and_marked_as_patient_reported(repos):
    record = care(repos)
    items = program(repos, record).program()
    assert [i.name for i in items] == ["Elbow bends"]
    assert items[0].source is Source.PATIENT_REPORTED and items[0].approved_by is Prescriber.PHYSIO
    changes = [e for e in record.snapshot().events if e.kind is CareKind.PROGRAM_CHANGE]
    assert len(changes) == 1 and "Elbow bends" in changes[0].summary and changes[0].agent is Agent.COACH


def test_a_proposed_exercise_counts_only_after_the_patient_confirms_who_prescribed_it(repos):
    record = care(repos)
    service = RehabService(repos.rehab, record)
    proposed = service.propose(name="Wrist circles", body_part="wrist", instructions="Slow circles.", sets=1, reps=5,
                               source_record_id=None)
    assert proposed.status is ItemStatus.PROPOSED and service.program() == []
    service.confirm(proposed.id, Prescriber.SURGEON, date(2026, 12, 12))
    assert [i.name for i in service.program()] == ["Wrist circles"]


def test_a_removed_exercise_leaves_the_program(repos):
    record = care(repos)
    service = program(repos, record)
    service.remove(service.program()[0].id)
    assert service.program() == []


# ---- the session player: deterministic, the model only talks ----

def test_a_session_walks_the_program_and_writes_its_result_to_the_shared_record(repos):
    record = care(repos)
    program(repos, record)
    player = SessionPlayer(repos.rehab, record, now=lambda: NOW)
    start = player.start(pain=2, symptoms=set(), note="")
    assert start.allowed and start.step.item_name == "Elbow bends" and start.step.set_no == 1
    step = player.log_set(reps_done=10, pain_now=2, symptoms=set())
    assert step.step.set_no == 2
    step = player.log_set(reps_done=8, pain_now=3, symptoms=set())
    assert step.finished
    session = player.finish(pain_after=3)
    assert session.completed and session.pain_before == 2 and session.pain_after == 3
    assert [s.reps_done for s in repos.rehab.sets(session.id)] == [10, 8]
    logged = [e for e in record.snapshot().events if e.kind is CareKind.REHAB_SESSION]
    assert len(logged) == 1 and "pain 2 → 3" in logged[0].summary and logged[0].ref_table == "rehab_sessions"


def test_pain_rising_two_points_stops_the_exercise_and_leaves_a_note_for_the_consultant(repos):
    record = care(repos)
    program(repos, record)
    player = SessionPlayer(repos.rehab, record, now=lambda: NOW)
    player.start(pain=1, symptoms=set(), note="")
    step = player.log_set(reps_done=10, pain_now=3, symptoms=set())
    assert step.stopped is StopReason.PAIN_RISE and "stop" in step.message.lower()
    session = player.finish(pain_after=3)
    assert not session.completed and session.stop_reason is StopReason.PAIN_RISE
    notes = [e for e in record.snapshot().events if e.kind is CareKind.COACH_NOTE]
    assert len(notes) == 1 and "pain_rise" in notes[0].summary


def test_a_warning_sign_before_the_session_blocks_it_and_shows_the_urgent_message(repos):
    record = care(repos)
    program(repos, record)
    player = SessionPlayer(repos.rehab, record, now=lambda: NOW)
    start = player.start(pain=2, symptoms=set(), note="my fingers are cold and blue")
    assert not start.allowed and start.reason is StopReason.WARNING_SIGN
    assert "emergency" in start.message.lower() or "surgeon" in start.message.lower()
    assert any(e.kind is CareKind.SAFETY_FLAG for e in record.snapshot().events)
    assert repos.rehab.recent_sessions(record.patient.id) == []  # no session was started


def test_numbness_before_the_session_means_no_session_today(repos):
    record = care(repos)
    program(repos, record)
    start = SessionPlayer(repos.rehab, record, now=lambda: NOW).start(pain=1, symptoms={Symptom.NUMBNESS}, note="")
    assert not start.allowed and start.reason is StopReason.NUMBNESS


def test_without_a_confirmed_program_there_is_no_session(repos):
    record = care(repos)
    start = SessionPlayer(repos.rehab, record, now=lambda: NOW).start(pain=1, symptoms=set(), note="")
    assert not start.allowed and start.reason is None and "program" in start.message.lower()


# ---- the coach: explains and encourages, never prescribes ----

def test_the_coach_is_primed_with_its_rules_and_the_program(repos):
    record = care(repos)
    program(repos, record)
    model = FakeModel(reply="Bend slowly to where it feels tight, then straighten.")
    coach = RehabCoach(record, repos.rehab, model, DOC)
    coach.open()
    item = RehabService(repos.rehab, record).program()[0]
    text = "".join(e.text for e in coach.explain(item.id) if isinstance(e, ReplyChunk))
    assert text.startswith("Bend slowly")
    context = model.conversations[0].context
    assert "Never invent a program" in context
    assert "Elbow bends" in context and "2 sets × 10 reps" in context


def test_a_warning_sign_asked_of_the_coach_gets_the_safety_net_not_the_model(repos):
    record = care(repos)
    model = FakeModel()
    coach = RehabCoach(record, repos.rehab, model, DOC)
    coach.open()
    events = list(coach.ask("my fingers are cold and blue, can I keep going?"))
    assert isinstance(events[0], SafetyEvent)
    assert not any(isinstance(e, ReplyChunk) for e in events)


def test_the_coach_reads_a_checked_physio_sheet_into_proposals_the_patient_must_confirm(repos):
    record = care(repos)
    pid = record.patient.id
    sheet = repos.records.add(pid, RecordKind.DOCUMENT, None, "Elbow flexion/extension 3x10, 3 times a day. Pain up to 3/10.")
    from dataclasses import replace

    sheet = repos.records.update(replace(sheet, text_checked=True))
    answer = json.dumps([{"name": "Elbow flexion and extension", "body_part": "elbow", "sets": 3, "reps": 10,
                          "sessions_per_day": 3, "pain_limit": 3, "instructions": "Bend and straighten.", "limits": "Pain up to 3/10."}])
    coach = RehabCoach(record, repos.rehab, FakeModel(reply=answer), DOC)
    proposed = coach.extract_program(sheet)
    assert [p.name for p in proposed] == ["Elbow flexion and extension"]
    assert proposed[0].status is ItemStatus.PROPOSED and proposed[0].source is Source.CONFIRMED_BY_DOC
    assert proposed[0].source_record_id == sheet.id and RehabService(repos.rehab, record).program() == []


def test_an_unchecked_document_is_not_read_into_a_program(repos):
    record = care(repos)
    sheet = repos.records.add(record.patient.id, RecordKind.DOCUMENT, None, "Elbow bends 3x10")
    with pytest.raises(ValueError):
        RehabCoach(record, repos.rehab, FakeModel(), DOC).extract_program(sheet)


def test_the_coach_view_of_the_record_shows_what_the_consultant_learned(repos):
    record = care(repos)
    record.record(CareKind.CONSULTATION_SUMMARY, Agent.CONSULTANT, Source.MODEL_WRITTEN, "Wrist stiff in the mornings.")
    view = record.context_for("coach", FakeModel().count_tokens, budget=10_000)
    assert "From consultation" in view and "Wrist stiff in the mornings." in view
    assert "No program yet" in view


def test_garbled_json_from_the_model_is_an_error_not_a_program(repos):
    record = care(repos)
    sheet = repos.records.add(record.patient.id, RecordKind.DOCUMENT, None, "Elbow bends 3x10")
    from dataclasses import replace

    sheet = repos.records.update(replace(sheet, text_checked=True))
    coach = RehabCoach(record, repos.rehab, FakeModel(reply="Sure! Here are some exercises."), DOC)
    with pytest.raises(ValueError):
        coach.extract_program(sheet)
    assert RehabService(repos.rehab, record).proposed() == []


def test_errors_from_the_model_do_not_crash_the_coach(repos):
    record = care(repos)
    coach = RehabCoach(record, repos.rehab, FakeModel(fail=True), DOC)
    coach.open()
    events = list(coach.ask("how do I do this?"))
    assert any(isinstance(e, ErrorEvent) for e in events)


def test_the_coach_hears_about_a_session_finished_after_it_was_primed(repos):
    record = care(repos)
    program(repos, record)
    model = FakeModel(reply="Good effort today.")
    coach = RehabCoach(record, repos.rehab, model, DOC)
    coach.open()
    player = SessionPlayer(repos.rehab, record, now=lambda: NOW)
    player.start(pain=1, symptoms=set(), note="")
    player.log_set(reps_done=10, pain_now=3, symptoms=set())
    player.finish(pain_after=3)
    list(coach.ask("How did I do?"))
    assert "stopped (pain_rise)" in model.conversations[-1].patient_turns[-1]


TABLE_SHEET = """Home Exercise Programme - Phase 1 (weeks 2 to 6)
# Exercise How to do it Dose
1 Finger tendon glides Move through 5 positions.
10 reps of each position, hold 3 s
2 Thumb opposition Touch the tip of the thumb to each finger.
10 reps
3 Active elbow bending
and straightening
Sit or stand side-on. Bend, then straighten. No forcing.
3 sets of 10, hold 5 s when straight
"""


class _Scripted(FakeModel):
    """Answers the n-th message of the extraction conversation with the n-th reply."""

    def __init__(self, *replies):
        super().__init__()
        self.replies, self.sent = list(replies), []

    def start(self, system_prompt):
        conv = super().start(system_prompt)

        def stream(message):
            self.sent.append(message)
            yield self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]

        conv.stream = stream
        return conv


def test_a_table_read_as_one_lump_is_asked_again_exercise_by_exercise(repos):
    """Measured 2026-12-16 on the real sheet: the model put a six-row table into one item "home exercise programme"
    with no numbers, so nothing could be counted. One lump for several numbered rows gets one stricter retry."""
    from dataclasses import replace

    record = care(repos)
    sheet = repos.records.add(record.patient.id, RecordKind.DOCUMENT, None, TABLE_SHEET)
    sheet = repos.records.update(replace(sheet, text_checked=True))
    lump = json.dumps([{"name": "Home exercise programme", "body_part": "other", "instructions": "As in the sheet"}])
    split = json.dumps([
        {"name": "Finger tendon glides", "body_part": "fingers", "reps": 10, "hold_seconds": 3},
        {"name": "Thumb opposition", "body_part": "fingers", "reps": 10},
        {"name": "Active elbow bending and straightening", "body_part": "elbow", "sets": 3, "reps": 10, "hold_seconds": 5},
    ])
    model = _Scripted(lump, split)
    proposed = RehabCoach(record, repos.rehab, model, DOC).extract_program(sheet)
    assert [p.name for p in proposed] == ["Finger tendon glides", "Thumb opposition", "Active elbow bending and straightening"]
    assert (proposed[2].body_part, proposed[2].sets, proposed[2].reps) == ("elbow", 3, 10)
    assert "own item" in model.sent[1]


def test_a_single_exercise_sheet_is_not_asked_again(repos):
    from dataclasses import replace

    record = care(repos)
    sheet = repos.records.add(record.patient.id, RecordKind.DOCUMENT, None, "Elbow bends 3x10, three times a day.")
    sheet = repos.records.update(replace(sheet, text_checked=True))
    model = _Scripted(json.dumps([{"name": "Elbow bends", "body_part": "elbow", "sets": 3, "reps": 10}]))
    assert len(RehabCoach(record, repos.rehab, model, DOC).extract_program(sheet)) == 1
    assert not any("own item" in m for m in model.sent)  # names, then the one exercise; no "split it" retry


def test_the_extraction_prompt_explains_tables_read_from_a_pdf():
    from virtual_surgeon.application.prompts.coach import EXTRACT_SYSTEM

    assert "numbered row" in EXTRACT_SYSTEM and "its own item" in EXTRACT_SYSTEM


SIX_ROWS = TABLE_SHEET + """4 Active wrist bending and straightening Lift the hand up, then let it drop.
2 sets of 10
5 Active forearm rotation Turn the palm up, then down.
2 sets of 10
6 Shoulder movement Lift the arm forwards and up.
10 reps, 2 times a day
"""
SIX = [
    {"name": "Finger tendon glides", "body_part": "fingers", "reps": 10, "hold_seconds": 3, "instructions": "Move through 5 positions: straight hand, hook fist, full fist, tabletop, straight fist."},
    {"name": "Thumb opposition", "body_part": "fingers", "reps": 10, "instructions": "Touch the tip of the thumb to the tip of each finger in turn, then open the hand wide."},
    {"name": "Active elbow bending and straightening", "body_part": "elbow", "sets": 3, "reps": 10, "hold_seconds": 5, "instructions": "Sit or stand side-on. Bend the elbow as far as comfortable, then straighten it as far as comfortable."},
    {"name": "Active wrist bending and straightening", "body_part": "wrist", "sets": 2, "reps": 10, "instructions": "Rest the forearm on a table, palm down, hand over the edge. Lift the hand up, then let it drop down slowly."},
    {"name": "Active forearm rotation", "body_part": "forearm", "sets": 2, "reps": 10, "instructions": "Elbow tucked at your side and bent to 90 degrees. Slowly turn the palm up, then down."},
    {"name": "Shoulder movement", "body_part": "shoulder", "reps": 10, "sessions_per_day": 2, "instructions": "Lift the left arm forwards and up as far as comfortable, then lower slowly."},
]


class _CappedSheetReader(FakeModel):
    """Like MedGemma on the GPU: every answer stops after `cap` characters (600 output tokens). Answers what it is
    asked: the names, one exercise by its number, or (the old way) the whole list."""

    def __init__(self, cap=900):
        super().__init__()
        self.cap, self.sent = cap, []

    def start(self, system_prompt):
        conv = super().start(system_prompt)

        def stream(message):
            self.sent.append(message)
            match = re.match(r"\[Exercise (\d+)", message)
            if match:
                answer = json.dumps(SIX[int(match.group(1)) - 1])
            elif message == SIX_ROWS and "names" in system_prompt:
                answer = json.dumps([e["name"] for e in SIX])
            else:
                answer = json.dumps(SIX)  # the whole programme in one answer
            yield answer[: self.cap]

        conv.stream = stream
        return conv


def test_a_long_sheet_is_read_even_when_every_answer_is_cut_at_the_output_limit(repos):
    """Measured 2026-12-16 on the real six-row sheet: both answers stopped at exactly 600 output tokens, the JSON
    array was cut and the patient saw "no JSON array in the answer". Each answer must stay small."""
    from dataclasses import replace

    assert len(json.dumps(SIX)) > 900 and all(len(json.dumps(e)) < 900 for e in SIX)
    record = care(repos)
    sheet = repos.records.add(record.patient.id, RecordKind.DOCUMENT, None, SIX_ROWS)
    sheet = repos.records.update(replace(sheet, text_checked=True))
    model = _CappedSheetReader()
    proposed = RehabCoach(record, repos.rehab, model, DOC).extract_program(sheet)
    assert [p.name for p in proposed] == [e["name"] for e in SIX]
    elbow = proposed[2]
    assert (elbow.body_part, elbow.sets, elbow.reps, elbow.hold_seconds) == ("elbow", 3, 10, 5)
    assert proposed[5].body_part == "shoulder" and proposed[5].sessions_per_day == 2
