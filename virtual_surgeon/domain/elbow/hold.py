"""Tracks the best elbow angle the user holds steadily during a session."""

from __future__ import annotations

import statistics
from collections import deque


class BestHoldTracker:
    """Records the highest angle held still for `hold_frames` consecutive valid frames.

    A frame that fails the view checks is passed as None and restarts the hold, so a
    momentary glitch or a badly framed pose can never become the session's best.
    """

    def __init__(self, hold_frames: int = 15, max_spread_deg: float = 2.5) -> None:
        self.hold_frames = hold_frames
        self.max_spread_deg = max_spread_deg
        self.reset()

    def reset(self) -> None:
        self._window: deque[float] = deque(maxlen=self.hold_frames)
        self.best: float | None = None

    @property
    def hold_progress(self) -> float:
        return len(self._window) / self.hold_frames

    def update(self, angle: float | None) -> None:
        if angle is None:
            self._window.clear()
            return
        self._window.append(angle)
        if len(self._window) < self.hold_frames:
            return
        if max(self._window) - min(self._window) > self.max_spread_deg:
            return
        held = statistics.median(self._window)
        if self.best is None or held > self.best:
            self.best = held
