"""Measures the image-quality numbers the domain's trust gates judge."""

from __future__ import annotations

import cv2
import numpy as np

from virtual_surgeon.domain.elbow.checks import FrameStats


def frame_stats(frame: np.ndarray) -> FrameStats:
    """`frame` is BGR or already grey."""
    gray = frame if frame.ndim == 2 else cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    return FrameStats(brightness=float(gray.mean()), sharpness=float(cv2.Laplacian(gray, cv2.CV_64F).var()))
