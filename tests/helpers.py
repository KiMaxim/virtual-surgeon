"""Shared synthetic observations for tests."""

import math

import numpy as np

from virtual_surgeon.domain.elbow.checks import ArmObservation, Keypoint
from virtual_surgeon.infrastructure.camera.frame_stats import frame_stats

W, H = 1280, 720
# Quality numbers of a well-lit textured frame and of a black frame.
GOOD_FRAME = frame_stats(np.clip(120 + np.random.default_rng(0).integers(-40, 40, (H, W)), 0, 255).astype(np.uint8))
DARK_FRAME = frame_stats(np.zeros((H, W), dtype=np.uint8))


def kp(x, y, vis=0.95):
    return Keypoint(x=x, y=y, visibility=vis)


def side_view(flexion_deg: float, **overrides) -> ArmObservation:
    """Facing image-right, upper arm hanging, forearm bent forward by flexion_deg."""
    rad = math.radians(flexion_deg)
    elbow = (600.0, 420.0)
    obs = dict(
        shoulder=kp(600, 250),
        elbow=kp(*elbow),
        wrist=kp(elbow[0] + 150 * math.sin(rad), elbow[1] + 150 * math.cos(rad)),
        far_shoulder=kp(612, 255, 0.3),
        far_elbow=kp(610, 430, 0.2),
        nose=kp(680, 150),
        ear=kp(610, 140),
        angle_3d=180.0 - abs(flexion_deg),
        frame_w=W,
        frame_h=H,
    )
    obs.update(overrides)
    return ArmObservation(**obs)
