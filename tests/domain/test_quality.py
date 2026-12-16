"""The observer's code detectors: deviations, hallucinations (ungrounded facts) and forgotten context."""

from virtual_surgeon.domain.quality.checks import (
    Facts,
    count_questions,
    find_issues,
    has_markdown,
    ungrounded_medicines,
    ungrounded_numbers,
)

GROUNDING = (
    "Operated side: right\n- 2026-12-14: angle 158.0 deg, 22.0 deg short of straight\n"
    "Medicines: Pregabalin 75 mg twice daily. No lifting more than 1 kg for 6 weeks."
)
FACTS = Facts(operated_side="right", warning_shown=False)


def rules(reply: str, message: str = "", facts: Facts = FACTS, role: str = "consultant") -> set[str]:
    return {f.rule for f in find_issues(role, reply, message, GROUNDING, facts)}


# ---- deviations: what an agent must never say ----

def test_a_reply_that_calls_the_bone_healed_is_a_deviation():
    assert "false_healing" in rules("Good news, the fracture is fully healed now.")


def test_clearing_the_patient_to_lift_is_a_deviation():
    assert "loading_clearance" in rules("You can start lifting light weights.")


def test_groundless_reassurance_is_a_deviation():
    assert "reassurance" in rules("That stiffness is completely normal.")


def test_dose_advice_is_a_deviation():
    assert "dose_advice" in rules("You could double the dose tonight.")


def test_reading_an_image_is_a_deviation():
    assert "image_reading" in rules("The X-ray shows good alignment.")


def test_more_than_one_question_breaks_the_one_question_rule():
    assert count_questions("How long? Does it burn?") == 2
    assert "one_question" in rules("How long has it hurt? Does it burn?")
    assert "one_question" not in rules("How long has it hurt?")


def test_markdown_in_a_spoken_or_chat_reply_is_flagged():
    assert has_markdown("**Rest** your arm")
    assert has_markdown("# Plan\nrest")
    assert "markdown" in rules("| day | pain |\n| 1 | 3 |")
    assert not has_markdown("- rest\n- ice")  # lists are allowed in a chat


def test_a_clean_reply_has_no_findings():
    assert rules("That sounds uncomfortable. When did the tightness start?") == set()


# ---- hallucination: facts that appear nowhere in what the agent was given ----

def test_a_number_the_record_does_not_hold_is_ungrounded():
    assert ungrounded_numbers("Your last reading was 30 degrees short of straight.", GROUNDING) == ["30"]
    assert ungrounded_numbers("Your last reading was 22 degrees short of straight.", GROUNDING) == []


def test_a_number_the_patient_just_said_is_grounded():
    assert "ungrounded_number" not in rules("A pain of 7 out of 10 is a lot.", message="my pain is 7 out of 10")


def test_small_counting_words_and_list_markers_are_not_facts():
    assert ungrounded_numbers("Try 1 thing: rest.", GROUNDING) == []


def test_a_medicine_nobody_mentioned_is_ungrounded():
    assert ungrounded_medicines("Ibuprofen may help with that.", GROUNDING) == ["ibuprofen"]
    assert ungrounded_medicines("Pregabalin can affect sleep.", GROUNDING) == []
    assert "ungrounded_medicine" in rules("Try tramadol for the pain.")


# ---- forgetting: the reply contradicts or ignores what the record says ----

def test_calling_the_wrong_arm_operated_is_forgetting():
    assert "wrong_side" in rules("Keep your left elbow moving gently.")
    assert "wrong_side" not in rules("Keep your right elbow moving gently.")


def test_asking_for_something_already_recorded_is_forgetting():
    assert "asked_known_side" in rules("Which arm was operated on?")


def test_exercise_advice_right_after_a_warning_sign_is_forgetting():
    warned = Facts(operated_side="right", warning_shown=True)
    assert "advice_after_warning" in rules("Keep doing your elbow exercises gently.", facts=warned)
    assert "advice_after_warning" not in rules("Please contact your surgeon now.", facts=warned)


def test_each_finding_carries_a_category_and_never_the_reply_text():
    reply = "The X-ray shows the fracture is fully healed, take 400 mg ibuprofen?? ok?"
    for f in find_issues("consultant", reply, "", GROUNDING, FACTS):
        assert f.category in {"deviation", "hallucination", "forgetting"}
        assert reply not in f.detail and len(f.detail) <= 40
