"""All settings in one place. Defaults suit the single-user Mac setup; env vars override them.

Secrets (the ElevenLabs key) come from the environment or from `.env` in the project root (see `.env.example`);
`.env` never overrides a variable that is already set, and the key is never printed (repr=False).
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_ROOT / "data"


def _path(env: str, default: Path) -> Path:
    return Path(os.environ[env]) if env in os.environ else default


def read_dotenv(path: Path) -> dict[str, str]:
    """KEY=VALUE lines; blank lines and # comments skipped; optional quotes around the value."""
    values: dict[str, str] = {}
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (FileNotFoundError, PermissionError):
        return values
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key, value = key.removeprefix("export ").strip(), value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if key:
            values[key] = value
    return values


def _secret(name: str, default: str | None = None) -> str | None:
    """The environment first, then `.env` (VS_DOTENV points elsewhere, e.g. in tests)."""
    if os.environ.get(name):
        return os.environ[name]
    found = read_dotenv(_path("VS_DOTENV", PROJECT_ROOT / ".env")).get(name)
    return found or default


@dataclass(frozen=True)
class Settings:
    db_path: Path = field(default_factory=lambda: _path("VS_DB", DATA_DIR / "virtual_surgeon.db"))
    photo_dir: Path = field(default_factory=lambda: _path("VS_PHOTO_DIR", DATA_DIR / "photos"))
    log_path: Path = field(default_factory=lambda: _path("VS_LOG", DATA_DIR / "logs" / "virtual_surgeon.log"))
    voice_cache_dir: Path = field(default_factory=lambda: _path("VS_VOICE_CACHE", DATA_DIR / "voice-cache"))
    # The first patient's single-patient medical doc (local health data). Its history is imported once
    # into their profile; the general rules now live in virtual_surgeon/knowledge/.
    legacy_medical_doc_path: Path = DATA_DIR / "legacy" / "2026-12-12-medical-doc-original.md"
    # MediaPipe Pose. Heavy is the most precise; measured 2026-12-16 on the M3 with a person in frame: heavy 16 ms per
    # frame on the GPU but 55 ms on the CPU (too slow for 30 fps), full 10-13 ms. Heavy runs on the GPU; if the GPU
    # can't be used, full runs on the CPU instead (MediaPipePoseEstimator).
    pose_model_path: Path = field(default_factory=lambda: _path("VS_POSE_MODEL", PROJECT_ROOT / "models" / "pose_landmarker_heavy.task"))
    pose_model_cpu_path: Path = PROJECT_ROOT / "models" / "pose_landmarker_full.task"
    llm_model_path: Path = field(
        default_factory=lambda: _path(
            "VS_LLM_MODEL",
            Path.home()
            / ".litert-lm/cache/huggingface/litert-community/medgemma-2-e4b-it-litert-lm/medgemma-2-e4b-it.litertlm",
        )
    )
    # ElevenLabs voice (optional): sends the patient's voice and the spoken replies out of the Mac, so it runs only
    # after the patient's consent in the call screen (application/voice.py). No key = the Mac's own voice, typed input.
    elevenlabs_api_key: str | None = field(default_factory=lambda: _secret("ELEVENLABS_API_KEY"), repr=False)
    elevenlabs_voice_id: str = field(default_factory=lambda: _secret("ELEVENLABS_VOICE_ID", "JBFqnCBsd6RMkjVDRZzb") or "")
    elevenlabs_tts_model: str = field(default_factory=lambda: _secret("ELEVENLABS_TTS_MODEL", "eleven_flash_v2_5") or "")
    elevenlabs_stt_model: str = field(default_factory=lambda: _secret("ELEVENLABS_STT_MODEL", "scribe_v3") or "")
    host: str = "127.0.0.1"  # never expose health data beyond this Mac
    port: int = field(default_factory=lambda: int(os.environ.get("VS_PORT", "8765")))
    camera_index: int = 0

    @property
    def db_url(self) -> str:
        return f"sqlite:///{self.db_path}"

    def with_overrides(self, **changes: Any) -> Settings:
        return replace(self, **{k: v for k, v in changes.items() if v is not None})
