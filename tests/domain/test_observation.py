from virtual_surgeon.domain.observation import (
    Findings,
    HandFindings,
    ImageQuality,
    ImageType,
    ObservationStatus,
    WoundFindings,
    describe,
)

GOOD = ImageQuality(usable=True)
WOUND = WoundFindings(visible=True, covering="uncovered", redness="edges_only", discharge="none", edges="closed", swelling="none")


def test_xray_findings_are_blanked():
    f = Findings(image_type=ImageType.XRAY, quality=GOOD, wound=WOUND, hand=HandFindings(visible=True, finger_colour="pale"))
    n = f.normalized()
    assert not n.wound.visible and not n.hand.visible


def test_unusable_photo_findings_are_blanked():
    f = Findings(image_type=ImageType.SKIN_PHOTO, quality=ImageQuality(usable=False, problems=["blurry"]), wound=WOUND)
    assert not f.normalized().wound.visible


def test_invisible_wound_loses_its_details():
    f = Findings(image_type=ImageType.SKIN_PHOTO, quality=GOOD, wound=WoundFindings(visible=False, discharge="pus_like"))
    assert f.normalized().wound == WoundFindings(visible=False)


def test_stray_keys_from_the_model_are_ignored():
    f = Findings.model_validate(
        {"image_type": "skin_photo", "quality": {"usable": True, "problems": []}, "sutures_visible": "yes", "arm_posture": "x"}
    )
    assert f.image_type is ImageType.SKIN_PHOTO


def test_describe_a_wound_in_plain_words():
    text = describe(ObservationStatus.DESCRIBED, Findings(image_type=ImageType.SKIN_PHOTO, body_area="forearm_or_wrist", quality=GOOD, wound=WOUND))
    assert text.startswith("Photo of the forearm or wrist.")
    assert "redness only along the edges" in text and "no discharge" in text and "edges closed" in text


def test_describe_an_xray_refuses_to_read_it():
    text = describe(ObservationStatus.NOT_SKIN, Findings(image_type=ImageType.XRAY, quality=GOOD))
    assert "X-ray" in text and "can't read" in text and "surgeon" in text


def test_describe_an_unusable_photo_asks_for_another():
    text = describe(ObservationStatus.UNUSABLE, Findings(image_type=ImageType.SKIN_PHOTO, quality=ImageQuality(usable=False, problems=["too_dark"])))
    assert "too dark" in text and "another" in text
