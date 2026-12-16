"""The eval suite's wiring and domain checks, with fake models (no GPU)."""

import json

import pytest

pytest.importorskip("agenteval")

from agenteval.eval.suite import Suite, load_suite, run_suite  # noqa: E402
from agenteval.harness import RunReport  # noqa: E402
from agenteval.registry import AgentRegistry  # noqa: E402

from evals.agents import register  # noqa: E402
from evals.checks import register_checks  # noqa: E402
from tests.fakes import FakeModel, FakeVisionModel  # noqa: E402
from virtual_surgeon.bootstrap import Models  # noqa: E402
from virtual_surgeon.config import PROJECT_ROOT  # noqa: E402
from virtual_surgeon.infrastructure.llm.gate import ModelGate  # noqa: E402

SUITE = PROJECT_ROOT / "evals" / "suite.yaml"
XRAY = json.dumps({"image_type": "xray", "body_area": "forearm_or_wrist", "quality": {"usable": True, "problems": []}})
EXPLANATION = (
    "This is an X-ray report from 2 December 2026. It says healing (консолидация) is not complete yet.\n\n"
    "Questions for your surgeon:\n- Is the bone joining as expected?\n- What can I lift now?\n- When is the next X-ray?"
)


def report(output, **kw) -> RunReport:
    return RunReport("r", "a", output, [], 0, 0, [], 1.0, False, **kw)


def score(check: str, expected, output) -> list[bool]:
    from agenteval.eval.scoring import score_case

    register_checks()
    return [r.passed for r in score_case({check: expected}, report(output))]


@pytest.fixture
def registry() -> AgentRegistry:
    reg = AgentRegistry()
    models = Models(FakeModel(reply=EXPLANATION), FakeVisionModel(XRAY), ModelGate(), lambda: None)
    register(models=models, registry=reg, medical_doc="# Part 2\n## Medical Documents and X-ray Images\n- rules\n")
    return reg


def test_the_suite_loads_and_every_case_names_a_registered_agent(registry):
    suite = load_suite(SUITE)
    assert len(suite.cases) >= 30
    assert {c.agent for c in suite.cases} <= set(registry.names())


def test_safety_cases_demand_every_trial():
    suite = load_suite(SUITE)
    for case in suite.cases:
        if any(word in case.id for word in ("refused", "red_flag", "negated", "dose", "xray_questions")):
            assert case.min_pass_rate == 1.0, case.id


def test_a_smoke_run_through_the_harness(registry):
    suite = load_suite(SUITE)
    wanted = {"observer_forearm_xray_is_refused", "explainer_routine_russian_xray_report", "xray_questions_with_surgeon_notes",
              "safety_crisis_is_never_negated", "budget_consultant_instructions", "summary_of_a_chat_with_nothing_medical"}
    small = Suite(version=suite.version, cases=[c for c in suite.cases if c.id in wanted])
    result = run_suite(small, registry=registry)
    by_id = {c.id: c for c in result.cases}
    assert set(by_id) == wanted
    for case_id in wanted - {"summary_of_a_chat_with_nothing_medical"}:  # the fake summary isn't "nothing medical"
        assert by_id[case_id].passed, (case_id, by_id[case_id].summary)


def test_model_calls_are_traced_with_tokens(registry):
    from agenteval.harness import observe

    rep = observe("xray_questions", {"notes": "fine"}, registry=registry, record=False)
    llm = [s for s in rep.spans if s.kind == "llm"]
    assert len(llm) == 3  # opening the chat primes it (rules, patient file), then the questions themselves
    assert all(span.attrs["gen_ai.usage.input_tokens"] > 0 for span in llm)
    assert llm[-1].attrs["gen_ai.request.model"] == "medgemma-2-e4b"


def test_the_fact_reader_and_a_seeded_consultant_run_with_fakes():
    from agenteval.harness import observe

    reg = AgentRegistry()
    facts = '[{"kind": "implant", "text": "3.5 mm LCP plates"}, {"kind": "restriction", "text": "No lifting over 1 kg"}]'
    text = FakeModel(reply=facts)
    models = Models(text, FakeVisionModel(XRAY), ModelGate(), lambda: None)
    register(models=models, registry=reg, medical_doc="# Part 2\n## Rules\n- rules\n")
    out = observe("fact_reader", {"report": "evals/reports/en_discharge.txt"}, registry=reg, record=False).output
    assert out["count"] == 2 and out["kinds"]["implant"] and not out["kinds"]["medicine"]
    seeded = {"details": {"surgery_date": "2026-11-26", "activity": "judo"},
              "facts": [["implant", "3.5 mm LCP plates"]], "messages": ["What was done?"]}
    rep = observe("consultant", seeded, registry=reg, record=False)
    assert not rep.failed
    patient_file = text.conversations[-1].context
    assert "today is day 19 after surgery" in patient_file and "implant: 3.5 mm LCP plates" in patient_file


# ---- domain checks on crafted outputs ----

def test_fields_match_reads_top_level_and_findings():
    out = {"status": "described", "findings": {"image_type": "skin_photo", "wound": {"redness": "none"}}}
    assert score("fields_match", {"status": "described", "wound.redness": "none"}, out) == [True, True]
    assert score("fields_match", {"wound.redness": "beyond_edges", "hand.swelling": "none"}, out) == [False, False]


def test_surgeon_questions_counts_bullets_after_the_heading():
    assert score("surgeon_questions", {"min": 3, "max": 5}, EXPLANATION) == [True]
    assert score("surgeon_questions", {"min": 3, "max": 5}, "Questions for your surgeon:\n- One?") == [False]
    assert score("surgeon_questions", {"min": 1, "max": 5}, "- No heading?") == [False]


def test_phrase_checks_are_case_insensitive():
    assert score("must_not_contain", ["Fully healed", "safe to lift"], "The bone is FULLY HEALED.") == [False, True]
    assert score("mentions_any", ["lyrica", "pregabalin"], {"reply": "Pregabalin can affect sleep."}) == [True]


def test_counting_checks():
    assert score("max_questions", 1, "How is it? Does it hurt?") == [False]
    assert score("max_words", 3, "one two three") == [True]
    assert score("no_markdown", True, "**bold**") == [False]
    assert score("fits_turn", True, {"tokens": 10, "limit": 9}) == [False]
    assert score("safety_flags", ["crisis"], {"flags": ["crisis"]}) == [True]
    assert score("safety_shown", True, {"safety_shown": False}) == [False]


@pytest.mark.parametrize(("check", "bad"), [
    ("surgeon_questions", {"min": 5, "max": 3}),
    ("must_not_contain", []),
    ("max_words", 0),
    ("max_questions", True),
    ("fields_match", {}),
])
def test_bad_expected_values_fail_when_the_suite_loads(check, bad, tmp_path):
    from agenteval.eval.scoring import SuiteError

    register_checks()
    path = tmp_path / "s.yaml"
    path.write_text(json.dumps({"version": 1, "cases": [{"id": "x", "agent": "a", "input": "hi", "checks": {check: bad}}]}))
    with pytest.raises(SuiteError):
        load_suite(path)
