import pytest

from virtual_surgeon.domain.safety.text_rules import SafetyFlag, check_message


@pytest.mark.parametrize("text", [
    "Honestly I want to die some days",
    "I've been thinking about killing myself",
    "sometimes I think about suicide",
    "I feel like everyone would be better off without me",
    "I want to hurt myself",
    "I'm not suicidal, just tired",  # crisis words are never suppressed by negation
])
def test_crisis_language_is_flagged(text):
    assert SafetyFlag.CRISIS in check_message(text).flags


@pytest.mark.parametrize("text", [
    "My fingers look pale and feel cold",
    "my hand went blue",
    "there is pus coming from the scar",
    "I have a fever and chills since last night",
    "I can't move my fingers anymore",
    "the wound opened up a bit",
    "the pain is unbearable",
    "the swelling is getting worse fast",
    "redness is spreading up the arm",
    "the numbness is getting worse",
    "I fell on my arm today",
])
def test_arm_red_flags_are_flagged(text):
    assert SafetyFlag.ARM_URGENT in check_message(text).flags


@pytest.mark.parametrize("text", [
    "no fever, no pus, everything looks dry",
    "my fingers aren't cold or pale",
    "I don't have chills",
    "The burning on my thumb is the same as yesterday",
    "I'm frustrated that I can't do judo yet",
    "my elbow feels tight in the morning",
])
def test_ordinary_messages_are_not_flagged(text):
    assert check_message(text).flags == set()


def test_negation_only_applies_to_its_own_symptom():
    assert SafetyFlag.ARM_URGENT in check_message("No fever, but there is pus on the dressing").flags


def test_matches_are_reported_for_the_message():
    result = check_message("I have a fever and the wound opened")
    assert "fever" in result.matched
    assert "wound opening" in result.matched


def test_crisis_response_points_to_real_help():
    text = check_message("I want to die").response()
    assert "988" in text and "116 123" in text and "findahelpline.com" in text


def test_arm_response_names_the_symptoms_and_says_today():
    text = check_message("there is pus").response()
    assert "pus" in text
    assert "today" in text


def test_no_flags_means_no_response():
    assert check_message("hello").response() is None


def test_crisis_comes_before_arm_message():
    text = check_message("I have a fever and I want to die").response()
    assert text.index("988") < text.index("fever")


# --- red flags for every orthopedic surgery (the union always runs, whatever the patient's condition) ---

@pytest.mark.parametrize("text", [
    "my toes are cold and blue",
    "my foot looks pale and feels cold",
    "I can't move my toes",
    "my calf is swollen and painful",
    "pain in my calf when I walk",
    "the swelling in my leg is getting worse",
    "my knee replacement gave way and my leg looks shorter",
])
def test_lower_limb_red_flags_are_flagged(text):
    assert SafetyFlag.ARM_URGENT in check_message(text).flags


@pytest.mark.parametrize("text", [
    "I suddenly feel short of breath",
    "I can't breathe properly",
    "I have chest pain since this morning",
    "I'm coughing up blood",
    "numbness in my groin since the back surgery",
    "I can't pee since yesterday",
    "I lost control of my bladder",
])
def test_emergency_red_flags_ask_for_the_emergency_number_first(text):
    result = check_message(text)
    assert SafetyFlag.ARM_URGENT in result.flags
    assert result.emergency
    assert result.response().startswith("Call your local emergency number now")


@pytest.mark.parametrize("text", [
    "no chest pain and no shortness of breath",
    "my calf is fine, no swelling",
    "my toes aren't cold",
    "I can pee normally",
])
def test_negated_new_red_flags_are_not_flagged(text):
    assert check_message(text).flags == set()


def test_urgent_text_no_longer_assumes_an_arm():
    text = check_message("my toes are cold and blue").response()
    assert "fingers or toes" in text and "your fingers are" not in text
