"""Model ports that report each call to the eval harness as an LLM span (latency, tokens, output).

They wrap the app's `TextModel` / `VisionModel` ports the way `infrastructure/llm/gate.py` does, so
the roles under test run unchanged. The recorder of the run in progress is found through a context
variable, because the roles are built once but every eval run has its own recorder.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

from agenteval.recorder import RunRecorder

from virtual_surgeon.application.ports import Conversation, TextModel, VisionModel

MODEL_NAME = "medgemma-2-e4b"

_recorder: ContextVar[RunRecorder | None] = ContextVar("eval_recorder", default=None)


@contextmanager
def recording(rec: RunRecorder) -> Iterator[None]:
    token = _recorder.set(rec)
    try:
        yield
    finally:
        _recorder.reset(token)


class TracedConversation:
    def __init__(self, inner: Conversation, model: TextModel, system_tokens: int) -> None:
        self._inner = inner
        self._model = model
        self._pending_system_tokens = system_tokens  # counted once, with the first turn that reads it

    def stream(self, message: str) -> Iterator[str]:
        rec = _recorder.get()
        if rec is None:
            yield from self._inner.stream(message)
            return
        with rec.llm_call(model=MODEL_NAME) as call:
            call.input_tokens = self._model.count_tokens(message) + self._pending_system_tokens
            self._pending_system_tokens = 0
            chunks: list[str] = []
            for chunk in self._inner.stream(message):
                chunks.append(chunk)
                yield chunk
            call.output = "".join(chunks)
            call.output_tokens = self._model.count_tokens(call.output)

    def close(self) -> None:
        self._inner.close()


class TracedTextModel:
    def __init__(self, inner: TextModel) -> None:
        self._inner = inner
        self.max_turn_tokens = inner.max_turn_tokens
        self.max_context_tokens = inner.max_context_tokens
        self.max_output_tokens = inner.max_output_tokens

    def start(self, system_prompt: str) -> Conversation:
        return TracedConversation(self._inner.start(system_prompt), self._inner, self._inner.count_tokens(system_prompt))

    def count_tokens(self, text: str) -> int:
        return self._inner.count_tokens(text)


class TracedVisionModel:
    def __init__(self, inner: VisionModel, counter: TextModel) -> None:
        self._inner = inner
        self._counter = counter  # the image's own tokens aren't countable here; text tokens are

    def describe_image(self, image_jpeg: bytes, system_prompt: str, instruction: str) -> str:
        rec = _recorder.get()
        if rec is None:
            return self._inner.describe_image(image_jpeg, system_prompt, instruction)
        with rec.llm_call(model=MODEL_NAME) as call:
            call.input_tokens = self._counter.count_tokens(system_prompt) + self._counter.count_tokens(instruction)
            call.output = self._inner.describe_image(image_jpeg, system_prompt, instruction)
            call.output_tokens = self._counter.count_tokens(call.output)
        return call.output
