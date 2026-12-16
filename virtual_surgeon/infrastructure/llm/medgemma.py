"""MedGemma 2 E4B, run locally through LiteRT-LM (GPU). Implements ports.TextModel and ports.VisionModel."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path

import cv2
import litert_lm
import numpy as np

MAX_TOKENS = 16384  # total context (system prompt + whole chat)
# LiteRT-LM 0.20.1 on GPU silently returns an empty answer when one input turn is longer than
# ~4800 tokens (measured 2026-12-12: 4810 ok, 4816 empty), and later answers become gibberish.
# The total context can still grow past that turn by turn. Stay well below it.
MAX_TURN_TOKENS = 4400
MAX_OUTPUT_TOKENS = 600
# Phase 0: images resized to a 1024 px long side gave usable findings in ~20 s; compact JSON fits in 400 tokens.
VISION_MAX_SIDE_PX = 1024
VISION_OUTPUT_TOKENS = 400


class MedGemmaConversation:
    def __init__(self, conversation: litert_lm.Conversation, on_close: Callable[[MedGemmaConversation], None]) -> None:
        self._conversation = conversation
        self._on_close = on_close

    def close(self) -> None:
        self._conversation.close()  # idempotent in litert_lm
        self._on_close(self)

    def stream(self, message: str) -> Iterator[str]:
        for chunk in self._conversation.send_message_async(message, max_output_tokens=MAX_OUTPUT_TOKENS):
            for content in chunk.contents:
                text = getattr(content, "text", None)
                if text:
                    yield text


class MedGemmaModel:
    max_turn_tokens = MAX_TURN_TOKENS
    max_context_tokens = MAX_TOKENS
    max_output_tokens = MAX_OUTPUT_TOKENS

    def __init__(self, model_path: Path) -> None:
        if not model_path.exists():
            raise FileNotFoundError(
                f"MedGemma not found at {model_path}. Download it with the litert-lm CLI "
                "(litert-community/medgemma-2-e4b-it-litert-lm)."
            )
        litert_lm.set_min_log_severity(litert_lm.LogSeverity.ERROR)
        self._engine = litert_lm.Engine(
            str(model_path),
            backend=litert_lm.Backend.GPU(),
            vision_backend=litert_lm.Backend.GPU(),
            max_num_images=1,
            max_num_tokens=MAX_TOKENS,
        )
        # Native conversations must be deleted before their engine, or deleting them later
        # (e.g. by the garbage collector at exit) touches freed memory and segfaults.
        self._conversations: list[MedGemmaConversation] = []

    def start(self, system_prompt: str) -> MedGemmaConversation:
        conv = MedGemmaConversation(self._engine.create_conversation(system_message=system_prompt), self._forget)
        self._conversations.append(conv)
        return conv

    def count_tokens(self, text: str) -> int:
        return len(self._engine.tokenize(text))

    def describe_image(self, image_jpeg: bytes, system_prompt: str, instruction: str) -> str:
        conv = self._engine.create_conversation(system_message=system_prompt)
        try:
            message = litert_lm.Contents(
                [litert_lm.Content.ImageBytes(_model_jpeg(image_jpeg)), litert_lm.Content.Text(instruction)]
            )
            reply = conv.send_message(message, max_output_tokens=VISION_OUTPUT_TOKENS)
            return "".join(getattr(c, "text", None) or "" for c in reply.contents)
        finally:
            conv.close()  # never left alive: an open conversation at engine close segfaults

    def _forget(self, conv: MedGemmaConversation) -> None:
        if conv in self._conversations:
            self._conversations.remove(conv)

    def close(self) -> None:
        for conv in list(self._conversations):
            conv.close()
        self._engine.close()


def _model_jpeg(image_jpeg: bytes) -> bytes:
    """The size the model was tested with; the stored photo keeps its own resolution."""
    img = cv2.imdecode(np.frombuffer(image_jpeg, dtype=np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        raise ValueError("not a readable image")
    h, w = img.shape[:2]
    scale = min(1.0, VISION_MAX_SIDE_PX / max(h, w))
    if scale < 1.0:
        img = cv2.resize(img, (round(w * scale), round(h * scale)), interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 90])
    if not ok:
        raise ValueError("could not encode the image")
    return buf.tobytes()
