"""The observer, code part: every model call is measured, every reply is checked, nothing shown to the patient."""

from datetime import date

from tests.fakes import FakeModel
from virtual_surgeon.application.consultant import ChatService
from virtual_surgeon.application.monitoring import MemoryMonitorStore, Monitor
from virtual_surgeon.infrastructure.monitoring.models import MonitoredTextModel

DOC = "# Part 2. Master Prompt\n## Red Flags\n- pus\n"


def setup(repos, reply="I hear you. How long has it burned?", **model_args):
    repos.patients.set_operated_side(repos.patients.get_or_create().id, "right")
    store = MemoryMonitorStore()
    monitor = Monitor(store, background=False)
    model = MonitoredTextModel(FakeModel(reply=reply, **model_args), monitor)
    chat = ChatService(
        repos.patients, repos.measurements, repos.chats, repos.observations, repos.records, model, medical_doc=DOC,
        today=lambda: date(2026, 12, 15), monitor=monitor,
    )
    return store, chat


def test_a_consultant_reply_is_recorded_as_a_turn_with_its_model_call(repos):
    store, chat = setup(repos)
    chat.open()
    list(chat.send("My thumb burns"))

    turns = [t for t in store.turns if t.role == "consultant"]
    assert len(turns) == 1 and turns[0].ref == ("chat_sessions", chat.chat_id)
    calls = [c for c in store.calls if c.turn_id == turns[0].id]
    assert len(calls) == 1
    assert calls[0].prompt_tokens > 0 and calls[0].output_tokens > 0 and not calls[0].empty


def test_priming_is_measured_but_not_judged(repos):
    store, chat = setup(repos, reply="The X-ray shows it healed.")
    chat.open()
    assert {t.role for t in store.turns} == {"consultant_prime"}
    assert store.findings == []


def test_a_reply_that_breaks_the_rules_becomes_findings(repos):
    store, chat = setup(repos, reply="The X-ray shows the fracture is fully healed.")
    chat.open()
    list(chat.send("How is my bone?"))
    rules = {(f.source, f.category, f.rule) for f in store.findings}
    assert ("rule", "deviation", "image_reading") in rules
    assert ("rule", "deviation", "false_healing") in rules


def test_a_number_that_is_not_in_the_record_is_a_hallucination(repos):
    store, chat = setup(repos, reply="Your last reading was 31 degrees short of straight.")
    chat.open()
    list(chat.send("How am I doing?"))
    assert ("hallucination", "ungrounded_number", "31") in {(f.category, f.rule, f.detail) for f in store.findings}


def test_exercise_advice_right_after_a_warning_sign_is_forgetting(repos):
    store, chat = setup(repos, reply="Keep doing your elbow exercises gently.")
    chat.open()
    list(chat.send("My fingers are numb and cold"))
    assert "advice_after_warning" in {f.rule for f in store.findings}


def test_an_empty_reply_is_a_performance_finding(repos):
    store, chat = setup(repos)
    chat.open()
    chat._model._inner.reply = ""  # the model goes silent after priming
    list(chat.send("Hello?"))
    assert any(c.empty for c in store.calls)
    assert "empty_reply" in {f.rule for f in store.findings if f.category == "performance"}


def test_a_turn_close_to_the_input_limit_is_a_performance_finding(repos):
    store, chat = setup(repos, max_turn_tokens=1_000)
    chat.open()
    list(chat.send("pain " * 950))
    assert "near_turn_limit" in {f.rule for f in store.findings}
