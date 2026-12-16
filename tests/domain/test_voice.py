import pytest

from virtual_surgeon.domain.voice.sanitize import MAX_WORDS, speakable


def test_markdown_and_headings_are_never_spoken():
    out = speakable("## What this means\n**Healing** is not *complete* yet. See `notes`.")
    assert out == ["What this means.", "Healing is not complete yet.", "See notes."]


def test_each_bullet_becomes_its_own_sentence():
    out = speakable("Questions for your surgeon:\n- Is the bone joining?\n- When is the next X-ray\n1. What can I lift")
    assert out == ["Questions for your surgeon.", "Is the bone joining?", "When is the next X-ray.", "What can I lift."]


@pytest.mark.parametrize(("text", "spoken"), [
    ("You are 18° short of straight.", "You are 18 degrees short of straight."),
    ("Rate your pain 0–10.", "Rate your pain 0 to 10."),
    ("Pain was 6/10 today.", "Pain was 6 out of 10 today."),
    ("Do it 3x a day, e.g. after meals.", "Do it 3 times a day, for example after meals."),
    ("Swelling ~50% less & softer.", "Swelling about 50 percent less and softer."),
])
def test_symbols_are_said_as_words(text, spoken):
    assert speakable(text) == [spoken]


def test_links_and_bracketed_app_notes_are_dropped():
    out = speakable("[Camera observation 14:05: closed scar] Read more at https://example.org/page today.")
    assert out == ["Read more today."]


def test_long_sentences_are_split_into_short_ones():
    long = ("When you bend the elbow you should keep the shoulder relaxed and still, "
            "and you should stop if the pain rises by two points or more over where you started today")
    out = speakable(long)
    assert len(out) >= 2
    assert all(len(s.split()) <= MAX_WORDS for s in out)
    assert " ".join(out).replace(".", "").replace(",", "").split() == long.replace(",", "").split()


def test_empty_and_whitespace_give_nothing():
    assert speakable("") == []
    assert speakable("  \n- \n**  **") == []


def test_questions_and_exclamations_keep_their_punctuation():
    assert speakable("Does it hurt? Good work!") == ["Does it hurt?", "Good work!"]


def test_dates_are_not_read_as_ranges():
    assert speakable("Your report from 2026-12-02 says 20-30 degrees.") == ["Your report from 2026-12-02 says 20 to 30 degrees."]


def test_markup_left_in_the_middle_of_a_line_is_not_spoken():
    spoken = speakable("**Rest** your arm. # Plan\n- ice it, `then` rest")
    assert spoken == ["Rest your arm.", "Plan.", "ice it, then rest."]
    assert not any(ch in s for s in spoken for ch in "*#`")
