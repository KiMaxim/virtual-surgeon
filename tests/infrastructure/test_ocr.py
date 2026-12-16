import sys

import cv2
import numpy as np
import pytest

pytestmark = pytest.mark.skipif(sys.platform != "darwin", reason="Apple Vision text recognition is macOS only")


def _jpeg(lines: list[str]) -> bytes:
    img = np.full((60 + 50 * len(lines), 1100, 3), 255, np.uint8)
    for i, line in enumerate(lines):
        cv2.putText(img, line, (30, 60 + 50 * i), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (0, 0, 0), 2, cv2.LINE_AA)
    ok, buf = cv2.imencode(".jpg", img)
    assert ok
    return buf.tobytes()


def test_reads_printed_lines_top_to_bottom():
    from virtual_surgeon.infrastructure.ocr.apple_vision import AppleVisionTextReader

    text = AppleVisionTextReader().read_text(_jpeg(["X-RAY LEFT FOREARM, 2 VIEWS", "Plate fixation of radius and ulna"]))

    assert text.splitlines() == ["X-RAY LEFT FOREARM, 2 VIEWS", "Plate fixation of radius and ulna"]


def test_an_image_without_text_gives_an_empty_string():
    from virtual_surgeon.infrastructure.ocr.apple_vision import AppleVisionTextReader

    assert AppleVisionTextReader().read_text(_jpeg([])) == ""
