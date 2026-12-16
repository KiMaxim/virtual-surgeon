"""The call draft: a hands-free conversation with the consultant (Phase E of the three-agent plan).

The call is the same consultant as the chat (same shared record, same safety net, watched by the
observer); only the way in and out differs. Every spoken string goes through the voice sanitizer
(domain/voice/sanitize.py). Speech in and out uses ElevenLabs once the patient allows it (application/voice.py);
otherwise the patient types and the browser speaks with the Mac's own voice.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass

from virtual_surgeon.application.consultant import ChatEvent, ChatService, ErrorEvent, ReplyChunk, SafetyEvent
from virtual_surgeon.application.ports import SpeechToText, VoiceFailed, VoiceNotConnected
from virtual_surgeon.domain.voice.sanitize import speakable


@dataclass(frozen=True)
class Heard:
    """What the patient said (or typed), shown as a caption."""

    text: str


@dataclass(frozen=True)
class Speak:
    """One sentence to say out loud, and to show as the current caption."""

    text: str


@dataclass(frozen=True)
class State:
    """thinking | speaking | listening: what the call screen shows on the assistant."""

    state: str


CallEvent = Heard | Speak | State | ChatEvent


class CallSession:
    def __init__(self, chat: ChatService, speech_to_text: SpeechToText) -> None:
        self._chat = chat
        self._stt = speech_to_text

    def hear(self, audio: bytes, mime: str) -> Iterator[CallEvent]:
        yield State("thinking")
        try:
            text = self._stt.transcribe(audio, mime).strip()
        except (VoiceNotConnected, VoiceFailed) as exc:
            yield ErrorEvent(str(exc))
            yield State("listening")
            return
        if not text:
            yield ErrorEvent("I didn't catch that. Please say it again.")
            yield State("listening")
            return
        yield from self.say(text)

    def say(self, text: str) -> Iterator[CallEvent]:
        """One turn: the consultant answers, then the answer is spoken one sentence at a time."""
        yield State("thinking")
        yield Heard(text)
        reply: list[str] = []
        for event in self._chat.send(text):
            if isinstance(event, ReplyChunk):
                reply.append(event.text)
                continue
            yield event
            if isinstance(event, SafetyEvent):  # the urgent message is spoken first, before any reply
                yield State("speaking")
                yield from (Speak(s) for s in speakable(event.text))
        sentences = speakable("".join(reply))
        if sentences:
            yield State("speaking")
            yield from (Speak(s) for s in sentences)
        yield State("listening")
