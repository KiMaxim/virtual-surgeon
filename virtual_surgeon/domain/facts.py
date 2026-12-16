"""Where a fact came from. Every stored fact carries one (see the medical doc's non-negotiables)."""

from __future__ import annotations

import enum


class Source(enum.StrEnum):
    CONFIRMED_BY_DOC = "confirmed_by_doc"
    PATIENT_REPORTED = "patient_reported"
    CV_OBSERVED = "cv_observed"
    HYPOTHESIS = "hypothesis"
    MODEL_WRITTEN = "model_written"  # written by a model (a summary, a note); never a fact on its own
