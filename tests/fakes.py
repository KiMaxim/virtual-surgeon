"""Test doubles for the application ports."""

from __future__ import annotations

import re
from collections.abc import Iterator


class FakeConversation:
    def __init__(self, model: FakeModel, system_prompt: str) -> None:
        self.model = model
        self.system_prompt = system_prompt
        self.received: list[str] = []
        self.closed = False

    def close(self) -> None:
        self.closed = True

    @staticmethod
    def is_priming(message: str) -> bool:
        return message.startswith(("[The app is opening a conversation", "[PATIENT FILE"))

    @property
    def context(self) -> str:
        """Everything the model was primed with: the rules (system prompt) and the patient file."""
        return "\n\n".join([self.system_prompt, *(m for m in self.received if self.is_priming(m))])

    @property
    def patient_turns(self) -> list[str]:
        """The messages after priming: what the patient (or the app on their behalf) sent."""
        return [m for m in self.received if not self.is_priming(m)]

    def stream(self, message: str) -> Iterator[str]:
        self.received.append(message)
        if self.model.fail or (self.model.fail_summaries and self.system_prompt.startswith("You write short")):
            raise RuntimeError("model crashed")
        if self.system_prompt.startswith("You write short"):
            yield self.model.summary_reply
            return
        yield from re.findall(r"\S+\s*", self.model.reply)


class FakeModel:
    """Counts one "token" per word, so budget tests stay readable."""

    def __init__(
        self,
        reply: str = "I hear you. How long has it burned?",
        fail: bool = False,
        max_turn_tokens: int = 100_000,
        max_context_tokens: int = 1_000_000,
        max_output_tokens: int = 50,
        summary_reply: str | None = None,
    ) -> None:
        self.reply = reply
        self.summary_reply = reply if summary_reply is None else summary_reply  # what summary conversations answer
        self.fail = fail
        self.fail_summaries = False
        self.max_turn_tokens = max_turn_tokens
        self.max_context_tokens = max_context_tokens
        self.max_output_tokens = max_output_tokens
        self.conversations: list[FakeConversation] = []

    def count_tokens(self, text: str) -> int:
        return len(text.split())

    def close(self) -> None:
        for conv in self.conversations:
            conv.close()

    def start(self, system_prompt: str) -> FakeConversation:
        conv = FakeConversation(self, system_prompt)
        self.conversations.append(conv)
        return conv


class FakeVisionModel:
    """Replies with the queued answers in order (the last one repeats)."""

    def __init__(self, *replies: str, fail: bool = False) -> None:
        self.replies = list(replies) or ["{}"]
        self.fail = fail
        self.calls: list[tuple[bytes, str, str]] = []

    def describe_image(self, image_jpeg: bytes, system_prompt: str, instruction: str) -> str:
        self.calls.append((image_jpeg, system_prompt, instruction))
        if self.fail:
            raise RuntimeError("vision model crashed")
        return self.replies[min(len(self.calls), len(self.replies)) - 1]


class MemoryPhotoStore:
    def __init__(self) -> None:
        self.photos: dict[str, bytes] = {}

    def save(self, patient_id: int, image: bytes, source: str):
        from datetime import datetime

        from virtual_surgeon.domain.records import StoredPhoto

        if not image.startswith(b"\xff\xd8"):
            raise ValueError("not a readable image")
        photo = StoredPhoto(id=f"p{len(self.photos) + 1}", patient_id=patient_id, taken_at=datetime(2026, 12, 15, 14, 5), source=source)
        self.photos[photo.id] = image
        return photo

    def load(self, photo_id: str) -> bytes:
        return self.photos[photo_id]

    def delete(self, photo_id: str) -> None:
        self.photos.pop(photo_id, None)


class MemoryObservationRepository:
    def __init__(self) -> None:
        self.items = []

    def add(self, patient_id, photo_id, status, findings, summary, safety_matched):
        from datetime import datetime

        from virtual_surgeon.domain.observation import Observation

        obs = Observation(
            id=len(self.items) + 1, patient_id=patient_id, photo_id=photo_id, created_at=datetime(2026, 12, 15, 14, 5),
            status=status, findings=findings, summary=summary, safety_matched=safety_matched,
        )
        self.items.append(obs)
        return obs

    def get(self, observation_id):
        return next((o for o in self.items if o.id == observation_id), None)

    def recent(self, patient_id, limit=3):
        return [o for o in self.items if o.patient_id == patient_id][-limit:]

    def forget_photo(self, photo_id):
        self.items = [o.model_copy(update={"photo_id": None}) if o.photo_id == photo_id else o for o in self.items]


class FakeTextReader:
    def __init__(self, text: str = "", fail: bool = False) -> None:
        self.text = text
        self.fail = fail
        self.calls = 0

    def read_text(self, image_jpeg: bytes) -> str:
        self.calls += 1
        if self.fail:
            raise RuntimeError("text recognition crashed")
        return self.text


class MemoryRecordRepository:
    def __init__(self) -> None:
        self.items = []

    def add(self, patient_id, kind, photo_id, text="", upload_id=None, page_no=None):
        from datetime import datetime

        from virtual_surgeon.domain.medical_records import MedicalRecord

        rec = MedicalRecord(
            id=len(self.items) + 1, patient_id=patient_id, kind=kind, photo_id=photo_id, added_at=datetime(2026, 12, 15, 14, 5),
            record_date=None, text=text, text_checked=False, notes="", explanation=None, upload_id=upload_id,
            page_no=page_no,
        )
        self.items.append(rec)
        return rec

    def get(self, record_id):
        return next((r for r in self.items if r.id == record_id), None)

    def update(self, record):
        from dataclasses import replace

        old = self.get(record.id)
        if old is None:
            raise LookupError(record.id)
        new = replace(old, record_date=record.record_date, text=record.text, text_checked=record.text_checked, notes=record.notes, explanation=record.explanation)
        self.items[self.items.index(old)] = new
        return new

    def all(self, patient_id):
        return [r for r in self.items if r.patient_id == patient_id]

    def forget_photo(self, photo_id):
        from dataclasses import replace

        self.items = [replace(r, photo_id=None) if r.photo_id == photo_id else r for r in self.items]


class MemoryProfileRepository:
    def __init__(self) -> None:
        self.items = {}

    def get(self, patient_id):
        return self.items.get(patient_id)

    def save(self, profile):
        from dataclasses import replace
        from datetime import datetime

        stored = replace(profile, updated_at=datetime(2026, 12, 14, 9, 0))
        self.items[profile.patient_id] = stored
        return stored
