import logging
from datetime import date, datetime

import pytest

from tests.fakes import FakeModel
from virtual_surgeon.application.consultant import ChatService, ErrorEvent, NoteEvent, ReplyChunk, SafetyEvent

DOC = "# Part 2. Master Prompt\n## Red Flags\n- pus\n"


@pytest.fixture
def repos(repos):
    """The shared throwaway repositories, with the right arm recorded as operated."""
    repos.patients.set_operated_side(repos.patients.get_or_create().id, "right")
    return repos


def service(repos, model) -> ChatService:
    return ChatService(
        repos.patients, repos.measurements, repos.chats, repos.observations, repos.records, model, medical_doc=DOC,
        today=lambda: date(2026, 12, 15),
    )


def collect(events) -> list:
    return list(events)


def test_reply_is_streamed_and_saved(repos):
    chat = service(repos, FakeModel())
    chat.open()
    events = collect(chat.send("My thumb burns"))

    assert "".join(e.text for e in events if isinstance(e, ReplyChunk)) == "I hear you. How long has it burned?"
    saved = repos.chats.messages(chat.chat_id)
    assert [m.role for m in saved] == ["user", "assistant"]
    assert saved[1].content == "I hear you. How long has it burned?"


def test_safety_message_comes_first_and_model_is_told(repos):
    model = FakeModel()
    chat = service(repos, model)
    chat.open()
    events = collect(chat.send("there is pus on the scar"))

    assert isinstance(events[0], SafetyEvent)
    assert "today" in events[0].text
    assert model.conversations[-1].received[-1].startswith("[Safety net already shown to the patient:")
    roles = [m.role for m in repos.chats.messages(chat.chat_id)]
    assert roles == ["user", "safety", "assistant"]
    assert repos.chats.messages(chat.chat_id)[0].safety_flags == "arm_urgent"


def test_safety_message_is_shown_even_if_model_fails(repos):
    chat = service(repos, FakeModel(fail=True))
    chat.open()
    events = collect(chat.send("I want to die"))

    assert isinstance(events[0], SafetyEvent)
    assert "988" in events[0].text
    assert isinstance(events[-1], ErrorEvent)


def test_model_failure_keeps_the_patient_message(repos):
    chat = service(repos, FakeModel(fail=True))
    chat.open()
    collect(chat.send("elbow tight today"))
    assert [m.content for m in repos.chats.messages(chat.chat_id)] == ["elbow tight today"]


def test_the_chat_context_includes_measurements_and_past_summaries(repos):
    pid = repos.patients.get_or_create().id
    repos.measurements.add(pid, "operated", "right", 156.0, 180.0, measured_at=datetime(2026, 12, 14))
    old = repos.chats.start(pid, started_at=datetime(2026, 12, 13))
    repos.chats.add_message(old.id, "user", "x")
    repos.chats.set_summary(old.id, "Burning on thumb unchanged.")

    model = FakeModel()
    service(repos, model).open()

    prompt = model.conversations[-1].context
    assert "24.0 deg short of straight" in prompt
    assert "Burning on thumb unchanged." in prompt


def test_open_summarises_chats_left_without_summary(repos):
    pid = repos.patients.get_or_create().id
    old = repos.chats.start(pid, started_at=datetime(2026, 12, 13))
    repos.chats.add_message(old.id, "user", "slept badly, thumb burns")

    model = FakeModel(reply="Slept badly. Thumb burning.")
    service(repos, model).open()

    assert [s.summary for s in repos.chats.recent_summaries(pid)] == ["Slept badly. Thumb burning."]
    assert "Slept badly. Thumb burning." in model.conversations[-1].context


def test_close_summarises_the_current_chat(repos):
    model = FakeModel(reply="Thumb burning, same as before.")
    chat = service(repos, model)
    chat.open()
    collect(chat.send("thumb burns like before"))

    assert chat.close() == "Thumb burning, same as before."
    assert repos.chats.recent_summaries(repos.patients.get_or_create().id)[-1].summary == "Thumb burning, same as before."


