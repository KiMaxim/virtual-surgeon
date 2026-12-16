"""Cut the medical doc into heading-led sections, so each model role reads only the parts it needs."""

from __future__ import annotations

import re
from collections.abc import Sequence

_HEADING = re.compile(r"^(?=#{1,3} )", re.MULTILINE)


def sections(doc: str) -> list[str]:
    """Each section starts at a #, ## or ### heading (text before the first heading is its own section)."""
    return [sec for sec in _HEADING.split(doc) if sec]


def without(doc: str, headings: Sequence[str]) -> str:
    """The doc minus every section whose heading line starts with one of `headings`."""
    return "".join(sec for sec in sections(doc) if not sec.startswith(tuple(headings))).strip()


def only(doc: str, headings: Sequence[str]) -> str:
    """Just the sections whose heading line starts with one of `headings`, in doc order."""
    return "".join(sec for sec in sections(doc) if sec.startswith(tuple(headings))).strip()


def split_part(doc: str, part_heading: str) -> tuple[str, str]:
    """(the top-level part starting with `part_heading`, everything else), e.g. "# Part 1." vs the rest."""
    inside, outside = [], []
    current = ""
    for sec in sections(doc):
        if sec.startswith("# "):
            current = sec
        (inside if current.startswith(part_heading) else outside).append(sec)
    return "".join(inside).strip(), "".join(outside).strip()
