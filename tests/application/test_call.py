"""The call draft: one consultant, spoken sentence by sentence. Voice input waits for ElevenLabs."""

from datetime import date

from tests.fakes import FakeModel
from virtual_surgeon.application.call import CallSession, Heard, Speak, State
from virtual_surgeon.application.consultant import ChatService, ErrorEvent, SafetyEvent
from virtual_surgeon.infrastructure.voice.not_connected import NotConnectedSpeechToText

DOC = "# Part 2. Master Prompt\n## Red Flags\n- pus\n"


def call(repos, reply="I hear you. The stiffness may ease as you move. When did it start?") -> CallSession:
    repos.patients.set_operated_side(repos.patients.get_or_create().id, "right")
    chat = ChatService(repos.patients, repos.measurements, repos.chats, repos.observations, repos.records,
                       FakeModel(reply=reply), medical_doc=DOC, today=lambda: date(2026, 12, 15))
    chat.open()
    return CallSession(chat, NotConnectedSpeechToText())


def test_a_typed_turn_is_spoken_sentence_by_sentence(repos):
    events = list(call(repos).say("My elbow is stiff"))
    assert next(e for e in events if isinstance(e, Heard)).text == "My elbow is stiff"
    spoken = [e.text for e in events if isinstance(e, Speak)]
    assert spoken == ["I hear you.", "The stiffness may ease as you move.", "When did it start?"]


def test_the_call_reports_its_state_for_the_screen(repos):
    states = [e.state for e in call(repos).say("Hello") if isinstance(e, State)]
    assert states[0] == "thinking" and states[-1] == "listening"
    assert "speaking" in states


def test_a_warning_sign_is_spoken_first_and_shown(repos):
    events = list(call(repos).say("My fingers are cold and blue"))
    first_safety = next(i for i, e in enumerate(events) if isinstance(e, SafetyEvent))
    first_speech = next(i for i, e in enumerate(events) if isinstance(e, Speak))
    assert first_safety < first_speech
    assert any("emergency" in e.text.lower() for e in events if isinstance(e, Speak))


def test_voice_input_says_it_is_not_connected_yet(repos):
    events = list(call(repos).hear(b"\x00\x01", "audio/webm"))
    assert any(isinstance(e, ErrorEvent) and "ElevenLabs" in e.text for e in events)
    assert [e.state for e in events if isinstance(e, State)][-1] == "listening"


def test_speech_never_carries_markup(repos):
    events = call(repos, reply="**Rest** your arm. # Plan\n- ice it").say("ok")
    for e in events:
        if isinstance(e, Speak):
            assert "*" not in e.text and "#" not in e.text