def test_close_without_messages_writes_nothing(repos):
    chat = service(repos, FakeModel())
    chat.open()
    assert chat.close() is None


def test_failed_summary_leaves_chat_for_next_time(repos):
    model = FakeModel()
    chat = service(repos, model)
    chat.open()
    collect(chat.send("thumb burns"))
    model.fail = True

    assert chat.close() is None
    assert [c.id for c in repos.chats.unsummarized(repos.patients.get_or_create().id)] == [chat.chat_id]


def test_live_camera_context_goes_to_model_but_not_into_saved_message(repos):
    model = FakeModel()
    chat = service(repos, model)
    chat.open()
    collect(chat.send("is this angle ok?", live_context="Live camera right now: session best 157.0 deg"))

    sent = model.conversations[-1].received[-1]
    assert sent.startswith("[Live camera right now: session best 157.0 deg]")
    assert sent.endswith("is this angle ok?")
    assert repos.chats.messages(chat.chat_id)[0].content == "is this angle ok?"


def test_safety_note_comes_before_live_context(repos):
    model = FakeModel()
    chat = service(repos, model)
    chat.open()
    collect(chat.send("there is pus", live_context="Live camera right now: x"))
    sent = model.conversations[-1].received[-1]
    assert sent.index("[Safety net") < sent.index("[Live camera")


def test_summary_conversations_are_closed_after_use(repos):
    model = FakeModel()
    chat = service(repos, model)
    chat.open()
    collect(chat.send("thumb burns"))
    chat.close()
    summary_conv = model.conversations[-1]
    assert summary_conv.system_prompt.startswith("You write short, factual recovery-log entries")
    assert summary_conv.closed


def test_reopening_closes_the_previous_chat_conversation(repos):
    model = FakeModel()
    chat = service(repos, model)
    chat.open()
    first = model.conversations[-1]
    chat.close()
    chat.open()
    assert first.closed
    assert not model.conversations[-1].closed


# --- token budget (MedGemma on GPU silently fails on one input turn above ~4800 tokens) ---

def test_oldest_summaries_are_dropped_to_fit_the_budget(repos):
    pid = repos.patients.get_or_create().id
    for day in (10, 11, 12):
        chat = repos.chats.start(pid, started_at=datetime(2026, 12, day))
        repos.chats.add_message(chat.id, "user", "x")
        repos.chats.set_summary(chat.id, f"summary-day-{day} " + "word " * 40)
    model = FakeModel()
    chat = service(repos, model)
    chat.open()
    full = model.count_tokens(model.conversations[-1].received[1])  # the patient-file turn

    model.max_turn_tokens = full - 40  # room for all but one summary
    prompt = chat._fitting_patient_file()
    assert "summary-day-10" not in prompt
    assert "summary-day-11" in prompt and "summary-day-12" in prompt


def test_prompt_that_cannot_fit_fails_loudly(repos):
    with pytest.raises(ValueError, match="too long"):
        service(repos, FakeModel(max_turn_tokens=50)).open()


def test_too_long_message_is_not_sent_to_the_model(repos):
    model = FakeModel()
    chat = service(repos, model)
    chat.open()
    model.max_turn_tokens = 20
    events = collect(chat.send("word " * 50))
    assert isinstance(events[-1], ErrorEvent) and "too long" in events[-1].text
    assert model.conversations[-1].patient_turns == []
    assert repos.chats.messages(chat.chat_id)[0].role == "user"  # the patient's words are still kept


def test_empty_reply_is_reported_and_conversation_restarted(repos):
    model = FakeModel()
    chat = service(repos, model)
    chat.open()
    model.reply = ""
    broken = model.conversations[-1]
    events = collect(chat.send("hello"))
    assert isinstance(events[-1], ErrorEvent) and "empty" in events[-1].text
    assert broken.closed
    assert model.conversations[-1] is not broken
    assert model.conversations[-1].system_prompt == broken.system_prompt


