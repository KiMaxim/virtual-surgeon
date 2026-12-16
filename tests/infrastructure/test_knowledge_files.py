"""The shipped medical knowledge: general rules for everyone, one pack per surgery, no patient's data."""

import pytest

from virtual_surgeon.application.knowledge import assemble_medical_doc
from virtual_surgeon.application.prompts.consultant import chat_view_of_doc
from virtual_surgeon.config import Settings
from virtual_surgeon.infrastructure.knowledge.files import FileKnowledgeBase

KB = FileKnowledgeBase()


@pytest.mark.parametrize("personal", ["75 mg", "judo", "December 6", "1.5 weeks", "both forearm bones: the radius"])
def test_the_core_rules_hold_no_patients_personal_details(personal):
    assert personal not in KB.core()


def test_every_pack_parses_and_ids_are_unique():
    packs = KB.packs()
    assert "forearm-orif" in [p.id for p in packs]
    assert len({p.id for p in packs}) == len(packs)


@pytest.mark.parametrize("rule", [
    "compartment syndrome",
    "cold, pale, bluish",
    "severe pain on passive movement",
    "dehiscence",
    "pus, spreading redness, fever, or chills",
    "deformity",
    "blood clot",
    "chest pain",
    "saddle",
    "loss of bladder or bowel control",
    "compartment syndrome: emergency",
    "Never interpret an X-ray image",
    "Never invent a program",
    "surgeon's individual instructions always take priority",
    "crisis line",
])
def test_every_safety_rule_reaches_a_forearm_patients_prompt(rule):
    doc = assemble_medical_doc(KB.core(), KB.pack("forearm-orif"), "")
    assert rule in doc


def test_the_chat_rules_turn_stays_well_inside_one_model_turn():
    """A word-count proxy for the real token budget. Since 2026-12-14 the chat is primed in two
    turns (rules, then the patient file), and each turn has its own limit (max_turn_tokens 4,400). Calibrated on the
    real tokenizer 2026-12-14: the rules turn was 1,838 words = 2,385 tokens (1.30 tokens per word). 2,300 words is
    about 3,000 tokens: room for the turn's opening line without nearing the limit. The patient file is trimmed to its
    budget by CareRecord.context_for. The real check is the opt-in test_real_chat_prompt_fits_and_gets_coherent_answers."""
    legacy = Settings().legacy_medical_doc_path
    if not legacy.exists():
        pytest.skip("the original patient's document is local health data, not in every checkout")
    from virtual_surgeon.application.knowledge import history_from_legacy_doc
    from virtual_surgeon.application.prompts.consultant import build_chat_rules

    doc = assemble_medical_doc(KB.core(), KB.pack("forearm-orif"), history_from_legacy_doc(legacy.read_text(encoding="utf-8")))
    words = len(build_chat_rules(doc).split())
    assert words <= 2300, words  # measured 2,234 on 2026-12-15 with "Topics Patients Raise"


def test_the_chat_covers_the_topics_patients_raise():
    rules = chat_view_of_doc(assemble_medical_doc(KB.core(), KB.pack("forearm-orif"), ""))
    for topic in ("Their operation and report", "The wound and scar", "Medicines", "Implants", "Daily life",
                  "Deviations from the surgeon's instructions", "Return to work, sport or training"):
        assert topic in rules, topic
    assert "never readiness or a date" in rules


@pytest.mark.parametrize("heading", ["### What Cannot Be Reliably Determined via Camera", "## Clinical Reasoning Style"])
def test_the_chat_leaves_out_sections_it_gets_another_way(heading):
    """Measured 2026-12-14: with them the chat's fixed instructions were 4,188 tokens, over the 4,100 budget.
    Camera limits reach the chat with every photo note (CANNOT_ASSESS); the chat rules set the answer format."""
    doc = assemble_medical_doc(KB.core(), KB.pack("forearm-orif"), "")
    assert heading in doc  # still in the knowledge (the observer and other roles read it)
    assert heading not in chat_view_of_doc(doc)
