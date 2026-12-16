"""Facts read from a checked report: proposed by the model, confirmed, fixed or removed by the patient."""

from dataclasses import replace

import pytest

from tests.fakes import FakeModel
from virtual_surgeon.application.care_record import CareRecord
from virtual_surgeon.application.report_facts import NOT_CHECKED, NOT_READ, TOO_LONG, ReportFactsService, parse_facts
from virtual_surgeon.domain.care import CareKind
from virtual_surgeon.domain.facts import Source
from virtual_surgeon.domain.medical_records import RecordKind
from virtual_surgeon.domain.report_facts import FactKind, FactStatus

ANSWER = (
    '[{"kind": "operation", "text": "Plate fixation of the left radius and ulna on 14.11.2026"},'
    ' {"kind": "implant", "text": "Two LCP plates"},'
    ' {"kind": "restriction", "text": "No weight through the left hand for 6 weeks"}]'
)


class ScriptedModel(FakeModel):
    """Answers each message with the next scripted reply (the last one repeats)."""

    def __init__(self, *replies: str, **kw) -> None:
        super().__init__(**kw)
        self.replies = list(replies)
        self.sent: list[tuple[str, str]] = []

    def start(self, system_prompt):
        conv = super().start(system_prompt)
        model = self

        def stream(message):
            conv.received.append(message)
            model.sent.append((system_prompt, message))
            yield model.replies.pop(0) if len(model.replies) > 1 else model.replies[0]

        conv.stream = stream
        return conv


@pytest.fixture
def pid(repos):
    return repos.patients.get_or_create().id


def checked_document(repos, pid, text="ВЫПИСКА. Остеосинтез лучевой и локтевой костей пластинами. " * 3):
    record = repos.records.add(pid, RecordKind.DOCUMENT, None, text=text)
    return repos.records.update(replace(record, text_checked=True))


def service(repos, pid, model, care=None):
    return ReportFactsService(repos.facts, repos.records, model, pid, care=care)


def test_a_checked_report_is_read_into_proposals(repos, pid):
    model = ScriptedModel(ANSWER)
    record = checked_document(repos, pid)
    facts = service(repos, pid, model).extract(record.id)
    assert [(f.kind, f.status, f.source) for f in facts] == [
        (FactKind.OPERATION, FactStatus.PROPOSED, Source.MODEL_WRITTEN),
        (FactKind.IMPLANT, FactStatus.PROPOSED, Source.MODEL_WRITTEN),
        (FactKind.RESTRICTION, FactStatus.PROPOSED, Source.MODEL_WRITTEN),
    ]
    system, message = model.sent[0]
    assert "List ONLY what the text states" in system and message == record.text
    assert all(c.closed for c in model.conversations)


def test_unchecked_text_is_not_read(repos, pid):
    record = repos.records.add(pid, RecordKind.DOCUMENT, None, text="some report text " * 10)
    model = ScriptedModel(ANSWER)
    with pytest.raises(ValueError, match="Check the document's text"):
        service(repos, pid, model).extract(record.id)
    assert model.sent == []
    assert NOT_CHECKED


def test_an_xray_is_never_read(repos, pid):
    record = repos.records.add(pid, RecordKind.XRAY, None)
    with pytest.raises(ValueError):
        service(repos, pid, ScriptedModel(ANSWER)).extract(record.id)


def test_a_bad_answer_gets_one_retry(repos, pid):
    model = ScriptedModel("Sure! Here are the facts.", ANSWER)
    facts = service(repos, pid, model).extract(checked_document(repos, pid).id)
    assert len(facts) == 3
    assert model.sent[1][1] == "Answer again with the JSON array only."


def test_two_bad_answers_say_so(repos, pid):
    with pytest.raises(ValueError) as exc:
        service(repos, pid, ScriptedModel("no idea")).extract(checked_document(repos, pid).id)
    assert str(exc.value) == NOT_READ


