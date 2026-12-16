"""The consent gate in front of the outside voice service (ElevenLabs).

Using it sends the patient's voice and the spoken replies out of the Mac, so it works only while the patient has
said yes in the call screen; the yes lasts until the app stops and is never stored. Without it the call uses typed
input and the Mac's own voice. The gate logs counts and timings only, never words or audio.

The app's own fixed words (the intro) are the one exception: they hold nothing about the patient, so AppLineSpeech
speaks them without the consent box, and refuses any other text.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Iterable

from virtual_surgeon.application.ports import SpeechToText, TextToSpeech, VoiceNotConnected

log = logging.getLogger(__name__)

NO_KEY = "Voice input needs an ElevenLabs key in .env (see .env.example). For now, type your message."
NO_CONSENT = "Turn on the ElevenLabs voice first. Until then, type your message."
MAX_SPOKEN_CHARS = 1_000


class VoiceGate:
    def __init__(self, available: bool) -> None:
        self.available = available  # an API key is set up
        self._consent = False
        self._lock = threading.Lock()

    @property
    def consent(self) -> bool:
        with self._lock:
            return self._consent

    def set_consent(self, on: bool) -> None:
        if on and not self.available:
            raise VoiceNotConnected(NO_KEY)
        with self._lock:
            self._consent = on
        log.info("outside voice %s by the patient", "allowed" if on else "turned off")

    def require(self) -> None:
        if not self.available:
            raise VoiceNotConnected(NO_KEY)
        if not self.consent:
            raise VoiceNotConnected(NO_CONSENT)


class GatedSpeechToText:
    def __init__(self, inner: SpeechToText, gate: VoiceGate) -> None:
        self._inner, self._gate = inner, gate

    def transcribe(self, audio: bytes, mime: str) -> str:
        self._gate.require()
        start = time.monotonic()
        text = self._inner.transcribe(audio, mime)
        log.info("speech to text: %d bytes in, %d words out, %.1f s", len(audio), len(text.split()), time.monotonic() - start)
        return text


class GatedTextToSpeech:
    def __init__(self, inner: TextToSpeech, gate: VoiceGate) -> None:
        self._inner, self._gate = inner, gate

    def synthesize(self, text: str) -> bytes:
        self._gate.require()
        text = text.strip()[:MAX_SPOKEN_CHARS]
        start = time.monotonic()
        audio = self._inner.synthesize(text)
        log.info("text to speech: %d characters in, %d bytes out, %.1f s", len(text), len(audio), time.monotonic() - start)
        return audio


class AppLineSpeech:
    """Speaks only the app's own fixed sentences (the intro); any other text is refused, so no patient data goes out."""

    def __init__(self, inner: TextToSpeech, allowed: Iterable[str]) -> None:
        self._inner = inner
        self._allowed = frozenset(allowed)

    def synthesize(self, text: str) -> bytes:
        if text not in self._allowed:
            raise VoiceNotConnected("Only the app's own fixed words are spoken without your consent.")
        return self._inner.synthesize(text)
