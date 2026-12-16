"""Text in a photo via macOS's built-in text recognition (Vision framework), on the Mac only.

Chosen over asking MedGemma to read the text: it copies what is printed and doesn't invent words,
reads Russian and English, and takes under a second. It can still misread a character ("02/12" as
"02112" in testing), so the patient checks the text against the paper.
"""

from __future__ import annotations

import importlib
from typing import Any

LANGUAGES = ["ru-RU", "en-US"]


class AppleVisionTextReader:
    def read_text(self, image_jpeg: bytes) -> str:
        # PyObjC builds these modules at runtime (macOS only), so type checkers can't see their contents.
        vision: Any = importlib.import_module("Vision")
        foundation: Any = importlib.import_module("Foundation")

        handler = vision.VNImageRequestHandler.alloc().initWithData_options_(
            foundation.NSData.dataWithBytes_length_(image_jpeg, len(image_jpeg)), None
        )
        request = vision.VNRecognizeTextRequest.alloc().init()
        request.setRecognitionLevel_(vision.VNRequestTextRecognitionLevelAccurate)
        request.setUsesLanguageCorrection_(True)
        request.setRecognitionLanguages_(LANGUAGES)
        ok, error = handler.performRequests_error_([request], None)
        if not ok:
            raise RuntimeError(f"text recognition failed: {error}")
        # Vision's boxes have their origin at the bottom left: sort top to bottom, then left to right.
        found = []
        for observation in request.results() or []:
            candidates = observation.topCandidates_(1)
            if candidates:
                box = observation.boundingBox()
                found.append((-round(box.origin.y + box.size.height, 2), box.origin.x, str(candidates[0].string())))
        return "\n".join(text for _, _, text in sorted(found))
