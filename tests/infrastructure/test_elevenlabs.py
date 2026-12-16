"""ElevenLabs behind the consent gate: the key from .env, the HTTP calls (faked), and what the patient sees."""

import json

import httpx
import pytest

from virtual_surgeon.application.ports import VoiceFailed, VoiceNotConnected
from virtual_surgeon.application.voice import NO_CONSENT, NO_KEY, GatedSpeechToText, GatedTextToSpeech, VoiceGate
from virtual_surgeon.config import Settings, read_dotenv
from virtual_surgeon.infrastructure.voice.elevenlabs import API, ElevenLabsSpeechToText, ElevenLabsTextToSpeech

KEY = "sk_test_not_a_real_key"


# ---- the key from .env ----

def test_dotenv_lines_are_read_with_comments_quotes_and_export(tmp_path):
    env = tmp_path / ".env"
    env.write_text('# voice\nELEVENLABS_API_KEY="abc 123"\nexport ELEVENLABS_VOICE_ID=voice1\n\nBROKEN LINE\n', encoding="utf-8")
    assert read_dotenv(env) == {"ELEVENLABS_API_KEY": "abc 123", "ELEVENLABS_VOICE_ID": "voice1"}
    assert read_dotenv(tmp_path / "missing.env") == {}


def test_settings_take_the_key_from_dotenv_and_never_print_it(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    env.write_text(f"ELEVENLABS_API_KEY={KEY}\nELEVENLABS_VOICE_ID=voice1\n", encoding="utf-8")
    monkeypatch.setenv("VS_DOTENV", str(env))
    monkeypatch.delenv("ELEVENLABS_API_KEY", raising=False)
    monkeypatch.delenv("ELEVENLABS_VOICE_ID", raising=False)
    settings = Settings()
    assert settings.elevenlabs_api_key == KEY and settings.elevenlabs_voice_id == "voice1"
    assert KEY not in repr(settings)


def test_the_environment_wins_over_dotenv(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    env.write_text("ELEVENLABS_API_KEY=from_file\n", encoding="utf-8")
    monkeypatch.setenv("VS_DOTENV", str(env))
    monkeypatch.setenv("ELEVENLABS_API_KEY", "from_env")
    assert Settings().elevenlabs_api_key == "from_env"


def test_no_key_anywhere_means_no_outside_voice(tmp_path, monkeypatch):
    monkeypatch.setenv("VS_DOTENV", str(tmp_path / "none.env"))
    monkeypatch.delenv("ELEVENLABS_API_KEY", raising=False)
    from virtual_surgeon.bootstrap import build_voice

    voice = build_voice(Settings())
    assert voice.text_to_speech is None and voice.app_lines is None and not voice.gate.available
    with pytest.raises(VoiceNotConnected):
        voice.speech_to_text.transcribe(b"audio", "audio/webm")


# ---- the consent gate ----

class Recording:
    def __init__(self):
        self.calls = 0

    def transcribe(self, audio, mime):
        self.calls += 1
        return "my elbow feels stiff"

    def synthesize(self, text):
        self.calls += 1
        return b"ID3-mp3"


def test_nothing_leaves_the_mac_before_the_patient_says_yes():
    inner, gate = Recording(), VoiceGate(available=True)
    stt, tts = GatedSpeechToText(inner, gate), GatedTextToSpeech(inner, gate)
    with pytest.raises(VoiceNotConnected, match=NO_CONSENT):
        stt.transcribe(b"audio", "audio/webm")
    with pytest.raises(VoiceNotConnected):
        tts.synthesize("Hello.")
    assert inner.calls == 0
    gate.set_consent(True)
    assert stt.transcribe(b"audio", "audio/webm") == "my elbow feels stiff" and tts.synthesize("Hello.") == b"ID3-mp3"
    gate.set_consent(False)
    with pytest.raises(VoiceNotConnected):
        tts.synthesize("Hello.")


def test_without_a_key_consent_cannot_be_given():
    gate = VoiceGate(available=False)
    with pytest.raises(VoiceNotConnected, match="ElevenLabs key"):
        gate.set_consent(True)
    assert NO_KEY.startswith("Voice input needs")


def test_the_gate_logs_counts_never_words(caplog):
    import logging

    gate = VoiceGate(available=True)
    gate.set_consent(True)
    with caplog.at_level(logging.INFO):
        GatedSpeechToText(Recording(), gate).transcribe(b"audio-bytes", "audio/webm")
        GatedTextToSpeech(Recording(), gate).synthesize("Your elbow is healing.")
    text = caplog.text
    assert "stiff" not in text and "healing" not in text and "words out" in text


# ---- the HTTP calls, against a fake ElevenLabs ----

def client(handler):
    return httpx.Client(base_url=API, transport=httpx.MockTransport(handler), headers={"xi-api-key": KEY})


def test_speech_to_text_sends_the_recording_and_reads_the_text():
    seen = {}

    def handler(request):
        seen["path"], seen["key"] = request.url.path, request.headers["xi-api-key"]
        seen["body"] = request.content
        return httpx.Response(200, json={"text": " My fingers feel numb. "})

    stt = ElevenLabsSpeechToText(KEY, "scribe_v1", client=client(handler))
    assert stt.transcribe(b"\x1aE\xdf\xa3webm", "audio/webm") == "My fingers feel numb."
    assert seen["path"] == "/v1/speech-to-text" and seen["key"] == KEY
    assert b'name="model_id"' in seen["body"] and b"scribe_v1" in seen["body"] and b"audio/webm" in seen["body"]


def test_text_to_speech_asks_for_mp3_in_the_chosen_voice():
    seen = {}

    def handler(request):
        seen["url"], seen["json"] = str(request.url), json.loads(request.content)
        return httpx.Response(200, content=b"ID3-mp3-bytes", headers={"content-type": "audio/mpeg"})

    tts = ElevenLabsTextToSpeech(KEY, "voice1", "eleven_flash_v2_5", client=client(handler))
    assert tts.synthesize("Please call your surgeon today.") == b"ID3-mp3-bytes"
    assert "/v1/text-to-speech/voice1" in seen["url"] and "output_format=mp3_44100_128" in seen["url"]
    assert seen["json"] == {"text": "Please call your surgeon today.", "model_id": "eleven_flash_v2_5"}


def test_a_paid_voice_on_the_free_plan_says_how_to_fix_it(caplog):
    body = {"detail": {"code": "paid_plan_required", "message": "Free users cannot use library voices via the API."}}
    tts = ElevenLabsTextToSpeech(KEY, "library_voice", "m", client=client(lambda r: httpx.Response(402, json=body)))
    with pytest.raises(VoiceFailed, match="needs a paid plan.*ELEVENLABS_VOICE_ID"):
        tts.synthesize("Hello.")
    assert "paid_plan_required" in caplog.text


@pytest.mark.parametrize(("status", "words"), [(401, "refused the key"), (429, "quota"), (500, "error 500")])
def test_a_failed_call_is_a_plain_message(status, words):
    tts = ElevenLabsTextToSpeech(KEY, "voice1", "m", client=client(lambda r: httpx.Response(status)))
    with pytest.raises(VoiceFailed, match=words):
        tts.synthesize("Hello.")


def test_no_internet_is_a_plain_message():
    def handler(request):
        raise httpx.ConnectError("no route")

    with pytest.raises(VoiceFailed, match="Couldn't reach ElevenLabs"):
        ElevenLabsSpeechToText(KEY, "scribe_v1", client=client(handler)).transcribe(b"x", "audio/webm")


# ---- the intro: the app's fixed words, cached, no consent needed ----

def test_only_the_intro_sentences_are_spoken_without_consent():
    from virtual_surgeon.application.intro import intro_sentences
    from virtual_surgeon.application.voice import AppLineSpeech

    inner = Recording()
    lines = AppLineSpeech(inner, intro_sentences())
    assert lines.synthesize(intro_sentences()[0]) == b"ID3-mp3"
    with pytest.raises(VoiceNotConnected):
        lines.synthesize("My fingers feel numb.")  # anything else may be the patient's words
    assert inner.calls == 1


def test_the_intro_audio_is_fetched_once_then_read_from_disk(tmp_path):
    from virtual_surgeon.infrastructure.voice.cache import CachedTextToSpeech

    inner = Recording()
    cached = CachedTextToSpeech(inner, tmp_path / "voice", "voice1/model")
    assert cached.synthesize("Hello.") == b"ID3-mp3" and cached.synthesize("Hello.") == b"ID3-mp3"
    assert inner.calls == 1
    assert CachedTextToSpeech(inner, tmp_path / "voice", "voice2/model").synthesize("Hello.") == b"ID3-mp3"
    assert inner.calls == 2  # another voice is fetched afresh
    assert not list((tmp_path / "voice").glob("*.part"))
