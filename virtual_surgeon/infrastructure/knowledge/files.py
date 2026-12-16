"""The shipped medical knowledge, read from `virtual_surgeon/knowledge/` (core rules + one pack per surgery)."""

from __future__ import annotations

from pathlib import Path

from virtual_surgeon.domain.knowledge import ConditionPack, parse_pack

KNOWLEDGE_DIR = Path(__file__).resolve().parents[2] / "knowledge"


class FileKnowledgeBase:
    def __init__(self, root: Path = KNOWLEDGE_DIR) -> None:
        self._root = root

    def core(self) -> str:
        return (self._root / "core.md").read_text(encoding="utf-8")

    def packs(self) -> list[ConditionPack]:
        return [parse_pack(p.read_text(encoding="utf-8")) for p in sorted((self._root / "conditions").glob("*.md"))]

    def pack(self, condition_id: str | None) -> ConditionPack | None:
        return next((p for p in self.packs() if p.id == condition_id), None)
