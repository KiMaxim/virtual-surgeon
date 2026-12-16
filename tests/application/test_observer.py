import json
import logging

import pytest

from tests.fakes import FakeVisionModel, MemoryObservationRepository, MemoryPhotoStore
from virtual_surgeon.application.observer import ObserverService
from virtual_surgeon.application.prompts.observer import OBSERVER_SCHEMA, build_observer_prompt
from virtual_surgeon.domain.observation import Findings, HandFindings, ObservationStatus, WoundFindings

JPEG = b"\xff\xd8fake-jpeg"
DOC = """# Part 2
### What Can Be Assessed Visually
- visible skin redness
### What Cannot Be Reliably Determined via Camera
- whether the bones have healed
## Wound and Suture Assessment Protocol
- Describe only what is visible
## Red Flags — Immediate Escalation
- pus
"""


def answer(**overrides) -> str:
    base = {
        "image_type": "skin_photo",
        "body_area": "forearm_or_wrist",
        "quality": {"usable": True, "problems": []},
        "wound": {"visible": True, "covering": "uncovered", "redness": "edges_only", "discharge": "none", "edges": "closed", "swelling": "none", "note": "healing scar"},
        "hand": {"visible": False},
    }
    base.update(overrides)
    return json.dumps(base, separators=(",", ":"))


@pytest.fixture
def parts():
    return MemoryPhotoStore(), MemoryObservationRepository()


def observer(vision, parts) -> ObserverService:
    photos, observations = parts
    return ObserverService(vision, photos, observations, patient_id=1, medical_doc=DOC)


def test_observer_prompt_is_built_from_the_doc_sections_on_visual_inspection():
    system, instruction = build_observer_prompt(DOC)
    assert "visible skin redness" in system and "whether the bones have healed" in system
    assert "Describe only what is visible" in system
    assert "pus" not in system  # red flags are applied by code, not by the observer
    assert "compact JSON" in instruction


def test_schema_choices_match_the_domain_model():
    wound = OBSERVER_SCHEMA["properties"]["wound"]["properties"]
    assert set(wound["redness"]["enum"]) == set(WoundFindings.model_fields["redness"].annotation.__args__)
    assert set(wound["discharge"]["enum"]) == set(WoundFindings.model_fields["discharge"].annotation.__args__)
    hand = OBSERVER_SCHEMA["properties"]["hand"]["properties"]
    assert set(hand["finger_colour"]["enum"]) == set(HandFindings.model_fields["finger_colour"].annotation.__args__)
    assert "sutures_visible" not in json.dumps(OBSERVER_SCHEMA)


def test_a_healing_scar_is_described_and_stored(parts):
    vision = FakeVisionModel(answer())
    obs = observer(vision, parts).observe(JPEG, source="camera")
    assert obs.status is ObservationStatus.DESCRIBED
    assert obs.photo_id is not None and parts[0].photos[obs.photo_id] == JPEG
    assert "redness only along the edges" in obs.summary
    assert obs.safety_matched == []
    assert parts[1].get(obs.id) == obs


def test_json_wrapped_in_a_code_fence_is_accepted(parts):
    obs = observer(FakeVisionModel("```json\n" + answer() + "\n```"), parts).observe(JPEG, source="camera")
    assert obs.status is ObservationStatus.DESCRIBED


def test_invalid_answer_is_retried_once(parts):
    vision = FakeVisionModel("The image shows a scar.", answer())
    obs = observer(vision, parts).observe(JPEG, source="camera")
    assert obs.status is ObservationStatus.DESCRIBED
    assert len(vision.calls) == 2


def test_two_invalid_answers_fail_but_keep_the_photo(parts):
    vision = FakeVisionModel("not json", '{"image_type": "photograph"}')
    obs = observer(vision, parts).observe(JPEG, source="camera")
    assert obs.status is ObservationStatus.FAILED
    assert obs.findings is None
    assert obs.photo_id in parts[0].photos
    assert "couldn't analyse" in obs.summary


def test_model_crash_fails_cleanly(parts):
    obs = observer(FakeVisionModel(fail=True), parts).observe(JPEG, source="camera")
    assert obs.status is ObservationStatus.FAILED


def test_an_xray_is_not_interpreted(parts):
    vision = FakeVisionModel(answer(image_type="xray", wound={"visible": True, "discharge": "pus_like"}))
    obs = observer(vision, parts).observe(JPEG, source="upload")
    assert obs.status is ObservationStatus.NOT_SKIN
    assert obs.safety_matched == []
    assert "can't read X-rays" in obs.summary


def test_an_unusable_photo_asks_for_another(parts):
    vision = FakeVisionModel(answer(quality={"usable": False, "problems": ["blurry"]}))
    obs = observer(vision, parts).observe(JPEG, source="camera")
    assert obs.status is ObservationStatus.UNUSABLE
    assert "blurry" in obs.summary


def test_a_visual_red_flag_is_recorded(parts):
    wound = {"visible": True, "covering": "uncovered", "redness": "beyond_edges", "discharge": "none", "edges": "closed", "swelling": "none"}
    obs = observer(FakeVisionModel(answer(wound=wound)), parts).observe(JPEG, source="camera")
    assert obs.safety_matched == ["redness spreading beyond the wound edges"]


def test_an_unreadable_upload_is_rejected_before_the_model_runs(parts):
    vision = FakeVisionModel(answer())
    with pytest.raises(ValueError):
        observer(vision, parts).observe(b"%PDF-1.4", source="upload")
    assert vision.calls == []


def test_the_stored_findings_are_the_normalized_ones(parts):
    hidden = {"visible": False, "discharge": "pus_like"}
    obs = observer(FakeVisionModel(answer(wound=hidden)), parts).observe(JPEG, source="camera")
    assert obs.findings == Findings.model_validate(json.loads(answer(wound=hidden))).normalized()
    assert obs.safety_matched == []


def test_deleting_a_photo_keeps_the_written_findings(parts):
    service = observer(FakeVisionModel(answer()), parts)
    obs = service.observe(JPEG, source="camera")
    service.delete_photo(obs.photo_id)
    assert obs.photo_id not in parts[0].photos
    kept = parts[1].get(obs.id)
    assert kept.photo_id is None and kept.summary == obs.summary


def test_observer_failures_are_logged(parts, caplog):
    with caplog.at_level(logging.WARNING, logger="virtual_surgeon"):
        observer(FakeVisionModel("not json at all"), parts).observe(JPEG, "upload")
        observer(FakeVisionModel(fail=True), parts).observe(JPEG, "upload")
    assert "no valid JSON" in caplog.text and "not json at all" in caplog.text
    assert "vision model crashed" in caplog.text
