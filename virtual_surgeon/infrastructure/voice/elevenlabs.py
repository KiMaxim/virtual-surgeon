"""ElevenLabs speech-to-text and text-to-speech over its HTTP API (implements ports.SpeechToText / TextToSpeech).

Only reached through the consent gate (application/voice.py). Failures become VoiceFailed with a plain message;
the key, the audio and the words are never logged. Endpoints and model names as documented by ElevenLabs
(https://elevenlabs.io/docs); the models are settings, so a renamed model is a .env change.
"""

from __future__ import annotations

import logging

import httpx

from virtual_surgeon.application.ports import VoiceFailed

log = logging.getLogger(__name__)

API = "https://api.elevenlabs.io/v1"
TIMEOUT = httpx.Timeout(30.0, connect=10.0)


def _reason(response: httpx.Response) -> str:
    """ElevenLabs' error code (e.g. paid_plan_required): never the patient's words, safe to log."""
    try:
        detail = response.json().get("detail")
    except ValueError:
        return ""
    return str(detail.get("code") or detail.get("status") or "") if isinstance(detail, dict) else ""


def _failed(response: httpx.Response, what: str) -> VoiceFailed:
    reason = _reason(response)
    log.warning("elevenlabs %s failed: HTTP %d %s", what, response.status_code, reason)
    if response.status_code == 402:
        return VoiceFailed("This ElevenLabs voice needs a paid plan. Set ELEVENLABS_VOICE_ID in .env to a default voice "
                           "(see .env.example).")
    if response.status_code in (401, 403):
        return VoiceFailed("ElevenLabs refused the key. Check ELEVENLABS_API_KEY in .env.")
    if response.status_code == 429:
        return VoiceFailed("ElevenLabs is busy or your quota is used up. Try again later, or type your message.")
    return VoiceFailed(f"ElevenLabs couldn't {what} (error {response.status_code}). Try again, or type your message.")


class ElevenLabsSpeechToText:
    def __init__(self, api_key: str, model: str, client: httpx.Client | None = None) -> None:
        self._client = client or httpx.Client(base_url=API, timeout=TIMEOUT, headers={"xi-api-key": api_key})
        self._model = model

    def transcribe(self, audio: bytes, mime: str) -> str:
        try:
            response = self._client.post(
                "/speech-to-text",
                data={"model_id": self._model},
                files={"file": ("speech", audio, mime or "application/octet-stream")},
            )
        except httpx.HTTPError as exc:
            raise VoiceFailed("Couldn't reach ElevenLabs. Check the internet connection, or type your message.") from exc
        if response.status_code != 200:
            raise _failed(response, "understand the recording")
        return str(response.json().get("text", "")).strip()


class ElevenLabsTextToSpeech:
    def __init__(self, api_key: str, voice_id: str, model: str, client: httpx.Client | None = None) -> None:
        self._client = client or httpx.Client(base_url=API, timeout=TIMEOUT, headers={"xi-api-key": api_key})
        self._voice_id = voice_id
        self._model = model

    def synthesize(self, text: str) -> bytes:
        try:
            response = self._client.post(
                f"/text-to-speech/{self._voice_id}",
                params={"output_format": "mp3_44100_128"},
                json={"text": text, "model_id": self._model},
            )
        except httpx.HTTPError as exc:
            raise VoiceFailed("Couldn't reach ElevenLabs. The reply is shown as text.") from exc
        if response.status_code != 200:
            raise _failed(response, "speak the reply")
        return response.content
