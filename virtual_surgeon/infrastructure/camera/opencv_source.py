"""The laptop camera through OpenCV (implements ports.FrameSource)."""

from __future__ import annotations

import cv2


def open_camera(camera_index: int) -> cv2.VideoCapture:
    cap = cv2.VideoCapture(camera_index)
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, 1280)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 720)
    if not cap.isOpened():
        raise RuntimeError(
            "Could not open the camera. On macOS allow camera access for your terminal app in "
            "System Settings > Privacy & Security > Camera, then try again."
        )
    return cap
