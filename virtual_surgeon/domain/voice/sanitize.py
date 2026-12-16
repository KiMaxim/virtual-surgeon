"""Text the voice may speak: plain, short sentences with no markup (medical doc, "Voice Mode").

Every spoken string goes through `speakable` first, whatever voice reads it. It never changes the
meaning: it drops what can't be said (markdown, links, app notes), says symbols as words, and splits
long sentences so one instruction comes at a time.
"""

from __future__ import annotations

import re

MAX_WORDS = 22

_HEADING = re.compile(r"^\s*#{1,6}\s*")
_BULLET = re.compile(r"^\s*(?:[-•*]|\d+[.)])(?:\s+|$)")
_NOTE = re.compile(r"\[[^\]]*\]")  # "[Camera observation ...]" and similar notes for the model
_URL = re.compile(r"(?:\s+(?:at|on))?\s*(?:https?://|www\.)\S+", re.IGNORECASE)
_EMPHASIS = re.compile(r"(\*\*|__|\*|_|`)(.+?)\1")
# A heading mark left inside a line, and any stray markup character, is never read aloud.
_INLINE_HEADING = re.compile(r"(?:^|(?<=\s))#{1,6}\s+")
_STRAY_MARKUP = re.compile(r"[*#`]+")
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")
_CLAUSE_END = re.compile(r"(?<=[,;:])\s+")

_WORDS_FOR_SYMBOLS = [
    (re.compile(r"\be\.g\.\s*", re.IGNORECASE), "for example "),
    (re.compile(r"\bi\.e\.\s*", re.IGNORECASE), "that is "),
    (re.compile(r"(\d)\s*°"), r"\1 degrees"),
    (re.compile(r"°"), " degrees"),
    (re.compile(r"(?<![\d-])(\d{1,3})\s*[–—-]\s*(\d{1,3})(?![\d-])"), r"\1 to \2"),  # ranges, not dates
    (re.compile(r"\b(\d+)\s*/\s*10\b"), r"\1 out of 10"),
    (re.compile(r"\b(\d+)\s*x\b"), r"\1 times"),
    (re.compile(r"\bx\s*(\d+)\b"), r"\1 times"),
    (re.compile(r"(\d)\s*%"), r"\1 percent"),
    (re.compile(r"~\s*"), "about "),
    (re.compile(r"\s*&\s*"), " and "),
]


def speakable(text: str) -> list[str]:
    """The sentences to speak, in order."""
    sentences: list[str] = []
    for unit in _units(text):
        for sentence in _SENTENCE_END.split(_clean(unit)):
            sentences.extend(_short(_finish(sentence)))
    return [s for s in sentences if any(ch.isalnum() for ch in s)]


def _units(text: str) -> list[str]:
    """Headings and list items stand alone; other lines join into paragraphs."""
    units: list[str] = []
    paragraph: list[str] = []
    for line in text.splitlines():
        if _HEADING.match(line) or _BULLET.match(line):
            units.append(" ".join(paragraph))
            paragraph = []
            units.append(_BULLET.sub("", _HEADING.sub("", line)))
        elif line.strip():
            paragraph.append(line.strip())
        else:
            units.append(" ".join(paragraph))
            paragraph = []
    units.append(" ".join(paragraph))
    return units


def _clean(unit: str) -> str:
    unit = _URL.sub("", _NOTE.sub("", unit))
    previous = None
    while previous != unit:  # nested emphasis like **_word_**
        previous, unit = unit, _EMPHASIS.sub(r"\2", unit)
    for pattern, words in _WORDS_FOR_SYMBOLS:
        unit = pattern.sub(words, unit)
    unit = _STRAY_MARKUP.sub("", _INLINE_HEADING.sub(". ", unit))
    return " ".join(unit.split())


def _finish(sentence: str) -> str:
    sentence = sentence.strip().rstrip(":;,").strip()
    if sentence and sentence[-1] not in ".!?":
        sentence += "."
    return sentence


def _short(sentence: str) -> list[str]:
    """Split a long sentence at commas or semicolons into pieces of at most MAX_WORDS words."""
    if len(sentence.split()) <= MAX_WORDS:
        return [sentence]
    pieces: list[str] = []
    current: list[str] = []
    for clause in _CLAUSE_END.split(sentence):
        words = clause.split()
        if current and len(current) + len(words) > MAX_WORDS:
            pieces.append(" ".join(current))
            current = []
        current.extend(words)
        while len(current) > MAX_WORDS:  # one clause longer than the limit: split it by words
            pieces.append(" ".join(current[:MAX_WORDS]))
            current = current[MAX_WORDS:]
    if current:
        pieces.append(" ".join(current))
    return [_finish(p) for p in pieces]
