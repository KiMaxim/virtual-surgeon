"""Elbow angle math on 2D image points (pixels, x right, y down).

Convention: the angle is the interior angle at the elbow between upper arm and forearm.
180 deg = fully straight, smaller = bent, above 180 = bent past straight (hyperextension).
"""

from __future__ import annotations

import enum
import math

Point = tuple[float, float]

FULL_EXTENSION_DEG = 180.0

# Hyperextension is only plausible near straight; below this the cross-product sign is not trusted.
_HYPEREXTENSION_SEARCH_FROM_DEG = 150.0


class Facing(enum.Enum):
    """Which image side the person's face points to in a side view."""

    LEFT = -1
    RIGHT = 1
    UNKNOWN = 0


def elbow_angle(shoulder: Point, elbow: Point, wrist: Point, facing: Facing) -> float | None:
    """Interior elbow angle in degrees, or None if a segment has zero length.

    `facing` decides which way counts as "bent past straight". With Facing.UNKNOWN the
    result is capped at 180 because hyperextension cannot be told apart from flexion.
    """
    v1 = (shoulder[0] - elbow[0], shoulder[1] - elbow[1])
    v2 = (wrist[0] - elbow[0], wrist[1] - elbow[1])
    n1, n2 = math.hypot(*v1), math.hypot(*v2)
    if n1 == 0.0 or n2 == 0.0:
        return None

    cos_theta = (v1[0] * v2[0] + v1[1] * v2[1]) / (n1 * n2)
    unsigned = math.degrees(math.acos(max(-1.0, min(1.0, cos_theta))))

    if facing is Facing.UNKNOWN or unsigned < _HYPEREXTENSION_SEARCH_FROM_DEG:
        return unsigned

    # In image coordinates (y down), flexion toward the face gives facing * cross > 0.
    cross = v1[0] * v2[1] - v1[1] * v2[0]
    if facing.value * cross < 0:
        return 360.0 - unsigned
    return unsigned


def extension_deficit(angle_deg: float, target_deg: float = FULL_EXTENSION_DEG) -> float:
    """Degrees still missing to reach the target extension (never negative)."""
    return max(0.0, target_deg - angle_deg)


def facing_from_profile(nose_x: float, ear_x: float, min_offset_px: float = 10.0) -> Facing:
    """In a side view the nose sits in front of the ear; that tells which way the person faces."""
    offset = nose_x - ear_x
    if abs(offset) < min_offset_px:
        return Facing.UNKNOWN
    return Facing.RIGHT if offset > 0 else Facing.LEFT


def shoulder_angle(hip: Point, shoulder: Point, elbow: Point) -> float | None:
    """How far the upper arm is raised from the body: the unsigned angle at the shoulder between the trunk (towards
    the hip) and the upper arm. 0 = arm hanging along the body, 90 = straight forward, 180 = straight up."""
    v1 = (hip[0] - shoulder[0], hip[1] - shoulder[1])
    v2 = (elbow[0] - shoulder[0], elbow[1] - shoulder[1])
    n1, n2 = math.hypot(*v1), math.hypot(*v2)
    if n1 == 0.0 or n2 == 0.0:
        return None
    cos_theta = (v1[0] * v2[0] + v1[1] * v2[1]) / (n1 * n2)
    return math.degrees(math.acos(max(-1.0, min(1.0, cos_theta))))