def test_long_chat_transcript_is_trimmed_for_the_summary(repos):
    model = FakeModel(reply="ok")
    chat = service(repos, model)
    chat.open()
    for i in range(30):
        collect(chat.send(f"message-{i} " + "word " * 20))
    model.max_turn_tokens = 400
    chat.close()
    summary_request = model.conversations[-1].received[-1]
    assert model.count_tokens(summary_request) <= 400
    assert "message-29" in summary_request and "message-0 " not in summary_request


# --- whole-chat context guard (MedGemma holds at most max_context_tokens per conversation) ---

def long_message(i: int) -> str:
    return f"message-{i} " + "word " * 30


def model_with_room_for_about_three_exchanges(repos) -> FakeModel:
    probe = FakeModel(reply="ok")
    service(repos, probe).open()
    primed = probe.count_tokens(probe.conversations[-1].context) + 2  # plus the two one-word priming replies
    return FakeModel(reply="ok", summary_reply="Thumb burns.", max_output_tokens=5, max_context_tokens=int((primed + 3 * 37) / 0.85))


def test_long_chat_rolls_over_into_a_fresh_conversation_with_a_summary(repos):
    model = model_with_room_for_about_three_exchanges(repos)
    chat = service(repos, model)
    chat.open()
    first = model.conversations[-1]
    events = [e for i in range(6) for e in collect(chat.send(long_message(i)))]

    notes = [e for e in events if isinstance(e, NoteEvent)]
    assert notes and "summarised the start" in notes[0].text
    assert first.closed
    fresh = [c for c in model.conversations if "Earlier in this conversation" in c.context]
    assert fresh and "Thumb burns." in fresh[0].context
    assert fresh[0].patient_turns[0].startswith("message-")  # the message being sent went to the fresh conversation
    users = [m.content for m in repos.chats.messages(chat.chat_id) if m.role == "user"]
    assert users == [long_message(i) for i in range(6)]  # still one stored chat, nothing lost


def test_roll_over_without_a_summary_says_so(repos):
    model = model_with_room_for_about_three_exchanges(repos)
    model.fail_summaries = True
    chat = service(repos, model)
    chat.open()
    events = [e for i in range(6) for e in collect(chat.send(long_message(i)))]
    notes = [e.text for e in events if isinstance(e, NoteEvent)]
    assert notes and "may not remember the start" in notes[0]
    assert not [e for e in events if isinstance(e, ErrorEvent)]


def test_short_chat_never_rolls_over(repos):
    model = FakeModel(reply="ok")
    chat = service(repos, model)
    chat.open()
    events = [e for i in range(6) for e in collect(chat.send(long_message(i)))]
    assert not [e for e in events if isinstance(e, NoteEvent)]
    assert len(model.conversations) == 1



# --- camera observations handed to the consultant ---

from virtual_surgeon.domain.observation import (  # noqa: E402
    Findings,
    ImageQuality,
    ImageType,
    ObservationStatus,
    WoundFindings,
    describe,
)


def stored_observation(repos, status=ObservationStatus.DESCRIBED, redness="edges_only", safety=None):
    findings = Findings(
        image_type=ImageType.SKIN_PHOTO if status is not ObservationStatus.NOT_SKIN else ImageType.XRAY,
        body_area="forearm_or_wrist",
        quality=ImageQuality(usable=status is not ObservationStatus.UNUSABLE, problems=[] if status is not ObservationStatus.UNUSABLE else ["blurry"]),
        wound=WoundFindings(visible=True, covering="uncovered", redness=redness, discharge="none", edges="closed", swelling="none"),
    ).normalized()
    pid = repos.patients.get_or_create().id
    return repos.observations.add(pid, None, status, findings, describe(status, findings), safety or [])


