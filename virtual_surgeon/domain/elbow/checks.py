"""Deterministic checks that decide whether a reading can be trusted.

Each check returns plain-language hints for the user, most important first.
An empty list means the frame/view is good enough to measure.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

MIN_BRIGHTNESS = 50.0
MAX_BRIGHTNESS = 220.0
MIN_SHARPNESS = 25.0  # variance of the Laplacian (see FrameStats.sharpness)
MIN_VISIBILITY = 0.5
EDGE_MARGIN = 0.02  # fraction of the frame
# In a side view the two shoulders overlap; in a frontal view they sit ~1 upper-arm length apart.
MAX_SHOULDER_SPREAD = 0.5  # as a fraction of upper-arm length
MAX_PLANE_DISAGREEMENT_DEG = 15.0


@dataclass(frozen=True)
class FrameStats:
    """Image-quality numbers for one frame, measured by the camera adapter."""

    brightness: float  # mean grey level, 0-255
    sharpness: float  # variance of the Laplacian; higher = sharper


@dataclass(frozen=True)
class Keypoint:
    x: float  # pixels
    y: float  # pixels
    visibility: float


@dataclass(frozen=True)
class ArmObservation:
    """Landmarks for the measured arm, plus the cues needed to judge the camera view."""

    shoulder: Keypoint
    elbow: Keypoint
    wrist: Keypoint
    far_shoulder: Keypoint
    far_elbow: Keypoint
    nose: Keypoint
    ear: Keypoint  # ear on the measured arm's side
    angle_3d: float | None  # unsigned elbow angle from MediaPipe world landmarks
    frame_w: int
    frame_h: int
    hip: Keypoint | None = None  # hip on the measured side: with the shoulder and elbow it gives the arm's raise


def check_frame(stats: FrameStats) -> list[str]:
    issues = []
    if stats.brightness < MIN_BRIGHTNESS:
        issues.append("Too dark: turn on a light or face a window")
    elif stats.brightness > MAX_BRIGHTNESS:
        issues.append("Too bright: move away from direct light")
    if stats.sharpness < MIN_SHARPNESS:
        issues.append("Image is blurry: hold still or wipe the camera")
    return issues


def check_view(obs: ArmObservation | None, angle_2d: float | None, side: str) -> list[str]:
    if side not in ("left", "right"):
        raise ValueError(f"side must be 'left' or 'right', got {side!r}")
    if obs is None or angle_2d is None:
        return ["Step into view so your shoulder, elbow and wrist are visible"]

    if obs.elbow.visibility < MIN_VISIBILITY and obs.far_elbow.visibility >= MIN_VISIBILITY:
        return [f"Turn so your {side} arm faces the camera"]

    issues = []
    for name, point in (("shoulder", obs.shoulder), ("elbow", obs.elbow), ("wrist", obs.wrist)):
        if point.visibility < MIN_VISIBILITY:
            issues.append(f"I can't see your {name} clearly")
    if issues:
        return issues

    for name, point in (("shoulder", obs.shoulder), ("elbow", obs.elbow), ("wrist", obs.wrist)):
        if not _inside(point, obs.frame_w, obs.frame_h):
            issues.append(f"Your {name} is at the edge of the picture: move back a little")
    if issues:
        return issues

    upper_arm = math.hypot(obs.shoulder.x - obs.elbow.x, obs.shoulder.y - obs.elbow.y)
    if abs(obs.shoulder.x - obs.far_shoulder.x) > MAX_SHOULDER_SPREAD * upper_arm:
        issues.append("Turn sideways so the camera sees your arm from the side")

    if obs.angle_3d is not None:
        unsigned_2d = angle_2d if angle_2d <= 180.0 else 360.0 - angle_2d
        if abs(unsigned_2d - obs.angle_3d) > MAX_PLANE_DISAGREEMENT_DEG:
            issues.append("Keep your arm flat to the screen, not pointing toward or away from it")

    return issues


def _inside(p: Keypoint, w: int, h: int) -> bool:
    return EDGE_MARGIN * w <= p.x <= (1 - EDGE_MARGIN) * w and EDGE_MARGIN * h <= p.y <= (1 - EDGE_MARGIN) * h
