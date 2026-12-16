"""Counting elbow reps and timing holds from the camera's trusted angle (180 deg = straight, see geometry.py).

Frames the view checks reject arrive as None and never move a count. These numbers are proposals: the patient
confirms them with the set's pain score, and the stop rules (domain/rehab.py) still decide whether the session goes on.
"""

from __future__ import annotations

import statistics

MIN_REP_AMPLITUDE_DEG = 20.0  # a bend and a straighten of at least this much; a tremor or jitter never counts
HOLD_TOLERANCE_DEG = 6.0  # a hold stays a hold within this much of where it began
MAX_FRAME_GAP_S = 0.5  # a longer gap between frames (the camera stalled) is not counted as holding


class RepCounter:
    """One rep = the elbow bends at least `min_amplitude` from its straightest point, then straightens back at least
    as much. A rep is counted when it comes back, so a bend that is still held is not yet a rep.

    `rises_first` counts the other way round, for an angle that grows during the movement and comes back down (a
    shoulder raise: arm up, then down)."""

    def __init__(self, min_amplitude: float = MIN_REP_AMPLITUDE_DEG, rises_first: bool = False) -> None:
        self.min_amplitude = min_amplitude
        self._sign = -1.0 if rises_first else 1.0
        self.reps = 0
        self.straightest: float | None = None  # the largest angle seen this set
        self.deepest: float | None = None  # the smallest angle seen this set
        self._high: float | None = None
        self._low: float | None = None
        self._bent = False

    def update(self, angle: float | None) -> None:
        if angle is None:
            return
        self.straightest = angle if self.straightest is None else max(self.straightest, angle)
        self.deepest = angle if self.deepest is None else min(self.deepest, angle)
        angle *= self._sign
        if not self._bent:
            self._high = angle if self._high is None else max(self._high, angle)
            if self._high - angle >= self.min_amplitude:
                self._bent, self._low = True, angle
        else:
            self._low = angle if self._low is None else min(self._low, angle)
            if angle - self._low >= self.min_amplitude:
                self.reps += 1
                self._bent, self._high = False, angle


class HoldTimer:
    """Seconds the elbow is held still (within `tolerance` of where the hold began), up to `target_s`.

    Moving or leaving the view pauses the timer; the next steady position starts a new reference and the seconds
    already held stay. `mean_angle` is the average angle during the counted time.
    """

    def __init__(self, target_s: float, tolerance_deg: float = HOLD_TOLERANCE_DEG) -> None:
        self.target_s = target_s
        self.tolerance_deg = tolerance_deg
        self.held_s = 0.0
        self._ref: float | None = None
        self._last_t: float | None = None
        self._angles: list[float] = []

    @property
    def done(self) -> bool:
        return self.held_s >= self.target_s

    @property
    def mean_angle(self) -> float | None:
        return statistics.fmean(self._angles) if self._angles else None

    def update(self, angle: float | None, t: float) -> None:
        if self.done:
            return
        if angle is None:
            self._ref = self._last_t = None
            return
        if self._ref is None or self._last_t is None or abs(angle - self._ref) > self.tolerance_deg:
            self._ref, self._last_t = angle, t  # a new steady position starts here
            return
        gap = t - self._last_t
        self._last_t = t
        if 0 < gap <= MAX_FRAME_GAP_S:
            self.held_s = min(self.target_s, self.held_s + gap)
            self._angles.append(angle)