def test_observation_is_stored_in_the_chat_and_explained(repos):
    model = FakeModel(reply="The scar looks closed. Is it more tender than yesterday?")
    chat = service(repos, model)
    chat.open()
    obs = stored_observation(repos)
    events = collect(chat.discuss_observation(obs))

    assert "".join(e.text for e in events if isinstance(e, ReplyChunk)).startswith("The scar looks closed.")
    msgs = repos.chats.messages(chat.chat_id)
    assert [(m.role, m.observation_id) for m in msgs] == [("observation", obs.id), ("assistant", None)]
    sent = model.conversations[-1].received[-1]
    assert sent.startswith("[Camera observation")
    assert obs.summary in sent and "Cannot be judged from a photo" in sent


def test_observation_red_flag_is_shown_first_and_the_model_is_told(repos):
    model = FakeModel()
    chat = service(repos, model)
    chat.open()
    obs = stored_observation(repos, redness="beyond_edges", safety=["redness spreading beyond the wound edges"])
    events = collect(chat.discuss_observation(obs))

    assert isinstance(events[0], SafetyEvent) and "photo may show" in events[0].text.lower()
    assert [m.role for m in repos.chats.messages(chat.chat_id)][:2] == ["observation", "safety"]
    assert model.conversations[-1].received[-1].startswith("[Safety net already shown to the patient:")


@pytest.mark.parametrize("status", [ObservationStatus.NOT_SKIN, ObservationStatus.UNUSABLE, ObservationStatus.FAILED])
def test_photos_without_findings_are_not_discussed_by_the_model(repos, status):
    model = FakeModel()
    chat = service(repos, model)
    chat.open()
    obs = stored_observation(repos, status=status)
    assert collect(chat.discuss_observation(obs)) == []
    assert model.conversations[-1].patient_turns == []
    assert [m.role for m in repos.chats.messages(chat.chat_id)] == ["observation"]


def test_recent_observations_are_part_of_the_consultants_memory(repos):
    stored_observation(repos)
    model = FakeModel()
    service(repos, model).open()
    prompt = model.conversations[-1].context
    assert "## Camera observations (source: cv_observed" in prompt
    assert "redness only along the edges" in prompt


# --- medical records: X-rays and documents ---

REPORT_TEXT = "Заключение: консолидация не завершена. Металлоконструкция стабильна. Контроль через 4 недели."


def document(repos, checked=True, text=REPORT_TEXT):
    from dataclasses import replace

    from virtual_surgeon.domain.medical_records import RecordKind

    rec = repos.records.add(repos.patients.get_or_create().id, RecordKind.DOCUMENT, None, text=text)
    return repos.records.update(replace(rec, text_checked=checked, record_date=date(2026, 12, 2)))


def xray(repos, notes=""):
    from dataclasses import replace

    from virtual_surgeon.domain.medical_records import RecordKind

    rec = repos.records.add(repos.patients.get_or_create().id, RecordKind.XRAY, None)
    return repos.records.update(replace(rec, notes=notes))


def test_a_record_is_stored_in_the_chat_without_asking_the_model(repos):
    model = FakeModel()
    chat = service(repos, model)
    chat.open()
    rec = xray(repos)

    assert collect(chat.add_record(rec)) == []

    assert [(m.role, m.record_id) for m in repos.chats.messages(chat.chat_id)] == [("record", rec.id)]
    assert "I don't read X-ray images" in repos.chats.messages(chat.chat_id)[0].content
    assert model.conversations[-1].patient_turns == []


def test_a_checked_document_is_explained_in_a_separate_conversation_and_the_explanation_kept(repos):
    model = FakeModel(reply="This is an X-ray report. Questions for your surgeon:\n- Is the bone joining?")
    chat = service(repos, model)
    chat.open()
    consultant = model.conversations[-1]
    rec = document(repos)

    events = collect(chat.explain_document(rec))

    reply = "".join(e.text for e in events if isinstance(e, ReplyChunk))
    assert reply.startswith("This is an X-ray report.")
    explainer = model.conversations[-1]
    assert explainer is not consultant and explainer.closed
    assert REPORT_TEXT in explainer.received[0] and "2026-12-02" in explainer.received[0]
    assert "Never interpret" not in explainer.received[0]  # rules live in the system prompt
    assert consultant.patient_turns == []
    assert repos.records.get(rec.id).explanation == reply
    assert [m.role for m in repos.chats.messages(chat.chat_id)] == ["assistant"]


