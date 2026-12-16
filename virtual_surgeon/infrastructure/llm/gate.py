"""One GPU, several model roles (consultant replies, summaries, later the camera observer).

`ModelGate` lets one model job run at a time, so a camera analysis and a chat reply never run on
the GPU at once; the waiting one simply queues. `busy_with` tells the UI what the model is doing.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from contextlib import contextmanager

from virtual_surgeon.application.ports import Conversation, TextModel, VisionModel


class ModelGate:
    def __init__(self) -> None:
        self._lock = threading.RLock()  # re-entrant: a job may count tokens while it holds the gate
        self._labels: list[str] = []

    @property
    def busy_with(self) -> str | None:
        labels = self._labels
        return labels[-1] if labels else None

    @contextmanager
    def job(self, label: str) -> Iterator[None]:
        with self._lock:
            self._labels.append(label)
            try:
                yield
            finally:
                self._labels.pop()


class _GatedConversation:
    def __init__(self, inner: Conversation, gate: ModelGate) -> None:
        self._inner = inner
        self._gate = gate

    def stream(self, message: str) -> Iterator[str]:
        with self._gate.job("model reply"):
            yield from self._inner.stream(message)

    def close(self) -> None:
        with self._gate.job("closing a conversation"):
            self._inner.close()


class GatedTextModel:
    """Wraps a TextModel so every call goes through the gate (implements ports.TextModel)."""

    def __init__(self, inner: TextModel, gate: ModelGate) -> None:
        self._inner = inner
        self.gate = gate
        self.max_turn_tokens = inner.max_turn_tokens
        self.max_context_tokens = inner.max_context_tokens
        self.max_output_tokens = inner.max_output_tokens

    def start(self, system_prompt: str) -> Conversation:
        with self.gate.job("starting a conversation"):
            return _GatedConversation(self._inner.start(system_prompt), self.gate)

    def count_tokens(self, text: str) -> int:
        with self.gate.job("counting tokens"):
            return self._inner.count_tokens(text)

    def close(self) -> None:
        close = getattr(self._inner, "close", None)
        if close is not None:
            with self.gate.job("shutting down"):
                close()


class GatedVisionModel:
    """Wraps a VisionModel so photo analysis waits its turn on the GPU (implements ports.VisionModel)."""

    def __init__(self, inner: VisionModel, gate: ModelGate) -> None:
        self._inner = inner
        self.gate = gate

    def describe_image(self, image_jpeg: bytes, system_prompt: str, instruction: str) -> str:
        with self.gate.job("looking at a photo"):
            return self._inner.describe_image(image_jpeg, system_prompt, instruction)
