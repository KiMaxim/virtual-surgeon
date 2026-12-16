"""Runs the camera in a background thread while a browser tab is watching the video stream."""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable, Iterator

import cv2
import numpy as np

from virtual_surgeon.application.measuring import MeasureController
from virtual_surgeon.application.ports import FrameSource, PoseEstimator
from virtual_surgeon.domain.elbow.checks import MIN_BRIGHTNESS
from virtual_surgeon.infrastructure.camera.drawing import draw_arm
from virtual_surgeon.infrastructure.camera.frame_stats import frame_stats

log = logging.getLogger(__name__)

JPEG_QUALITY = 80


class CameraWorker:
    """Runs the camera only while someone is watching the video stream.

    A viewer is a `frames()` iterator that keeps pulling frames. The camera opens with the
    first pull and is released once nobody has pulled a frame for `idle_release_s` (tab
    closed, camera turned off). Opening the Mac camera takes ~1.5 s (measured 2026-12-16), so the
    grace period covers switching pages (Progress check → Consultation → "Take a photo"). Pulls are used instead of counting open iterators because
    Starlette does not close the iterator promptly when the browser disconnects.
    """

    def __init__(
        self,
        ctrl: MeasureController,
        open_source: Callable[[], FrameSource],
        make_estimator: Callable[[], PoseEstimator],
        idle_release_s: float = 10.0,
    ) -> None:
        self._ctrl = ctrl
        self._open_source = open_source
        self._make_estimator = make_estimator
        self._idle_release_s = idle_release_s
        self._cond = threading.Condition()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._estimator: PoseEstimator | None = None
        self._last_pull = 0.0
        self._jpeg: bytes | None = None
        self._raw: np.ndarray | None = None  # latest camera frame, not mirrored (for photos)
        self._seq = 0
        self._camera_on = False
        self._released_at: float | None = None  # monotonic time the camera last went off; None = never on
        # MediaPipe video mode needs strictly increasing timestamps across camera sessions.
        self._t0 = time.monotonic()
        self._last_ts = -1
        self.error: str | None = None

    @property
    def camera_on(self) -> bool:
        return self._camera_on

    def idle_seconds(self) -> float:
        """Seconds since the camera was last on: 0 while it is on, very large if it never was."""
        with self._cond:
            if self._camera_on:
                return 0.0
            if self._released_at is None:
                return float("inf")
            return time.monotonic() - self._released_at

    def frames(self) -> Iterator[bytes]:
        with self._cond:
            if not self._running():
                self.error = None  # a new viewer gets a fresh attempt after an earlier failure
        seen = -1
        while not self._stop.is_set():
            with self._cond:
                self._last_pull = time.monotonic()
                if self.error is not None:
                    return
                if not self._running():
                    self._start()  # first pull, or the camera was released while nobody watched
                self._cond.wait_for(
                    lambda seen=seen: self._seq != seen or self.error is not None or self._stop.is_set(), timeout=0.5
                )
                if self.error is not None:
                    return
                if self._seq == seen or self._jpeg is None:
                    continue
                seen, jpeg = self._seq, self._jpeg
                self._last_pull = time.monotonic()
            yield jpeg

    def latest_jpeg(self) -> bytes | None:
        with self._cond:
            return self._jpeg if self._camera_on else None

    def capture_best(self, frames: int = 8, timeout_s: float = 3.0) -> bytes | None:
        """JPEG of the sharpest of the next `frames` camera frames, as the camera sees them (not mirrored).

        None if the camera isn't on (nobody is watching the video) or sends nothing in time.
        """
        best: tuple[float, np.ndarray] | None = None
        seen = -1
        deadline = time.monotonic() + timeout_s
        with self._cond:
            for _ in range(frames):
                if not self._camera_on:
                    break
                self._last_pull = time.monotonic()  # a photo request also keeps the camera on
                remaining = deadline - time.monotonic()
                if remaining <= 0 or not self._cond.wait_for(
                    lambda seen=seen: self._seq != seen or not self._camera_on or self._stop.is_set(), timeout=remaining
                ):
                    break
                if self._raw is None or not self._camera_on:
                    break
                seen, frame = self._seq, self._raw
                sharpness = frame_stats(frame).sharpness
                if best is None or sharpness > best[0]:
                    best = (sharpness, frame)
        if best is None:
            return None
        encoded, buf = cv2.imencode(".jpg", best[1], [cv2.IMWRITE_JPEG_QUALITY, 92])
        return buf.tobytes() if encoded else None

    def stop(self) -> None:
        self._stop.set()
        with self._cond:
            self._cond.notify_all()
            thread = self._thread
        if thread is not None:
            thread.join(timeout=2)
        if self._estimator is not None:
            self._estimator.close()
            self._estimator = None

    def _running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def _start(self) -> None:
        """Caller holds self._cond."""
        if self._stop.is_set():
            return
        self._thread = threading.Thread(target=self._run, daemon=True, name="camera")
        self._thread.start()

    def _fail(self, message: str) -> None:
        log.warning("camera: %s", message)
        with self._cond:
            self.error = message
            self._cond.notify_all()

    def _run(self) -> None:
        started = time.monotonic()
        try:
            if self._estimator is None:
                self._estimator = self._make_estimator()
            pose_ready = time.monotonic()
            source = self._open_source()
            opened = time.monotonic()
        except Exception as exc:  # noqa: BLE001 - surfaced to the UI
            log.exception("camera or pose model failed to start")
            self._fail(str(exc))
            return
        estimator = self._estimator
        self._camera_on = True
        startup = _StartupTimes(started, pose_ready, opened)
        try:
            while not self._stop.is_set():
                with self._cond:
                    if time.monotonic() - self._last_pull > self._idle_release_s:
                        return  # nobody is watching any more
                ok, frame = source.read()
                if not ok or frame is None:
                    self._fail("The camera stopped sending frames.")
                    return
                startup.frame(frame_stats(frame).brightness)
                now = time.monotonic() - self._t0
                self._last_ts = max(int(now * 1000), self._last_ts + 1)
                pose_started = time.monotonic()
                side = self._ctrl.side
                obs = None if side is None else estimator.detect(frame, timestamp_ms=self._last_ts, side=side)
                startup.pose_time(time.monotonic() - pose_started, getattr(estimator, "description", ""))
                result = self._ctrl.process(obs, frame_stats(frame), t=now)

                view = cv2.flip(frame, 1)  # mirror for display only
                draw_arm(view, obs, ok=not result.issues)
                encoded, buf = cv2.imencode(".jpg", view, [cv2.IMWRITE_JPEG_QUALITY, JPEG_QUALITY])
                if encoded:
                    with self._cond:
                        self._jpeg = buf.tobytes()
                        self._raw = frame
                        self._seq += 1
                        self._cond.notify_all()
        except Exception as exc:
            log.exception("camera loop crashed")
            self._fail(f"The camera stopped: {exc}")
        finally:
            source.release()
            with self._cond:
                self._camera_on = False
                self._released_at = time.monotonic()
                self._jpeg = None
                self._raw = None
                self._cond.notify_all()