def test_an_unchecked_document_is_not_explained(repos):
    model = FakeModel()
    chat = service(repos, model)
    chat.open()

    events = collect(chat.explain_document(document(repos, checked=False)))

    assert len(events) == 1 and isinstance(events[0], ErrorEvent)
    assert "check" in events[0].text.lower()
    assert len(model.conversations) == 1  # only the consultant's


def test_a_document_too_long_for_one_turn_is_refused_before_the_model(repos):
    model = FakeModel()
    chat = service(repos, model)
    chat.open()
    model.max_turn_tokens = 400

    events = collect(chat.explain_document(document(repos, text="word " * 400)))

    assert isinstance(events[-1], ErrorEvent) and "one page at a time" in events[-1].text
    assert all(c.patient_turns == [] for c in model.conversations)


def test_a_failed_explanation_is_reported_and_the_conversation_closed(repos):
    model = FakeModel()
    chat = service(repos, model)
    chat.open()
    rec = document(repos)
    model.fail = True

    events = collect(chat.explain_document(rec))

    assert isinstance(events[-1], ErrorEvent)
    assert model.conversations[-1].closed
    assert repos.records.get(rec.id).explanation is None


def test_questions_for_the_surgeon_about_an_xray_use_the_patients_notes(repos):
    model = FakeModel(reply="Questions for your surgeon:\n- Is the bone joining?")
    chat = service(repos, model)
    chat.open()
    rec = xray(repos, notes="Surgeon said callus is forming")

    events = collect(chat.prepare_questions(rec))

    assert "".join(e.text for e in events if isinstance(e, ReplyChunk)).startswith("Questions for your surgeon")
    side = model.conversations[-1]
    assert "Surgeon said callus is forming" in side.received[0]
    assert "never interpret X-ray images" in side.system_prompt.lower() or "never interpret x-ray" in side.system_prompt.lower()
    assert side.closed


def test_the_consultant_hears_about_new_records_with_its_next_turn_once(repos):
    model = FakeModel()
    chat = service(repos, model)
    chat.open()
    rec = document(repos)
    collect(chat.add_record(rec))

    collect(chat.send("What does my report mean?"))
    collect(chat.send("Thanks"))

    first, second = model.conversations[0].patient_turns
    assert first.startswith("[Added since your last reply")
    assert REPORT_TEXT in first and first.endswith("What does my report mean?")
    assert second == "Thanks"


def test_a_record_note_is_shortened_when_the_first_turn_has_little_room(repos):
    model = FakeModel()
    chat = service(repos, model)
    chat.open()
    model.max_turn_tokens = 60  # room for the message and a short note only
    rec = document(repos, text="word " * 200)
    collect(chat.add_record(rec))

    events = collect(chat.send("What does it say?"))

    assert not any(isinstance(e, ErrorEvent) for e in events)
    sent = model.conversations[0].patient_turns[0]
    assert sent.startswith("[Added since your last reply") and "word word" not in sent


def test_recent_records_are_part_of_the_consultants_memory(repos):
    document(repos)
    xray(repos, notes="Surgeon: plate in good position")
    model = FakeModel()
    service(repos, model).open()
    prompt = model.conversations[-1].context
    assert "## Medical records the patient added" in prompt
    assert "2026-12-02 document" in prompt and "confirmed_by_doc" in prompt
    assert "Surgeon: plate in good position" in prompt


def test_records_are_dropped_after_observations_and_before_measurements(repos):
    from virtual_surgeon.application.prompts.consultant import build_patient_file

    pid = repos.patients.get_or_create().id
    repos.measurements.add(pid, "operated", "right", 156.0, 180.0, measured_at=datetime(2026, 12, 14))
    document(repos)
    model = FakeModel()
    chat = service(repos, model)
    chat.open()
    full = model.count_tokens(model.conversations[-1].received[1])
    without_records = model.count_tokens(build_patient_file(DOC, "right", repos.measurements.history(pid), [], date(2026, 12, 15)))

    model.max_turn_tokens = without_records + (full - without_records) // 2
    patient_file = chat._fitting_patient_file()
    assert "## Medical records" not in patient_file
    assert "24.0 deg short of straight" in patient_file  # measurements are kept longest


