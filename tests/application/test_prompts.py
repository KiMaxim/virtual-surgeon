from datetime import date, datetime
from types import SimpleNamespace

from virtual_surgeon.application.prompts import doc_sections
from virtual_surgeon.application.prompts.consultant import build_system_prompt
from virtual_surgeon.application.prompts.summary import build_summary_prompt

DOC = """# Medical Context
# Part 1. Patient History and Current Situation
Both forearm bones fractured.
# Part 2. Master Prompt for the Virtual Assistant
## Red Flags — Immediate Escalation
- pus
# Part 3. First-Launch Onboarding Scenario
"I will help you track your arm's recovery after surgery"
# Part 4. Post-Camera Inspection Response Template
**What I see:**
# Part 5. Important Unknowns to Fill In
- Exact surgery date: **unknown**.
"""


def measurement(day, angle, deficit):
    return SimpleNamespace(measured_at=datetime(2026, 12, day, 9, 0), angle_deg=angle, deficit_deg=deficit)


def summary(day, text):
    return SimpleNamespace(started_at=datetime(2026, 12, day, 20, 0), summary=text)


def build(**kw):
    args = dict(medical_doc=DOC, operated_side="right", measurements=[], summaries=[], today=date(2026, 12, 15))
    args.update(kw)
    return build_system_prompt(**args)


def test_includes_medical_rules_and_history():
    p = build()
    assert "Both forearm bones fractured" in p
    assert "Red Flags" in p


def test_drops_the_first_launch_script():
    assert "I will help you track your arm's recovery" not in build()


def test_states_today_and_operated_side():
    p = build()
    assert "2026-12-15" in p
    assert "right" in p


def test_unknown_side_is_marked_unknown():
    assert "Operated side: unknown" in build(operated_side=None)


def test_measurements_are_listed_as_camera_observed():
    p = build(measurements=[measurement(12, 155.0, 25.0), measurement(14, 158.0, 22.0)])
    assert "2026-12-12" in p and "25.0" in p and "22.0" in p
    assert "cv_observed" in p


def test_no_measurements_says_so():
    assert "No elbow measurements saved yet" in build()


def test_earlier_conversations_are_labelled_patient_reported():
    p = build(summaries=[summary(13, "Burning on dorsal thumb unchanged; slept badly.")])
    assert "Burning on dorsal thumb unchanged" in p
    assert "2026-12-13" in p
    assert "patient_reported" in p


def test_chat_rules_ask_for_short_plain_replies():
    p = build().lower()
    assert "one question at a time" in p


def test_summary_prompt_contains_the_transcript_and_forbids_advice():
    msgs = [SimpleNamespace(role="user", content="My thumb burns"),
            SimpleNamespace(role="assistant", content="When did it start?"),
            SimpleNamespace(role="safety", content="fixed safety text")]
    p = build_summary_prompt(msgs)
    assert "Patient: My thumb burns" in p
    assert "Assistant: When did it start?" in p
    assert "fixed safety text" not in p
    assert "do not add advice" in p.lower()


def test_chat_rules_forbid_unfounded_reassurance():
    assert 'Do not call a symptom "common"' in build()


def test_chat_rules_link_low_mood_to_lyrica():
    assert "Lyrica (pregabalin) can affect mood" in build()


def test_summary_prompt_asks_for_plain_text():
    assert "no markdown" in build_summary_prompt([]).lower()


def test_summary_prompt_excludes_facts_only_the_assistant_said():
    assert "never copy a fact that appears only in an Assistant line" in build_summary_prompt([])


FULL_DOC_HEADINGS = """# Medical Context and Master Prompt
> **Document Purpose:** pass to three chats
# Part 1. Patient History and Current Situation
## 2. Nerve Sensations and Sensitivity
burning dorsal thumb
# Part 2. Master Prompt for the Virtual Assistant
## How to Use the Camera
When the patient turns on the camera
### Before Visual Inspection
show the entire arm
### What Cannot Be Reliably Determined via Camera
bone union cannot be judged
### Standard Observation Viewpoints
palmar side
## Red Flags — Immediate Escalation
pus
## History and Longitudinal Tracking
maintain timeline
## Voice Mode and ElevenLabs
short sentences
## Emotional Wellbeing and Mental Health
listen first
# Part 3. First-Launch Onboarding Scenario
intro script
# Part 4. Post-Camera Inspection Response Template
What I see
# Part 5. Important Unknowns to Fill In
surgery date unknown
# Core Principle
separate observed from assumed
"""


def test_chat_keeps_the_sections_a_chat_needs():
    p = build(medical_doc=FULL_DOC_HEADINGS)
    for kept in ("burning dorsal thumb", "pus", "listen first", "separate observed from assumed"):
        assert kept in p


