"""Voice input before ElevenLabs is connected: the call screen takes typed messages instead.

The browser's own speech recognition is not used: in Chrome it sends the audio to Google, and nothing
may leave the patient's Mac without consent. ElevenLabs will come behind a consent gate.
"""

from __future__ import annotations

from virtual_surgeon.application.ports import VoiceNotConnected

MESSAGE = "Voice input arrives with ElevenLabs. For now, type your message and I'll answer out loud."


class NotConnectedSpeechToText:
    def transcribe(self, audio: bytes, mime: str) -> str:
        raise VoiceNotConnected(MESSAGE)
