"""The camera observer: photo -> neutral findings -> visual red flags -> stored observation.

It never talks to the patient itself; the consultant explains its findings in the chat.
"""

from __future__ import annotations

import json
import logging
import re

from pydantic import ValidationError

from virtual_surgeon.application.ports import ObservationRepository, PhotoStore, VisionModel
from virtual_surgeon.application.prompts.observer import RETRY_INSTRUCTION, build_observer_prompt
from virtual_surgeon.domain.observation import Findings, ImageType, Observation, ObservationStatus, describe
from virtual_surgeon.domain.safety.visual_rules import check_findings

_JSON_OBJECT = re.compile(r"\{.*\}", re.DOTALL)
log = logging.getLogger(__name__)


class ObserverService:
    def __init__(
        self,
        vision: VisionModel,
        photos: PhotoStore,
        observations: ObservationRepository,
        patient_id: int,
        medical_doc: str,
    ) -> None:
        self._vision = vision
        self._photos = photos
        self._observations = observations
        self._patient_id = patient_id
        self._system, self._instruction = build_observer_prompt(medical_doc)

    def observe(self, image: bytes, source: str) -> Observation:
        """Raises ValueError if `image` isn't a readable image (nothing is stored then)."""
        photo = self._photos.save(self._patient_id, image, source)
        return self.observe_photo(photo.id)

    def observe_photo(self, photo_id: str) -> Observation:
        """Analyse a photo that is already stored."""
        findings = self._ask(self._photos.load(photo_id))
        status = _status(findings)
        safety = check_findings(findings) if findings is not None and status is ObservationStatus.DESCRIBED else None
        return self._observations.add(
            patient_id=self._patient_id,
            photo_id=photo_id,
            status=status,
            findings=findings,
            summary=describe(status, findings),
            safety_matched=list(safety.matched) if safety else [],
        )

    def delete_photo(self, photo_id: str) -> None:
        """The written findings stay (marked as having no photo); the image file is removed."""
        self._observations.forget_photo(photo_id)
        self._photos.delete(photo_id)

    def photo(self, photo_id: str) -> bytes:
        return self._photos.load(photo_id)

    def _ask(self, jpeg: bytes) -> Findings | None:
        for attempt, instruction in enumerate((self._instruction, RETRY_INSTRUCTION), start=1):
            try:
                raw = self._vision.describe_image(jpeg, self._system, instruction)
            except Exception:  # native model code; a failed analysis must not lose the photo
                log.exception("vision model crashed while describing a photo")
                return None
            findings = _parse(raw)
            if findings is not None:
                return findings.normalized()
            log.warning("vision model gave no valid JSON (attempt %d of 2): %.300r", attempt, raw)
        return None


def _parse(raw: str) -> Findings | None:
    match = _JSON_OBJECT.search(raw)
    if match is None:
        return None
    try:
        return Findings.model_validate(json.loads(match.group(0)))
    except (json.JSONDecodeError, ValidationError):
        return None


def _status(findings: Findings | None) -> ObservationStatus:
    if findings is None:
        return ObservationStatus.FAILED
    if findings.image_type is not ImageType.SKIN_PHOTO:
        return ObservationStatus.NOT_SKIN
    if not findings.quality.usable:
        return ObservationStatus.UNUSABLE
    return ObservationStatus.DESCRIBED
