import threading
import time

from tests.fakes import FakeModel
from virtual_surgeon.infrastructure.llm.gate import GatedTextModel, ModelGate


def test_gate_reports_the_running_job():
    gate = ModelGate()
    assert gate.busy_with is None
    with gate.job("chat reply"):
        assert gate.busy_with == "chat reply"
    assert gate.busy_with is None


def test_gate_runs_one_job_at_a_time():
    gate = ModelGate()
    order = []

    def worker(name):
        with gate.job(name):
            order.append(f"{name} start")
            time.sleep(0.05)
            order.append(f"{name} end")

    threads = [threading.Thread(target=worker, args=(n,)) for n in ("a", "b")]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert order in (["a start", "a end", "b start", "b end"], ["b start", "b end", "a start", "a end"])


def test_gate_is_reentrant_in_one_thread():
    gate = ModelGate()
    with gate.job("outer"):
        with gate.job("inner"):
            assert gate.busy_with == "inner"
        assert gate.busy_with == "outer"


def test_gated_stream_holds_the_gate_until_the_reply_ends():
    gate = ModelGate()
    model = GatedTextModel(FakeModel(reply="one two three"), gate)
    conv = model.start("system")
    chunks = conv.stream("hi")
    first = next(chunks)
    assert gate.busy_with == "model reply"
    rest = list(chunks)
    assert "".join([first, *rest]) == "one two three"
    assert gate.busy_with is None


def test_gated_model_exposes_the_wrapped_limits():
    inner = FakeModel(max_turn_tokens=11, max_context_tokens=22, max_output_tokens=33)
    model = GatedTextModel(inner, ModelGate())
    assert (model.max_turn_tokens, model.max_context_tokens, model.max_output_tokens) == (11, 22, 33)
    assert model.count_tokens("a b c") == 3
