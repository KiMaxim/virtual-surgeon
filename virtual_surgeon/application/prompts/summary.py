"""Instructions for turning a chat into a short recovery-log entry."""

from __future__ import annotations

from collections.abc import Sequence

from virtual_surgeon.domain.records import ChatMessage

SUMMARY_SYSTEM = "You write short, factual recovery-log entries. You never add advice."


def build_summary_prompt(messages: Sequence[ChatMessage]) -> str:
    transcript = "\n".join(
        f"{'Patient' if m.role == 'user' else 'Assistant'}: {m.content}" for m in messages if m.role in ("user", "assistant")
    )
    return (
        "Summarise what the PATIENT reported in the conversation below, for their own recovery log.\n"
        "Write at most 120 words as plain-text lines (no markdown, no bullets, no bold). "
        "Include a line only if that topic came up; skip the others entirely:\n"
        "Symptoms: location, character, and trend compared with before (better / worse / same).\n"
        "Elbow and hand function.\n"
        "Mood, sleep and worries.\n"
        "Medications mentioned.\n"
        "Questions for the surgeon.\n"
        "Only include facts stated in the Patient lines. Assistant lines are context only: never copy a fact "
        "that appears only in an Assistant line. Do not add advice, diagnoses or interpretation. "
        "If the patient reported nothing medical, write: Nothing medical reported.\n\n"
        f"Conversation:\n{transcript}"
    )
