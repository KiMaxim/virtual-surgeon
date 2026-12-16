from datetime import datetime

import pytest


@pytest.fixture
def patient_id(repos):
    return repos.patients.get_or_create().id


def test_messages_are_kept_in_order(repos, patient_id):
    chat = repos.chats.start(patient_id)
    repos.chats.add_message(chat.id, "user", "The burning is the same")
    repos.chats.add_message(chat.id, "assistant", "Thanks for telling me")
    assert [(m.role, m.content) for m in repos.chats.messages(chat.id)] == [
        ("user", "The burning is the same"),
        ("assistant", "Thanks for telling me"),
    ]


def test_safety_flags_are_recorded(repos, patient_id):
    chat = repos.chats.start(patient_id)
    repos.chats.add_message(chat.id, "user", "there is pus", safety_flags=["arm_urgent"])
    assert repos.chats.messages(chat.id)[0].safety_flags == "arm_urgent"


def test_invalid_role_is_rejected(repos, patient_id):
    chat = repos.chats.start(patient_id)
    with pytest.raises(ValueError):
        repos.chats.add_message(chat.id, "system", "x")


def test_unsummarized_chats_skip_empty_and_summarized_and_current(repos, patient_id):
    empty = repos.chats.start(patient_id)
    done = repos.chats.start(patient_id)
    repos.chats.add_message(done.id, "user", "hi")
    repos.chats.set_summary(done.id, "said hi")
    pending = repos.chats.start(patient_id)
    repos.chats.add_message(pending.id, "user", "elbow tight")
    current = repos.chats.start(patient_id)
    repos.chats.add_message(current.id, "user", "now")

    ids = [c.id for c in repos.chats.unsummarized(patient_id, exclude_chat_id=current.id)]

    assert ids == [pending.id]
    assert empty.id not in ids


def test_recent_summaries_are_oldest_first_and_limited(repos, patient_id):
    for day in (10, 11, 12, 13):
        chat = repos.chats.start(patient_id, started_at=datetime(2026, 12, day))
        repos.chats.add_message(chat.id, "user", "x")
        repos.chats.set_summary(chat.id, f"day {day}")

    summaries = repos.chats.recent_summaries(patient_id, limit=3)

    assert [s.summary for s in summaries] == ["day 11", "day 12", "day 13"]
