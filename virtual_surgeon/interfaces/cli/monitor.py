"""python -m virtual_surgeon monitor: the observer's report, for developers (never shown to patients)."""

from __future__ import annotations

from typing import Any


def _seconds(ms: float | None) -> str:
    return "–" if ms is None else f"{ms / 1000:.1f} s"


def format_report(report: dict[str, dict[str, Any]]) -> str:
    if not report:
        return "No agent activity recorded yet."
    lines = []
    for role in sorted(report):
        r = report[role]
        fill = r.get("max_turn_fill")
        lines.append(f"{role}: {r.get('turns', 0)} turns, {r.get('calls', 0)} model calls")
        lines.append(f"  reply time p50 {_seconds(r.get('total_ms_p50'))}, p95 {_seconds(r.get('total_ms_p95'))}; "
                     f"first words p50 {_seconds(r.get('first_chunk_ms_p50'))}")
        lines.append(f"  largest input: {'–' if fill is None else f'{fill:.0%} of the turn limit'}; "
                     f"{r.get('empty_replies', 0)} empty, {r.get('errors', 0)} errors")
        findings = r.get("findings") or {}
        if findings:
            lines.append("  findings:")
            for name, count in sorted(findings.items(), key=lambda kv: -kv[1]):
                lines.append(f"    {name}  {count}")
        else:
            lines.append("  findings: none")
    return "\n".join(lines)
