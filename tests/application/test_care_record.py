"""The shared patient record: every agent reads its context here and writes what happened here."""

from datetime import date, datetime

from tests.fakes import FakeModel
from virtual_surgeon.application.care_record import CareRecord
from virtual_surgeon.domain.care import Agent, CareKind
from virtual_surgeon.domain.facts import Source

DOC = "# Part 1. History\nBoth forearm bones plated.\n# Part 2. Master Prompt\n## Red Flags\n- pus\n"
TODAY = date(2026, 12, 15)


def care(repos) -> CareRecord:
    return CareRecord(
        repos.patients, repos.measurements, repos.chats, repos.observations, repos.records, repos.events,
        medical_doc=DOC, today=lambda: TODAY,
    )


def test_what_one_agent_writes_the_others_read(repos):
    record = care(repos)
    record.record(CareKind.COACH_NOTE, Agent.COACH, Source.PATIENT_REPORTED, "Pain rose from 2 to 4 during elbow bends.")

    snapshot = record.snapshot()
    assert [e.summary for e in snapshot.events] == ["Pain rose from 2 to 4 during elbow bends."]
    assert snapshot.events[0].agent is Agent.COACH


def test_the_consultant_sees_what_happened_in_rehab(repos):
    record = care(repos)
    record.record(CareKind.REHAB_SESSION, Agent.COACH, Source.PATIENT_REPORTED, "Elbow bends: 3 sets done, pain 2 then 3.")
    record.record(CareKind.COACH_NOTE, Agent.COACH, Source.PATIENT_REPORTED, "Ask about the stiffness after sets.")

    view = record.context_for("consultant", FakeModel().count_tokens, budget=10_000)
    assert "From rehabilitation" in view
    assert "Elbow bends: 3 sets done, pain 2 then 3." in view
    assert "Ask about the stiffness after sets." in view
    assert "Both forearm bones plated." in view  # the history from the medical doc


def test_events_carry_their_date_and_source_into_the_view(repos):
    record = care(repos)
    record.record(CareKind.COACH_NOTE, Agent.COACH, Source.PATIENT_REPORTED, "Wrist feels tight.",
                  occurred_at=datetime(2026, 12, 14, 18, 30))
    view = record.context_for("consultant", FakeModel().count_tokens, budget=10_000)
    assert "2026-12-14 18:30" in view and "patient_reported" in view


def test_a_tight_budget_drops_old_notes_first_and_keeps_warning_signs(repos):
    record = care(repos)
    record.record(CareKind.SAFETY_FLAG, Agent.CONSULTANT, Source.PATIENT_REPORTED, "Warning sign: numb fingers.")
    for i in range(30):
        record.record(CareKind.COACH_NOTE, Agent.COACH, Source.PATIENT_REPORTED, f"Note number {i} about the session.")
    count = FakeModel().count_tokens
    roomy = record.context_for("consultant", count, budget=10_000)
    tight_budget = count(roomy) - 40
    tight = record.context_for("consultant", count, budget=tight_budget)

    assert count(tight) <= tight_budget
    assert "Warning sign: numb fingers." in tight
    assert "Note number 29 about the session." in tight  # the newest note stays
    assert "Note number 0 about the session." not in tight  # the oldest goes first


def test_a_reference_points_back_to_the_row_it_describes(repos):
    record = care(repos)
    saved = repos.measurements.add(repos.patients.get_or_create().id, "operated", "right", 160.0, 180.0)
    e = record.record(CareKind.MEASUREMENT, Agent.SYSTEM, Source.CV_OBSERVED, "20° short of straight.",
                      ref=("elbow_measurements", saved.id))
    assert (e.ref_table, e.ref_id) == ("elbow_measurements", saved.id) and e.id is not None
