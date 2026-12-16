"""The first-launch intro's words: fixed app text, the same for every patient, with nothing about them in it.

Because it holds no patient data, the intro may be spoken by the outside voice without the call's consent box
(application/voice.AppLineSpeech allows exactly these sentences and nothing else).
"""

from __future__ import annotations

from virtual_surgeon.domain.voice.sanitize import speakable

INTRO = (
    "Hello. I'm virtual-surgeon, an AI recovery assistant.",
    "I'm not your surgeon, and I don't replace them.",
    "I never diagnose, I never change your medicines, and I can't check bone healing, implants or nerves.",
    "I can explain your medical reports in plain words, guide the exercises your surgeon or physiotherapist "
    "prescribed, and measure how your joint moves over time.",
    "If something you tell me sounds urgent, I'll say so straight away and tell you who to contact.",
    "Let's start with your reports: a discharge letter, a radiology report, or a physio sheet.",
)


def intro_sentences() -> list[str]:
    """The intro as the voice says it: short sentences, one at a time."""
    return speakable(" ".join(INTRO))
