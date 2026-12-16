"""Per-frame pipeline: quality checks -> elbow angle -> smoothing -> best steady hold.

A number is only produced when every check passes; otherwise the user gets a hint instead.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from virtual_surgeon.domain.elbow.checks import MIN_VISIBILITY, ArmObservation, FrameStats, check_frame, check_view
from virtual_surgeon.domain.elbow.geometry import (
    FULL_EXTENSION_DEG,
    Facing,
    elbow_angle,
    extension_deficit,
    facing_from_profile,
)
from virtual_surgeon.domain.elbow.hold import BestHoldTracker
from virtual_surgeon.domain.elbow.smoothing import OneEuroFilter


@dataclass(frozen=True)
class FrameResult:
    angle: float | None  # smoothed interior angle; None when the view can't be trusted
    deficit: float | None
    issues: list[str] = field(default_factory=list)
    best: float | None = None
    best_deficit: float | None = None
    hold_progress: float = 0.0
    facing_known: bool = False


class FrameAnalyzer:
    def __init__(self, side: str, target_deg: float = FULL_EXTENSION_DEG) -> None:
        self.side = side
        self.target_deg = target_deg
        self._smoother = OneEuroFilter()
        self._tracker = BestHoldTracker()

    def reset(self) -> None:
        self._smoother.reset()
        self._tracker.reset()

    def process(self, obs: ArmObservation | None, stats: FrameStats, t: float) -> FrameResult:
        facing = _facing(obs)
        raw = None
        if obs is not None:
            raw = elbow_angle(
                (obs.shoulder.x, obs.shoulder.y), (obs.elbow.x, obs.elbow.y), (obs.wrist.x, obs.wrist.y), facing
            )

        issues = check_frame(stats) + check_view(obs, raw, self.side)
        angle = None
        if issues or raw is None:
            self._smoother.reset()
            self._tracker.update(None)
        else:
            angle = self._smoother(raw, t)
            self._tracker.update(angle)

        best = self._tracker.best
        return FrameResult(
            angle=angle,
            deficit=None if angle is None else extension_deficit(angle, self.target_deg),
            issues=issues,
            best=best,
            best_deficit=None if best is None else extension_deficit(best, self.target_deg),
            hold_progress=self._tracker.hold_progress,
            facing_known=facing is not Facing.UNKNOWN,
        )


def _facing(obs: ArmObservation | None) -> Facing:
    if obs is None or obs.nose.visibility < MIN_VISIBILITY or obs.ear.visibility < MIN_VISIBILITY:
        return Facing.UNKNOWN
    return facing_from_profile(obs.nose.x, obs.ear.x)
