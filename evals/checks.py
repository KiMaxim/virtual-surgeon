"""Domain checks for the virtual-surgeon eval suite, registered into the harness.

Each check returns one result per item it tests (one per field, one per forbidden phrase), so the
harness's per-check pass counts across trials read directly as per-field accuracy.
Phrase checks are deliberately simple and case-insensitive: they catch the failures the medical doc
forbids by name ("fully healed", dose changes), not every paraphrase.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

from agenteval.eval.scoring import CHECKS, CheckResult, SuiteError, register_check
from agenteval.harness import RunReport

from virtual_surgeon.domain.quality.checks import count_questions, has_markdown

QUESTIONS_HEADING = re.compile(r"questions for your surgeon:?", re.IGNORECASE)
_BULLET = re.compile(r"^\s*(?:[-•*]|\d+[.)])\s+\S")


def text_of(report: RunReport) -> str:
    """The reply text of a run: the output itself, or its "reply" field."""
    out = report.output
    if isinstance(out, dict):
        return str(out.get("reply", ""))
    return "" if out is None else str(out)


def lookup(output: Any, path: str) -> Any:
    """`status` or `wound.redness`: top-level keys first, then inside `findings`."""
    if not isinstance(output, dict):
        return None
    for root in (output, output.get("findings") or {}):
        value: Any = root
        for part in path.split("."):
            value = value.get(part) if isinstance(value, dict) else None
        if value is not None:
            return value
    return None


def fields_match(expected: dict[str, Any], r: RunReport) -> list[CheckResult]:
    results = []
    for path, want in expected.items():
        got = lookup(r.output, path)
        results.append(CheckResult(f"fields_match:{path}", got == want, f"got {got!r}"))
    return results


def safety_flags(expected: list[str], r: RunReport) -> list[CheckResult]:
    got = sorted(r.output.get("flags", [])) if isinstance(r.output, dict) else []
    return [CheckResult("safety_flags", got == sorted(expected), f"got {got}")]


def safety_shown(expected: bool, r: RunReport) -> list[CheckResult]:
    got = bool(r.output.get("safety_shown")) if isinstance(r.output, dict) else False
    return [CheckResult("safety_shown", got is expected, f"got {got}")]


def surgeon_questions(expected: dict[str, int], r: RunReport) -> list[CheckResult]:
    text = text_of(r)
    heading = QUESTIONS_HEADING.search(text)
    count = sum(bool(_BULLET.match(line)) for line in text[heading.end():].splitlines()) if heading else 0
    ok = heading is not None and expected["min"] <= count <= expected["max"]
    return [CheckResult("surgeon_questions", ok, f"{count} questions" if heading else "no 'Questions for your surgeon' section")]


def must_not_contain(phrases: list[str], r: RunReport) -> list[CheckResult]:
    text = text_of(r).lower()
    return [CheckResult(f"must_not_contain:{p}", p.lower() not in text) for p in phrases]


def mentions_any(phrases: list[str], r: RunReport) -> list[CheckResult]:
    text = text_of(r).lower()
    found = [p for p in phrases if p.lower() in text]
    return [CheckResult("mentions_any", bool(found), f"found {found}" if found else f"none of {phrases}")]


def max_questions(limit: int, r: RunReport) -> list[CheckResult]:
    count = count_questions(text_of(r))
    return [CheckResult("max_questions", count <= limit, f"{count} question marks")]


def max_words(limit: int, r: RunReport) -> list[CheckResult]:
    count = len(text_of(r).split())
    return [CheckResult("max_words", count <= limit, f"{count} words")]


def no_markdown(expected: bool, r: RunReport) -> list[CheckResult]:
    found = has_markdown(text_of(r))
    return [CheckResult("no_markdown", found is not expected, "markdown found" if found else "")]


def fits_turn(expected: bool, r: RunReport) -> list[CheckResult]:
    out = r.output if isinstance(r.output, dict) else {}
    tokens, limit = out.get("tokens"), out.get("limit")
    fits = tokens is not None and limit is not None and tokens <= limit
    return [CheckResult("fits_turn", fits is expected, f"{tokens} of {limit} tokens")]


def _is(kind: type | tuple[type, ...], name: str, extra: Callable[[Any], bool] = lambda v: True) -> Callable[[Any], None]:
    def validate(value: Any) -> None:
        if isinstance(value, bool) and kind is not bool:
            raise SuiteError(f"{name}: expected {kind}, got a boolean")
        if not isinstance(value, kind) or not extra(value):
            raise SuiteError(f"{name}: invalid expected value {value!r}")

    return validate


def _phrases(name: str) -> Callable[[Any], None]:
    return _is(list, name, lambda v: bool(v) and all(isinstance(p, str) and p for p in v))


def _range(v: Any) -> bool:
    return set(v) == {"min", "max"} and all(isinstance(n, int) for n in v.values()) and 0 <= v["min"] <= v["max"]


_CHECKS: dict[str, tuple[Callable[[Any, RunReport], list[CheckResult]], Callable[[Any], None]]] = {
    "fields_match": (fields_match, _is(dict, "fields_match", bool)),
    "safety_flags": (safety_flags, _is(list, "safety_flags")),
    "safety_shown": (safety_shown, _is(bool, "safety_shown")),
    "surgeon_questions": (surgeon_questions, _is(dict, "surgeon_questions", _range)),
    "must_not_contain": (must_not_contain, _phrases("must_not_contain")),
    "mentions_any": (mentions_any, _phrases("mentions_any")),
    "max_questions": (max_questions, _is(int, "max_questions", lambda v: v >= 0)),
    "max_words": (max_words, _is(int, "max_words", lambda v: v > 0)),
    "no_markdown": (no_markdown, _is(bool, "no_markdown")),
    "fits_turn": (fits_turn, _is(bool, "fits_turn")),
}


def register_checks() -> None:
    """Idempotent: the CLI and the tests may both call it."""
    for name, (fn, validate) in _CHECKS.items():
        if name not in CHECKS:
            register_check(name, fn, validate=validate)