def test_a_text_too_long_for_one_turn_is_refused_before_the_model(repos, pid):
    model = ScriptedModel(ANSWER, max_turn_tokens=50)
    with pytest.raises(ValueError) as exc:
        service(repos, pid, model).extract(checked_document(repos, pid).id)
    assert str(exc.value) == TOO_LONG and model.sent == []


def test_reading_again_replaces_proposals_but_keeps_decided_facts(repos, pid):
    svc = service(repos, pid, ScriptedModel(ANSWER))
    record = checked_document(repos, pid)
    first = svc.extract(record.id)
    svc.decide(first[0].id, FactStatus.CONFIRMED)
    svc.extract(record.id)
    statuses = sorted(f.status.value for f in svc.all())
    assert statuses == ["confirmed", "proposed", "proposed", "proposed"]


def test_confirming_keeps_the_doc_as_source_and_fixing_makes_it_the_patients(repos, pid):
    svc = service(repos, pid, ScriptedModel(ANSWER))
    facts = svc.extract(checked_document(repos, pid).id)
    confirmed = svc.decide(facts[0].id, FactStatus.CONFIRMED)
    assert (confirmed.status, confirmed.source) == (FactStatus.CONFIRMED, Source.CONFIRMED_BY_DOC)
    fixed = svc.decide(facts[2].id, FactStatus.CONFIRMED, text="No weight through the left hand for 8 weeks")
    assert (fixed.source, fixed.text) == (Source.PATIENT_REPORTED, "No weight through the left hand for 8 weeks")
    again = svc.decide(fixed.id, FactStatus.CONFIRMED)  # confirming a fixed fact again keeps it the patient's
    assert again.source is Source.PATIENT_REPORTED
    removed = svc.decide(facts[1].id, FactStatus.REJECTED)
    assert removed.status is FactStatus.REJECTED
    assert [f.id for f in svc.confirmed()] == [facts[0].id, facts[2].id]


def test_a_fact_cannot_go_back_to_proposed_or_be_emptied(repos, pid):
    svc = service(repos, pid, ScriptedModel(ANSWER))
    fact = svc.extract(checked_document(repos, pid).id)[0]
    with pytest.raises(ValueError):
        svc.decide(fact.id, FactStatus.PROPOSED)
    with pytest.raises(ValueError):
        svc.decide(fact.id, FactStatus.CONFIRMED, text="   ")
    with pytest.raises(LookupError):
        svc.decide(999, FactStatus.CONFIRMED)


def test_confirmed_facts_reach_the_consultants_file_and_open_conversations(repos, pid):
    care = CareRecord(repos.patients, repos.measurements, repos.chats, repos.observations, repos.records, repos.events,
                      medical_doc="", profiles=repos.profiles, facts=repos.facts)
    svc = service(repos, pid, ScriptedModel(ANSWER), care=care)
    facts = svc.extract(checked_document(repos, pid).id)
    before = care.context_for("consultant", lambda t: len(t.split()), 100_000)
    assert "Two LCP plates" not in before  # a proposal is never a fact
    svc.decide(facts[1].id, FactStatus.CONFIRMED)
    file = care.context_for("consultant", lambda t: len(t.split()), 100_000)
    assert "- implant: Two LCP plates (source: confirmed_by_doc)" in file
    assert "(report_fact," not in file  # shown in full once, not again as a journal line
    news = care.news_since(0, [CareKind.REPORT_FACT])
    assert [e.summary for e in news] == ["From a report (implant): Two LCP plates"]


def test_parse_facts_cleans_the_models_answer():
    answer = ('Here: [{"kind": "IMPLANT", "text": " Two  plates "}, {"kind": "guess", "text": "Smoker"},'
              ' {"kind": "implant", "text": "two plates"}, {"text": ""}, "junk"]')
    assert parse_facts(answer) == [(FactKind.IMPLANT, "Two plates"), (FactKind.OTHER, "Smoker")]
    assert parse_facts("[]") == []
    with pytest.raises(ValueError):
        parse_facts("no array here")
