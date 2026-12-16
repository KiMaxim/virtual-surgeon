"""Measurement session state shared by the camera thread and the UI (thread-safe).

Holds which arm is measured, the personal target, the latest frame result, and the
save / reset / switch-arm actions.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from virtual_surgeon.application.ports import MeasurementRepository, PatientRepository
from virtual_surgeon.domain.care import Agent, CareKind
from virtual_surgeon.domain.elbow.analyzer import FrameAnalyzer, FrameResult
from virtual_surgeon.domain.elbow.checks import MIN_VISIBILITY, ArmObservation, FrameStats
from virtual_surgeon.domain.elbow.geometry import FULL_EXTENSION_DEG, shoulder_angle
from virtual_surgeon.domain.facts import Source
from virtual_surgeon.domain.records import SIDES, Measurement

if TYPE_CHECKING:
    from virtual_surgeon.application.care_record import CareRecord

START_STATUS = "Hold your arm as straight as is comfortable. Never force it."
CHOOSE_SIDE = "Choose which arm was operated (top of the page) to start measuring"


class MeasureController:
    def __init__(
        self, patients: PatientRepository, measurements: MeasurementRepository, care: CareRecord | None = None
    ) -> None:
        """`care`: the shared record; a saved reading is written there for the agents."""
        patient = patients.get_or_create()
        self._patients = patients
        self._measurements = measurements
        self._care = care
        self._patient_id = patient.id
        self._operated: str | None = patient.operated_side  # None until the patient chooses
        self._target = patient.extension_target_deg or FULL_EXTENSION_DEG
        history = measurements.history(patient.id, "operated")
        self._last: Measurement | None = history[-1] if history else None
        self._lock = threading.Lock()
        self.on_frame: Callable[[float | None, float | None, float], None] | None = None  # (elbow, shoulder raise, t)
        self._arm = "operated"
        self._analyzer: FrameAnalyzer | None = None
        self._start_measuring("Starting camera...")
        self.status = START_STATUS if self._operated else CHOOSE_SIDE

    @property
    def side(self) -> str | None:
        """The side being measured right now, or None while the operated side is unknown."""
        if self._operated is None:
            return None
        if self._arm == "operated":
            return self._operated
        return "left" if self._operated == "right" else "right"

    def _start_measuring(self, message: str) -> None:
        """Caller holds the lock (or is __init__). Fresh analyzer for the current side."""
        side = self.side
        self._analyzer = None if side is None else FrameAnalyzer(side=side, target_deg=self._target)
        self._result = FrameResult(angle=None, deficit=None, issues=[message if side else CHOOSE_SIDE])

    def set_operated_side(self, side: str) -> None:
        if side not in SIDES:
            raise ValueError(f"side must be 'left' or 'right', got {side!r}")
        self._patients.set_operated_side(self._patient_id, side)
        with self._lock:
            self._operated = side
            self._arm = "operated"
            self._start_measuring("Measuring...")
            healthy = "left" if side == "right" else "right"
            self.status = f"Operated arm: {side}. Your {healthy} arm is the healthy one."

    def process(self, obs: ArmObservation | None, stats: FrameStats, t: float) -> FrameResult:
        with self._lock:
            if self._analyzer is None:
                return self._result
            self._result = self._analyzer.process(obs, stats, t)
            result = self._result
        if self.on_frame is not None:
            # the rehab session's rep counter or hold timer; None = a frame the view checks rejected
            self.on_frame(result.angle, _raise_angle(obs) if result.angle is not None else None, t)
        return result

    def save(self) -> str:
        with self._lock:
            best = self._result.best
            side = self.side
            if side is None:
                self.status = CHOOSE_SIDE
            elif best is None:
                self.status = "Nothing to save yet: hold your arm still until the reading is captured"
            elif self._arm == "operated":
                saved = self._measurements.add(self._patient_id, "operated", side, best, self._target)
                self._last = saved
                self.status = f"Saved: {saved.angle_deg:.1f}°, {saved.deficit_deg:.1f}° left to straight"
                if self._care is not None:
                    self._care.record(
                        CareKind.MEASUREMENT, Agent.SYSTEM, Source.CV_OBSERVED,
                        f"Elbow reading saved: {saved.deficit_deg:.0f}° short of straight (camera estimate).",
                        data={"angle_deg": round(saved.angle_deg, 1), "deficit_deg": round(saved.deficit_deg, 1)},
                        ref=("elbow_measurements", saved.id),
                    )
            else:
                self._measurements.add(self._patient_id, "healthy", side, best, FULL_EXTENSION_DEG)
                self._patients.set_extension_target(self._patient_id, best)
                self._target = best
                self.status = f"Healthy arm saved: your personal 'straight' is now {best:.1f}°"
            return self.status

    def reset(self) -> None:
        with self._lock:
            if self._analyzer is not None:
                self._analyzer.reset()
            self.status = "Session best cleared"

    def toggle_arm(self) -> None:
        with self._lock:
            if self._operated is None:
                self.status = CHOOSE_SIDE
                return
            self._arm = "healthy" if self._arm == "operated" else "operated"
            self._start_measuring("Switching arm...")
            self.status = f"Now measuring your {self._arm} ({self.side}) arm"

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            r = self._result
            return {
                "operated_side": self._operated,
                "arm": self._arm,
                "side": self.side,
                "target": self._target,
                "angle": r.angle,
                "deficit": r.deficit,
                "best": r.best,
                "best_deficit": r.best_deficit,
                "hold_progress": r.hold_progress,
                "issues": list(r.issues),
                "facing_known": r.facing_known,
                "status": self.status,
                "last": None
                if self._last is None
                else {
                    "date": self._last.measured_at.isoformat(),
                    "angle": self._last.angle_deg,
                    "deficit": self._last.deficit_deg,
                },
            }

    def live_context(self) -> str | None:
        """One line for the chat model describing the current, unsaved camera session."""
        with self._lock:
            r = self._result
            if r.best is None or r.best_deficit is None:
                return None
            return (
                f"Live camera right now (approximate, not saved): measuring the {self._arm} ({self.side}) arm, "
                f"session best {r.best:.1f} deg, {r.best_deficit:.1f} deg short of a target of {self._target:.1f} deg."
            )


def _raise_angle(obs: ArmObservation | None) -> float | None:
    """How far the arm is raised (hip-shoulder-elbow), when the hip is clearly in view."""
    if obs is None or obs.hip is None or obs.hip.visibility < MIN_VISIBILITY:
        return None
    return shoulder_angle((obs.hip.x, obs.hip.y), (obs.shoulder.x, obs.shoulder.y), (obs.elbow.x, obs.elbow.y))
