"""Model ports that report every call to the observer (implements ports.TextModel / ports.VisionModel).

They wrap the gated models the way `infrastructure/llm/gate.py` wraps the raw ones, so the agents run
unchanged. Timing, token counts and the output go to `Monitor.record_call`; the output stays in memory.
"""

from __future__ import annotations

import time
from collections.abc import Iterator

from virtual_surgeon.application.monitoring import CallStats, Monitor
from virtual_surgeon.application.ports import Conversation, TextModel, VisionModel


class _MonitoredConversation:
    def __init__(self, inner: Conversation, model: MonitoredTextModel, system_tokens: int) -> None:
        self._inner = inner
        self._model = model
        self._pending_system_tokens = system_tokens  # counted once, with the first message that reads it

    def stream(self, message: str) -> Iterator[str]:
        prompt_tokens = self._pending_system_tokens + self._model.count_tokens(message)
        self._pending_system_tokens = 0
        start = time.perf_counter()
        first: float | None = None
        chunks: list[str] = []
        error: str | None = None
        try:
            for chunk in self._inner.stream(message):
                if first is None:
                    first = (time.perf_counter() - start) * 1000
                chunks.append(chunk)
                yield chunk
        except Exception as exc:
            error = type(exc).__name__
            raise
        finally:
            output = "".join(chunks)
            self._model.monitor.record_call(CallStats(
                first_chunk_ms=first, total_ms=(time.perf_counter() - start) * 1000, prompt_tokens=prompt_tokens,
                output_tokens=self._model.count_tokens(output) if output else 0,
                turn_limit=self._model.max_turn_tokens, error=error, output=output,
            ))

    def close(self) -> None:
        self._inner.close()


class MonitoredTextModel:
    def __init__(self, inner: TextModel, monitor: Monitor) -> None:
        self._inner = inner
        self.monitor = monitor
        self.max_turn_tokens = inner.max_turn_tokens
        self.max_context_tokens = inner.max_context_tokens
        self.max_output_tokens = inner.max_output_tokens

    def start(self, system_prompt: str) -> Conversation:
        return _MonitoredConversation(self._inner.start(system_prompt), self, self._inner.count_tokens(system_prompt))

    def count_tokens(self, text: str) -> int:
        return self._inner.count_tokens(text)

    def close(self) -> None:
        close = getattr(self._inner, "close", None)
        if close is not None:
            close()


class MonitoredVisionModel:
    """Photo analysis: measured as the `photo_observer` role (it runs outside any chat turn)."""

    def __init__(self, inner: VisionModel, monitor: Monitor) -> None:
        self._inner = inner
        self.monitor = monitor

    def describe_image(self, image_jpeg: bytes, system_prompt: str, instruction: str) -> str:
        start = time.perf_counter()
        error: str | None = None
        output = ""
        try:
            output = self._inner.describe_image(image_jpeg, system_prompt, instruction)
            return output
        except Exception as exc:
            error = type(exc).__name__
            raise
        finally:
            with self.monitor.turn("photo_observer"):
                self.monitor.record_call(CallStats(
                    first_chunk_ms=None, total_ms=(time.perf_counter() - start) * 1000, prompt_tokens=0,
                    output_tokens=0, turn_limit=0, error=error, output=output,
                ))
