"""Deterministic red flags in the camera observer's findings (medical doc, "Red Flags" and
"Wound and Suture Assessment Protocol"). A photo can mislead, so the wording admits that and asks
the patient to confirm, but a flag is never suppressed: when unsure, escalate.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from virtual_surgeon.domain.observation import Findings
from virtual_surgeon.domain.safety.text_rules import SafetyFlag


@dataclass(frozen=True)
class VisualSafetyResult:
    flags: set[SafetyFlag] = field(default_factory=set)
    matched: list[str] = field(default_factory=list)

    def response(self) -> str | None:
        if not self.matched:
            return None
        return (
            f"The photo may show {', '.join(self.matched)}. A photo can mislead, so please look at it yourself. "
            "If you see this, or you're unsure, it needs to be checked today, not at your next routine visit: "
            "contact your surgeon or the hospital now. If it is getting worse quickly, or your fingers are cold, "
            "pale or blue, go to the emergency department or call your local emergency number."
        )


def check_findings(findings: Findings) -> VisualSafetyResult:
    """`findings` should be normalized first, so a hidden or non-skin finding can't count."""
    matched: list[str] = []
    w, h = findings.wound, findings.hand
    if w.visible:
        if w.redness == "beyond_edges":
            matched.append("redness spreading beyond the wound edges")
        if w.discharge == "pus_like":
            matched.append("pus-like discharge")
        if w.discharge == "bloody":
            matched.append("bloody discharge")
        if w.edges == "gaping":
            matched.append("wound edges that look open")
        if w.swelling == "marked":
            matched.append("marked swelling")
    if h.visible:
        if h.finger_colour in ("pale", "bluish", "dusky"):
            matched.append(f"{h.finger_colour} fingers")
        if h.swelling == "marked" and "marked swelling" not in matched:
            matched.append("marked swelling")
    return VisualSafetyResult(flags={SafetyFlag.ARM_URGENT} if matched else set(), matched=matched)