def test_model_failures_are_logged_without_the_patients_words(repos, caplog):
    model = FakeModel(fail=True)
    chat = service(repos, model)
    chat.open()
    with caplog.at_level(logging.WARNING, logger="virtual_surgeon"):
        collect(chat.send("my secret symptom"))
        collect(chat.explain_document(document(repos)))
    assert len([r for r in caplog.records if r.exc_info]) >= 2  # priming, the chat reply, the explanation
    assert "my secret symptom" not in caplog.text and REPORT_TEXT not in caplog.text


def test_closing_without_a_summary_closes_the_conversation_and_writes_nothing(repos):
    model = FakeModel()
    chat = service(repos, model)
    chat.open()
    collect(chat.send("My thumb burns."))

    assert chat.close(summarise=False) is None

    assert model.conversations[0].closed
    assert len(model.conversations) == 1  # no summary conversation
    assert repos.chats.unsummarized(repos.patients.get_or_create().id)  # still waiting for a summary


# --- context in two turns: rules first, then the patient's file (each turn has the full per-turn budget) ---

def stored_summaries(repos, n):
    pid = repos.patients.get_or_create().id
    for day in range(1, n + 1):
        chat = repos.chats.start(pid, started_at=datetime(2026, 12, day))
        repos.chats.add_message(chat.id, "user", "x")
        repos.chats.set_summary(chat.id, f"Day {day}: thumb burning about the same, slept badly.")


def test_the_chat_is_primed_with_the_rules_then_the_patients_file(repos):
    from virtual_surgeon.application.prompts.consultant import FILE_FOOTER, FILE_HEADER, PRIME_OPEN

    stored_summaries(repos, 2)
    model = FakeModel()
    service(repos, model).open()
    conv = model.conversations[-1]

    assert "How this chat works" in conv.system_prompt
    assert "Day 1:" not in conv.system_prompt  # memory is not in the rules turn
    assert conv.received[0] == PRIME_OPEN
    file_turn = conv.received[1]
    assert file_turn.startswith(FILE_HEADER) and file_turn.endswith(FILE_FOOTER)
    assert "Day 1:" in file_turn and "Day 2:" in file_turn
    assert conv.patient_turns == []


def test_memory_no_longer_competes_with_the_rules_for_one_turn(repos):
    stored_summaries(repos, 8)
    probe = FakeModel()
    service(repos, probe).open()
    rules = probe.count_tokens(probe.conversations[-1].system_prompt)
    file_turn = probe.count_tokens(probe.conversations[-1].received[1])

    model = FakeModel(max_turn_tokens=max(rules, file_turn) + 20)  # each turn fits; both together would not
    service(repos, model).open()
    assert all(f"Day {d}:" in model.conversations[-1].context for d in range(1, 9))


def test_a_patient_message_gets_the_whole_turn_budget(repos):
    probe = FakeModel()
    service(repos, probe).open()
    rules = probe.count_tokens(probe.conversations[-1].system_prompt)

    model = FakeModel(max_turn_tokens=rules + 50)
    chat = service(repos, model)
    chat.open()
    long_message = "word " * (rules + 40)  # larger than the old first-message allowance
    events = collect(chat.send(long_message))
    assert not any(isinstance(e, ErrorEvent) for e in events)


def test_a_failed_priming_does_not_stop_the_app_and_is_retried(repos, caplog):
    import logging

    model = FakeModel(fail=True)
    chat = service(repos, model)
    with caplog.at_level(logging.WARNING, logger="virtual_surgeon"):
        chat.open()  # must not raise: the app has to start
    assert "priming" in caplog.text

    failed = collect(chat.send("Hello?"))
    assert isinstance(failed[-1], ErrorEvent)
    assert [m.role for m in repos.chats.messages(chat.chat_id)] == ["user"]  # the message was kept

    model.fail = False
    events = collect(chat.send("Hello again"))
    assert "".join(e.text for e in events if isinstance(e, ReplyChunk)).startswith("I hear you")
    assert model.conversations[-1].patient_turns == ["Hello again"]


