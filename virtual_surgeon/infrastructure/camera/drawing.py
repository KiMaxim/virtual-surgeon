"""Arm overlay drawing shared by the desktop window and the web stream (OpenCV only, no MediaPipe)."""

from __future__ import annotations

import cv2
import numpy as np

from virtual_surgeon.domain.elbow.checks import ArmObservation

GREEN, AMBER = (80, 200, 80), (0, 190, 255)


def _mirror(x: float, width: int) -> int:
    return int(round(width - 1 - x))


def draw_arm(view: np.ndarray, obs: ArmObservation | None, ok: bool) -> None:
    if obs is None:
        return
    w = view.shape[1]
    pts = [(_mirror(p.x, w), int(p.y)) for p in (obs.shoulder, obs.elbow, obs.wrist)]
    colour = GREEN if ok else AMBER
    cv2.line(view, pts[0], pts[1], colour, 4, cv2.LINE_AA)
    cv2.line(view, pts[1], pts[2], colour, 4, cv2.LINE_AA)
    for p in pts:
        cv2.circle(view, p, 8, colour, -1, cv2.LINE_AA)
