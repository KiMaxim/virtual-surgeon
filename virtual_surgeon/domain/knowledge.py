"""Condition packs: the medical guidance for one type of surgery, added to the core rules.

A pack is a markdown file with a small front matter block:

    ---
    id: forearm-orif
    name: Forearm fracture fixed with plates (radius and/or ulna)
    body_part: forearm
    status: original          # original (from the first patient's reviewed document) | draft (not clinically reviewed)
    measurable: elbow:extension, elbow:flexion
    ---
"""

from __future__ import annotations

from dataclasses import dataclass

PACK_STATUSES = ("original", "draft")


@dataclass(frozen=True)
class ConditionPack:
    id: str
    name: str
    body_part: str
    status: str
    measurable: tuple[tuple[str, str], ...]  # (joint, movement) pairs the camera can measure for this condition
    body: str

    @property
    def clinically_reviewed(self) -> bool:
        return self.status == "original"


def parse_pack(text: str) -> ConditionPack:
    if not text.startswith("---\n"):
        raise ValueError("a condition pack starts with a '---' front matter block")
    head, sep, body = text[4:].partition("\n---\n")
    if not sep:
        raise ValueError("the front matter block is not closed with '---'")
    fields = {}
    for line in head.splitlines():
        key, colon, value = line.partition(":")
        if colon:
            fields[key.strip()] = value.split("#", 1)[0].strip()
    for key in ("id", "name", "status"):
        if not fields.get(key):
            raise ValueError(f"the front matter needs '{key}'")
    if fields["status"] not in PACK_STATUSES:
        raise ValueError(f"status must be one of {PACK_STATUSES}, got {fields['status']!r}")
    measurable = tuple(
        (joint.strip(), movement.strip())
        for item in fields.get("measurable", "").split(",")
        if item.strip()
        for joint, _, movement in [item.partition(":")]
    )
    return ConditionPack(fields["id"], fields["name"], fields.get("body_part", ""), fields["status"], measurable, body.strip())
