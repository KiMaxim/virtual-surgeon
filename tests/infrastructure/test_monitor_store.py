"""The monitor's store keeps numbers, rule names and references: never the patient's words or the replies."""

from datetime import date

from tests.fakes import FakeModel
from virtual_surgeon.application.consultant import ChatService
from virtual_surgeon.application.monitoring import Monitor
from virtual_surgeon.infrastructure.monitoring.models import MonitoredTextModel
from virtual_surgeon.infrastructure.monitoring.store import SqlMonitorStore
from virtual_surgeon.infrastructure.persistence.database import Database


def test_nothing_the_patient_wrote_or_the_model_replied_is_stored(repos, tmp_path):
    db = Database(f"sqlite:///{tmp_path / 'test.db'}")
    jsonl = tmp_path / "agents.jsonl"
    store = SqlMonitorStore(db, jsonl)
    monitor = Monitor(store, background=False)
    model = MonitoredTextModel(FakeModel(reply="ZEBRAREPLY says the X-ray shows 31 degrees"), monitor)
    chat = ChatService(
        repos.patients, repos.measurements, repos.chats, repos.observations, repos.records, model, medical_doc="# Part 2\nrules",
        today=lambda: date(2026, 12, 15), monitor=monitor,
    )
    chat.open()
    list(chat.send("QUARTZPATIENT my thumb burns"))

    dump = "\n".join(str(row) for row in store.dump()) + jsonl.read_text()
    assert "QUARTZPATIENT" not in dump and "ZEBRAREPLY" not in dump
    assert "image_reading" in dump  # the finding itself is kept
    assert oct(jsonl.stat().st_mode & 0o777) == "0o600"


def test_the_report_counts_turns_calls_and_findings_per_role(tmp_path):
    from virtual_surgeon.domain.monitoring import AgentTurn, Finding, ModelCall

    store = SqlMonitorStore(Database(f"sqlite:///{tmp_path / 'r.db'}"), tmp_path / "a.jsonl")
    turn = store.add_turn(AgentTurn.start("consultant", ("chat_sessions", 1)).finish(reply_chars=40))
    store.add_call(ModelCall(turn_id=turn.id, role="consultant", first_chunk_ms=300, total_ms=900, prompt_tokens=50,
                             output_tokens=20, turn_limit=4400, empty=False, error=None))
    store.add_findings([Finding(turn_id=turn.id, role="consultant", source="rule", category="deviation",
                                rule="reassurance", severity="high", detail="reassurance")])
    report = store.report()
    assert report["consultant"]["turns"] == 1 and report["consultant"]["calls"] == 1
    assert report["consultant"]["findings"] == {"deviation:reassurance": 1}
    assert report["consultant"]["total_ms_p50"] == 900
