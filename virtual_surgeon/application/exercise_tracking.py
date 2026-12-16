"""The camera's part of a rehab set: counting elbow reps or timing a hold while the patient exercises.

The camera worker feeds every frame's trusted elbow angle (MeasureController.on_frame); the page starts a set,
polls the count and stops it. The result is a proposal the patient confirms; the stop rules stay in SessionPlayer.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from typing import Any

from virtual_surgeon.domain.elbow.exercise import HoldTimer, RepCounter

LOST_AFTER_S = 1.0  # no trusted frame for this long: the camera has lost the arm


class ExerciseTracker:
    def __init__(self, now: Callable[[], float] = time.monotonic) -> None:
        self._lock = threading.Lock()
        self._now = now
        self._mode: str | None = None
        self._joint = "elbow"  # elbow: the elbow angle; shoulder: how far the arm is raised
        self._target: int | None = None
        self._reps: RepCounter | None = None
        self._hold: HoldTimer | None = None
        self._angle: float | None = None
        self._last_seen: float | None = None

    def start(self, mode: str, target: int | None, joint: str = "elbow") -> dict[str, Any]:
        if mode not in ("reps", "hold"):
            raise ValueError("mode must be 'reps' or 'hold'")
        if joint not in ("elbow", "shoulder"):
            raise ValueError("the camera counts elbow and shoulder exercises")
        if mode == "hold" and not target:
            raise ValueError("a hold needs its prescribed seconds")
        with self._lock:
            self._mode, self._target, self._joint = mode, target, joint
            self._reps = RepCounter(rises_first=joint == "shoulder") if mode == "reps" else None
            self._hold = HoldTimer(float(target or 0)) if mode == "hold" else None
            self._angle = self._last_seen = None
        return self.snapshot()

    def feed(self, elbow: float | None, shoulder: float | None, t: float) -> None:
        """One camera frame: the elbow angle and the arm's raise (None when the view can't be trusted)."""
        with self._lock:
            if self._mode is None:
                return
            angle = shoulder if self._joint == "shoulder" else elbow
            if self._reps is not None:
                self._reps.update(angle)
            if self._hold is not None:
                self._hold.update(angle, t)
            if angle is not None:
                self._angle, self._last_seen = angle, self._now()

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return self._state()

    def stop(self) -> dict[str, Any]:
        """The set's result, and the tracker goes idle."""
        with self._lock:
            result = self._state()
            if self._hold is not None:
                result["angle_deg"] = self._hold.mean_angle
            elif self._reps is not None:
                result["angle_deg"] = self._reps.straightest
            self._mode = None
            self._reps = self._hold = None
            return result

    def _state(self) -> dict[str, Any]:
        """Caller holds the lock."""
        seen = self._last_seen is not None and self._now() - self._last_seen <= LOST_AFTER_S
        return {
            "active": self._mode is not None,
            "mode": self._mode,
            "joint": self._joint if self._mode else None,
            "target": self._target,
            "reps": self._reps.reps if self._reps else None,
            "held_s": round(self._hold.held_s, 1) if self._hold else None,
            "done": bool(self._hold and self._hold.done) or bool(self._reps and self._target and self._reps.reps >= self._target),
            "angle": round(self._angle, 1) if self._angle is not None and seen else None,
            "seen": seen,
        }
