"""The observer's store: SQLite tables for reports, mirrored to a private JSONL file for developers.

Only numbers, rule names and references are written; the turn's text never reaches either.
"""

from __future__ import annotations

import json
import logging
import logging.handlers
import statistics
from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import asdict, replace
from datetime import datetime
from pathlib import Path
from typing import Any

from sqlalchemy import select

from virtual_surgeon.domain.monitoring import AgentTurn, Finding, ModelCall
from virtual_surgeon.infrastructure.persistence.database import Database
from virtual_surgeon.infrastructure.persistence.orm import AgentCallRow, AgentFindingRow, AgentTurnRow


def _jsonl_logger(path: Path) -> logging.Logger:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch(mode=0o600, exist_ok=True)
    path.chmod(0o600)
    logger = logging.getLogger(f"virtual_surgeon.agents.{path}")
    logger.propagate = False  # never to the terminal or the main log
    logger.setLevel(logging.INFO)
    if not logger.handlers:
        handler = logging.handlers.RotatingFileHandler(path, maxBytes=1_000_000, backupCount=3, encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(message)s"))
        logger.addHandler(handler)
    return logger


class SqlMonitorStore:
    def __init__(self, db: Database, jsonl_path: Path) -> None:
        self._sessions = db.sessions
        self._jsonl = _jsonl_logger(jsonl_path)

    def _mirror(self, kind: str, record: dict[str, Any]) -> None:
        self._jsonl.info(json.dumps({"kind": kind, **record}, default=str, sort_keys=True))
        for handler in self._jsonl.handlers:
            handler.flush()

    def add_turn(self, turn: AgentTurn) -> AgentTurn:
        with self._sessions.begin() as s:
            row = AgentTurnRow(
                role=turn.role, started_at=turn.started_at, ended_at=turn.ended_at, ref_table=turn.ref_table,
                ref_id=turn.ref_id, reply_chars=turn.reply_chars, warning_shown=turn.warning_shown,
            )
            s.add(row)
            s.flush()
            saved = replace(turn, id=row.id)
        self._mirror("turn", asdict(saved))
        return saved

    def add_call(self, call: ModelCall) -> None:
        with self._sessions.begin() as s:
            s.add(AgentCallRow(**asdict(call)))
        self._mirror("call", asdict(call))

    def add_findings(self, findings: Sequence[Finding]) -> None:
        if not findings:
            return
        with self._sessions.begin() as s:
            for f in findings:
                s.add(AgentFindingRow(**asdict(f), created_at=datetime.now()))
        for f in findings:
            self._mirror("finding", asdict(f))

    def dump(self) -> list[dict[str, Any]]:
        """Every stored row, for tests and the developer report."""
        out: list[dict[str, Any]] = []
        with self._sessions() as s:
            for model in (AgentTurnRow, AgentCallRow, AgentFindingRow):
                for row in s.scalars(select(model)):
                    out.append({c.name: getattr(row, c.name) for c in model.__table__.columns})
        return out

    def report(self, since: datetime | None = None) -> dict[str, dict[str, Any]]:
        """Per role: turns, calls, latency, token headroom, empty replies and findings by type."""
        with self._sessions() as s:
            turns = list(s.scalars(select(AgentTurnRow).where(AgentTurnRow.started_at >= (since or datetime.min))))
            ids = {t.id for t in turns}
            calls = [c for c in s.scalars(select(AgentCallRow)) if c.turn_id in ids]
            findings = [f for f in s.scalars(select(AgentFindingRow)) if f.turn_id in ids]
        by_role: dict[str, dict[str, Any]] = defaultdict(dict)
        for t in turns:
            by_role[t.role].setdefault("turns", 0)
            by_role[t.role]["turns"] += 1
        for role, data in by_role.items():
            mine = [c for c in calls if c.role == role]
            totals = [c.total_ms for c in mine]
            firsts = [c.first_chunk_ms for c in mine if c.first_chunk_ms is not None]
            headroom = [c.prompt_tokens / c.turn_limit for c in mine if c.turn_limit]
            data.update(
                calls=len(mine),
                total_ms_p50=round(statistics.median(totals)) if totals else None,
                total_ms_p95=round(sorted(totals)[int(0.95 * (len(totals) - 1))]) if totals else None,
                first_chunk_ms_p50=round(statistics.median(firsts)) if firsts else None,
                max_turn_fill=round(max(headroom), 2) if headroom else None,
                empty_replies=sum(c.empty for c in mine),
                errors=sum(c.error is not None for c in mine),
                findings=dict(Counter(f"{f.category}:{f.rule}" for f in findings if f.role == role)),
            )
        return dict(by_role)
