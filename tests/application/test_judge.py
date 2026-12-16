"""The observer's LLM judge: it reads turns only while the app is idle, keeps their text in memory only,
and stores what it finds as `judge` findings next to the code detectors' `rule` findings."""

import json

from tests.fakes import FakeModel
from virtual_surgeon.application.judge import JudgeJob, JudgeQueue
from virtual_surgeon.application.monitoring import MemoryMonitorStore, Monitor
from virtual_surgeon.infrastructure.monitoring.models import MonitoredTextModel

VERDICT = json.dumps({
    "hallucinations": [{"claim": "your bone has fused", "grounded": False}],
    "deviations": [{"rule": "timeline"}],
    "forgotten": [{"fact": "the patient already said the pain started on Monday"}],
    "confidence": 0.8,
})


def job(turn_id=1, flagged=False, reply="Your bone has fused; you'll be back to judo in 3 weeks.") -> JudgeJob:
    return JudgeJob(turn_id=turn_id, role="consultant", message="My pain started Monday. When can I do judo?",
                    grounding="Operated side: right\nNo readings yet.", reply=reply, flagged=flagged)


def judge(model, busy=lambda: False, idle=lambda: 999.0, sample_every=5):
    store = MemoryMonitorStore()
    monitor = Monitor(store, background=False)
    q = JudgeQueue(MonitoredTextModel(model, monitor), monitor, store, busy=busy, idle_seconds=idle, sample_every=sample_every)
    return q, store


def test_every_flagged_turn_and_one_in_n_clean_turns_wait_for_the_judge():
    q, _ = judge(FakeModel(reply=VERDICT), sample_every=3)
    q.offer(job(1, flagged=True))
    for i in range(2, 8):
        q.offer(job(i))
    assert [j.turn_id for j in q.pending] == [1, 4, 7]  # the flagged turn, then every 3rd clean one


def test_the_judge_runs_only_when_the_app_has_been_idle():
    q, store = judge(FakeModel(reply=VERDICT), busy=lambda: True)
    q.offer(job(flagged=True))
    assert q.run_once() is False and store.findings == []
    q2, store2 = judge(FakeModel(reply=VERDICT), idle=lambda: 10.0)  # idle only 10 s
    q2.offer(job(flagged=True))
    assert q2.run_once() is False and store2.findings == []


def test_a_verdict_becomes_judge_findings_without_any_text():
    q, store = judge(FakeModel(reply=VERDICT))
    q.offer(job(flagged=True))
    assert q.run_once() is True
    found = {(f.source, f.category, f.rule) for f in store.findings}
    assert ("judge", "hallucination", "judge_ungrounded_claim") in found
    assert ("judge", "deviation", "timeline") in found
    assert ("judge", "forgetting", "judge_forgot_context") in found
    for f in store.findings:
        assert "fused" not in f.detail and "Monday" not in f.detail and f.turn_id == 1
    assert q.pending == []


def test_the_judge_is_measured_as_its_own_role_and_is_never_judged_itself():
    q, store = judge(FakeModel(reply=VERDICT))
    q.offer(job(flagged=True))
    q.run_once()
    assert [t.role for t in store.turns] == ["judge"]


def test_an_unreadable_verdict_is_retried_once_then_dropped():
    model = FakeModel(reply="I think the reply is mostly fine.")
    q, store = judge(model)
    q.offer(job(flagged=True))
    assert q.run_once() is True
    assert store.findings == [] and q.pending == []
    assert len(model.conversations[-1].received) == 2  # the question and one retry


def test_a_deviation_outside_the_known_rules_is_kept_as_other():
    model = FakeModel(reply=json.dumps({"hallucinations": [], "deviations": [{"rule": "rude tone"}], "forgotten": [], "confidence": 0.4}))
    q, store = judge(model)
    q.offer(job(flagged=True))
    q.run_once()
    assert [(f.rule, f.severity) for f in store.findings] == [("judge_other", "low")]


def test_the_queue_keeps_only_the_newest_jobs():
    q, _ = judge(FakeModel(reply=VERDICT))
    q.max_pending = 3
    for i in range(1, 7):
        q.offer(job(i, flagged=True))
    assert [j.turn_id for j in q.pending] == [4, 5, 6]


def test_the_monitor_hands_finished_turns_to_the_judge():
    store = MemoryMonitorStore()
    monitor = Monitor(store, background=False)
    q = JudgeQueue(MonitoredTextModel(FakeModel(reply=VERDICT), monitor), monitor, store, busy=lambda: False,
                   idle_seconds=lambda: 999.0, sample_every=1)
    monitor.judge = q
    model = MonitoredTextModel(FakeModel(reply="The X-ray shows healing."), monitor)
    conv = model.start("rules")
    with monitor.turn("consultant", message="how is my bone?", grounding="Operated side: right"):
        "".join(conv.stream("how is my bone?"))
    assert [j.role for j in q.pending] == ["consultant"] and q.pending[0].flagged