def test_rules_too_long_for_one_turn_fail_loudly(repos):
    with pytest.raises(ValueError, match="rules"):
        service(repos, FakeModel(max_turn_tokens=20)).open()


# ---- the shared record: the consultant reads it and writes to it ----

def shared(repos, model):
    from virtual_surgeon.application.care_record import CareRecord

    record = CareRecord(
        repos.patients, repos.measurements, repos.chats, repos.observations, repos.records, repos.events,
        medical_doc=DOC, today=lambda: date(2026, 12, 15),
    )
    chat = ChatService(
        repos.patients, repos.measurements, repos.chats, repos.observations, repos.records, model, medical_doc=DOC,
        today=lambda: date(2026, 12, 15), care=record,
    )
    return record, chat


def test_the_consultant_is_primed_with_what_the_coach_wrote(repos):
    from virtual_surgeon.domain.care import Agent, CareKind
    from virtual_surgeon.domain.facts import Source

    model = FakeModel()
    record, chat = shared(repos, model)
    record.record(CareKind.COACH_NOTE, Agent.COACH, Source.PATIENT_REPORTED, "Pain rose during elbow bends.")
    chat.open()
    assert "Pain rose during elbow bends." in model.conversations[0].context


def test_closing_a_chat_records_its_summary_for_the_other_agents(repos):
    from virtual_surgeon.domain.care import Agent, CareKind

    record, chat = shared(repos, FakeModel(summary_reply="Patient reports a tight wrist in the mornings."))
    chat.open()
    collect(chat.send("My wrist is tight in the morning"))
    chat_id = chat.chat_id
    chat.close()

    summaries = [e for e in record.snapshot().events if e.kind is CareKind.CONSULTATION_SUMMARY]
    assert [e.summary for e in summaries] == ["Patient reports a tight wrist in the mornings."]
    assert summaries[0].agent is Agent.CONSULTANT and (summaries[0].ref_table, summaries[0].ref_id) == ("chat_sessions", chat_id)


def test_a_warning_sign_in_chat_is_recorded_for_the_other_agents(repos):
    from virtual_surgeon.domain.care import CareKind

    record, chat = shared(repos, FakeModel())
    chat.open()
    events = collect(chat.send("My fingers are numb and cold"))
    assert any(isinstance(e, SafetyEvent) for e in events)
    flags = [e for e in record.snapshot().events if e.kind is CareKind.SAFETY_FLAG]
    assert len(flags) == 1 and "arm_urgent" in flags[0].summary
    # the rule's own label, so the coach knows which sign it was; the patient's words stay in the chat
    assert "cold, pale or blue fingers or toes" in flags[0].summary


def test_what_rehab_writes_during_an_open_chat_reaches_the_consultant_once(repos):
    from virtual_surgeon.domain.care import Agent, CareKind
    from virtual_surgeon.domain.facts import Source

    model = FakeModel()
    record, chat = shared(repos, model)
    chat.open()
    record.record(CareKind.REHAB_SESSION, Agent.COACH, Source.PATIENT_REPORTED, "Rehab session stopped (pain_rise).")
    collect(chat.send("How did today go?"))
    collect(chat.send("Anything else?"))
    turns = model.conversations[-1].patient_turns
    assert "Rehab session stopped (pain_rise)." in turns[0]
    assert "Rehab session stopped (pain_rise)." not in turns[1]  # told once


def test_the_consultant_is_not_told_about_its_own_notes(repos):
    model = FakeModel()
    _, chat = shared(repos, model)
    chat.open()
    collect(chat.send("My fingers are numb and cold"))
    collect(chat.send("ok"))
    assert "New in the patient's shared record" not in model.conversations[-1].patient_turns[1]