def test_chat_drops_camera_voice_and_onboarding_sections():
    p = build(medical_doc=FULL_DOC_HEADINGS)
    for dropped in ("pass to three chats", "When the patient turns on the camera", "show the entire arm",
                    "palmar side", "maintain timeline", "short sentences", "intro script", "What I see",
                    "surgery date unknown",
                    # Since 2026-12-14 (budget): camera limits arrive with every photo note instead.
                    "bone union cannot be judged"):
        assert dropped not in p


def test_chat_rules_forbid_guessing_weeks_since_surgery():
    # MedGemma got the date arithmetic wrong ("about 6 weeks" when it was ~2.5): only the app's number may be used.
    rules = build().lower()
    assert "never work out dates" in rules
    assert "never say how long ago the surgery was" in rules


def _file(**kw):
    from virtual_surgeon.application.prompts.consultant import build_patient_file

    args = dict(medical_doc=DOC, operated_side="right", measurements=[], summaries=[], today=date(2026, 12, 15))
    args.update(kw)
    return build_patient_file(**args)


def test_the_patients_own_details_come_with_the_apps_date_arithmetic():
    from virtual_surgeon.domain.profile import PatientDetails

    details = PatientDetails("Alex", date(2005, 4, 2), "Portugal", date(2026, 11, 20), "judo, competitive")
    f = _file(details=details)
    assert "About the patient (source: patient_reported" in f
    assert "- Age: 21 (computed by the app)" in f
    assert "today is day 25 after surgery (computed by the app)" in f
    assert "Main sport or activity: judo, competitive" in f


def test_no_details_no_about_section():
    from virtual_surgeon.domain.profile import PatientDetails

    assert "About the patient" not in _file(details=PatientDetails())


def test_confirmed_report_facts_are_listed_with_their_source():
    from virtual_surgeon.domain.facts import Source
    from virtual_surgeon.domain.report_facts import FactKind, FactStatus, ReportFact

    fact = ReportFact(1, 1, 3, FactKind.IMPLANT, "Two plates: radius and ulna", FactStatus.CONFIRMED,
                      Source.CONFIRMED_BY_DOC, datetime(2026, 12, 15))
    f = _file(facts=[fact])
    assert "From the patient's reports" in f
    assert "- implant: Two plates: radius and ulna (source: confirmed_by_doc)" in f


def test_doc_sections_only_keeps_the_named_sections_in_order():
    doc = "intro\n# A\na text\n## B\nb text\n# C\nc text\n"
    assert doc_sections.only(doc, ["# C", "## B"]) == "## B\nb text\n# C\nc text"


def test_doc_sections_without_drops_the_named_sections():
    doc = "# A\na text\n## B\nb text\n# C\nc text\n"
    assert doc_sections.without(doc, ["## B"]) == "# A\na text\n# C\nc text"


def test_earlier_in_chat_summary_is_labelled_and_included():
    p = build_system_prompt(DOC, "right", [], [], date(2026, 12, 15), earlier_in_chat="Thumb burns, same as yesterday.")
    assert "## Earlier in this conversation (source: patient_reported" in p
    from virtual_surgeon.application.prompts.consultant import FILE_FOOTER

    assert p.rstrip().endswith("Thumb burns, same as yesterday.\n\n" + FILE_FOOTER)  # last in the patient file


def test_no_earlier_in_chat_section_by_default():
    assert "Earlier in this conversation" not in build_system_prompt(DOC, "right", [], [], date(2026, 12, 15))


def test_record_prompts_use_the_docs_record_rules_and_the_chat_view_leaves_them_out():
    from datetime import date, datetime

    from virtual_surgeon.application.prompts.consultant import chat_view_of_doc
    from virtual_surgeon.application.prompts.records import build_document_prompt, build_questions_prompt
    from virtual_surgeon.domain.medical_records import MedicalRecord, RecordKind

    doc = (
        "# Part 1\n## 1. Primary Injury and Surgery\n- both bones\n## 2. Nerve Sensations\n- burning\n"
        "# Part 2\n## Medical Documents and X-ray Images\n- Never interpret an X-ray image\n"
        "## Treatment and Recommendation Rules\n- no dosing\n## Red Flags\n- pus\n"
        "# Part 5. Important Unknowns\n- Exact surgery date: unknown\n"
    )
    rec = MedicalRecord(1, 1, RecordKind.DOCUMENT, None, datetime(2026, 12, 13), date(2026, 12, 2), "Report text", True, "", None)

    system, message = build_document_prompt(doc, rec)
    assert "Never interpret an X-ray image" in system and "both bones" in system and "no dosing" in system
    assert "burning" not in system and "pus" not in system and "Exact surgery date" not in system
    assert "Report text" in message and "2026-12-02" in message

    q_system, q_message = build_questions_prompt(doc, MedicalRecord(2, 1, RecordKind.XRAY, None, datetime(2026, 12, 13), None, "", False, "", None))
    assert "Exact surgery date: unknown" in q_system  # open points to ask about
    assert "date not given" in q_message and "none yet" in q_message

    assert "Never interpret an X-ray image" not in chat_view_of_doc(doc)
