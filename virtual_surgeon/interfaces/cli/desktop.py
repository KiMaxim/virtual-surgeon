"""Camera window: live elbow angle, degrees left to straight, save to history.

Keys: S save session best · H switch operated/healthy arm · R reset best · Q quit.
"""

from __future__ import annotations

import time
from datetime import datetime

import cv2
import numpy as np

from virtual_surgeon import bootstrap
from virtual_surgeon.application.measuring import MeasureController
from virtual_surgeon.config import Settings
from virtual_surgeon.domain.elbow.analyzer import FrameResult
from virtual_surgeon.infrastructure.camera.drawing import draw_arm
from virtual_surgeon.infrastructure.camera.frame_stats import frame_stats
from virtual_surgeon.infrastructure.camera.opencv_source import open_camera
from virtual_surgeon.infrastructure.camera.pose_mediapipe import MediaPipePoseEstimator

WINDOW = "Elbow tracker"
FONT = cv2.FONT_HERSHEY_SIMPLEX  # OpenCV 5 renders this with a Unicode font, so "°" works
GREEN, AMBER, WHITE, GREY, BLACK = (80, 200, 80), (0, 190, 255), (255, 255, 255), (170, 170, 170), (0, 0, 0)


def run(settings: Settings, repos: bootstrap.Repositories) -> None:
    ctrl = MeasureController(repos.patients, repos.measurements)
    cap = open_camera(settings.camera_index)
    start = time.monotonic()
    try:
        with MediaPipePoseEstimator(settings.pose_model_path, settings.pose_model_cpu_path) as estimator:
            while True:
                ok, frame = cap.read()
                if not ok:
                    break
                now = time.monotonic() - start
                side = ctrl.side
                obs = None if side is None else estimator.detect(frame, timestamp_ms=int(now * 1000), side=side)
                result = ctrl.process(obs, frame_stats(frame), t=now)

                view = cv2.flip(frame, 1)  # mirror for display only; measurement used the raw frame
                draw_arm(view, obs, ok=not result.issues)
                _draw_panel(view, ctrl.snapshot(), result)
                cv2.imshow(WINDOW, view)

                key = cv2.waitKey(1) & 0xFF
                if key in (ord("q"), 27):
                    break
                if key == ord("r"):
                    ctrl.reset()
                elif key == ord("h"):
                    ctrl.toggle_arm()
                elif key == ord("s"):
                    ctrl.save()
    finally:
        cap.release()
        cv2.destroyAllWindows()


def _text(view: np.ndarray, text: str, org: tuple[int, int], scale: float, colour, thickness: int = 2) -> None:
    cv2.putText(view, text, org, FONT, scale, colour, thickness, cv2.LINE_AA)


def _draw_panel(view, snap: dict, r: FrameResult) -> None:
    h, w = view.shape[:2]
    overlay = view.copy()
    cv2.rectangle(overlay, (0, 0), (w, 175), BLACK, -1)
    cv2.rectangle(overlay, (0, h - 70), (w, h), BLACK, -1)
    cv2.addWeighted(overlay, 0.55, view, 0.45, 0, view)

    _text(view, f"{snap['arm'].capitalize()} arm ({snap['side']})   target {snap['target']:.0f}°", (20, 35), 0.7, GREY)
    if r.angle is not None and r.deficit is not None:
        _text(view, f"{r.angle:.0f}°   {r.deficit:.0f}° left to straight", (20, 85), 1.3, GREEN, 3)
    else:
        _text(view, r.issues[0] if r.issues else "Measuring...", (20, 85), 0.9, AMBER)

    if r.best is not None and r.best_deficit is not None:
        best = f"Session best {r.best:.1f}° ({r.best_deficit:.1f}° left)"
    else:
        best = "Session best: hold still until the bar fills"
    _text(view, best, (20, 125), 0.7, WHITE)
    if snap["last"] is not None:
        last_date = datetime.fromisoformat(snap["last"]["date"])
        _text(view, f"Last saved {last_date:%b %d}: {snap['last']['deficit']:.1f}° left", (w - 430, 125), 0.6, GREY)
    if not r.facing_known and r.angle is not None:
        _text(view, "Show your face in profile to detect bending past straight", (20, 160), 0.55, GREY, 1)

    bar_w = int((w - 40) * r.hold_progress)
    cv2.rectangle(view, (20, 166), (20 + bar_w, 172), GREEN, -1)

    _text(view, snap["status"], (20, h - 40), 0.6, WHITE)
    _text(view, "S save  H operated/healthy  R reset  Q quit   |   Approximate, not a clinical measurement",
          (20, h - 12), 0.5, GREY, 1)
