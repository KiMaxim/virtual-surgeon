"""Speech kept on disk: the same words in the same voice are fetched from the outside voice once, then played locally.

Used for the app's fixed sentences only (the intro), never for replies: those may hold patient data and must not
be stored. Files are named by a hash of voice + model + text, so a new voice or model fetches fresh audio.
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

from virtual_surgeon.application.ports import TextToSpeech


class CachedTextToSpeech:
    def __init__(self, inner: TextToSpeech, folder: Path, voice_key: str) -> None:
        self._inner = inner
        self._folder = folder
        self._voice_key = voice_key

    def _path(self, text: str) -> Path:
        digest = hashlib.sha256(f"{self._voice_key}\n{text}".encode()).hexdigest()[:32]
        return self._folder / f"{digest}.mp3"

    def synthesize(self, text: str) -> bytes:
        path = self._path(text)
        if path.is_file():
            return path.read_bytes()
        audio = self._inner.synthesize(text)
        self._folder.mkdir(parents=True, exist_ok=True)
        partial = path.with_suffix(".part")
        partial.write_bytes(audio)
        os.replace(partial, path)  # a crash mid-write never leaves a broken file under the real name
        return audio