class _StartupTimes:
    """Logs once how long the camera took to show a usable picture (timings only, never image data)."""

    def __init__(self, started: float, pose_ready: float, opened: float) -> None:
        self._started, self._pose_ready, self._opened = started, pose_ready, opened
        self._first: tuple[float, float] | None = None
        self._frames = 0
        self._done = False
        self._pose_frames = 0
        self._pose_total = 0.0

    POSE_SAMPLE = 90  # about 3 s of frames

    def pose_time(self, seconds: float, model: str) -> None:
        """Logs once the pose model's average time per frame (which model, GPU or CPU)."""
        if self._pose_frames >= self.POSE_SAMPLE:
            return
        self._pose_frames += 1
        self._pose_total += seconds
        if self._pose_frames == self.POSE_SAMPLE:
            log.info("camera pose: %s, %.1f ms per frame (%d frames)", model or "pose model",
                     self._pose_total / self._pose_frames * 1000, self._pose_frames)

    def frame(self, brightness: float) -> None:
        if self._done:
            return
        now = time.monotonic()
        self._frames += 1
        if self._first is None:
            self._first = (now, brightness)
        if brightness >= MIN_BRIGHTNESS or self._frames >= 300:
            ms = lambda t: (t - self._started) * 1000  # noqa: E731
            log.info(
                "camera start: pose model %.0f ms, camera open %.0f ms, first frame %.0f ms (brightness %.0f), "
                "usable frame %.0f ms after %d frames",
                ms(self._pose_ready), ms(self._opened), ms(self._first[0]), self._first[1], ms(now), self._frames,
            )
            self._done = True
