import pytest

from virtual_surgeon.domain.observation import Findings, HandFindings, ImageQuality, ImageType, WoundFindings
from virtual_surgeon.domain.safety.text_rules import SafetyFlag
from virtual_surgeon.domain.safety.visual_rules import check_findings

GOOD = ImageQuality(usable=True)


def photo(wound: WoundFindings | None = None, hand: HandFindings | None = None) -> Findings:
    return Findings(
        image_type=ImageType.SKIN_PHOTO,
        body_area="forearm_or_wrist",
        quality=GOOD,
        wound=wound or WoundFindings(visible=False),
        hand=hand or HandFindings(visible=False),
    )


def calm_wound(**changes) -> WoundFindings:
    base = dict(visible=True, covering="uncovered", redness="edges_only", discharge="none", edges="closed", swelling="none")
    return WoundFindings(**{**base, **changes})


def test_calm_healing_wound_raises_nothing():
    assert check_findings(photo(calm_wound())).flags == set()


@pytest.mark.parametrize(
    ("changes", "label"),
    [
        ({"redness": "beyond_edges"}, "redness spreading beyond the wound edges"),
        ({"discharge": "pus_like"}, "pus-like discharge"),
        ({"discharge": "bloody"}, "bloody discharge"),
        ({"edges": "gaping"}, "wound edges that look open"),
        ({"swelling": "marked"}, "marked swelling"),
    ],
)
def test_wound_red_flags(changes, label):
    result = check_findings(photo(calm_wound(**changes)))
    assert result.flags == {SafetyFlag.ARM_URGENT}
    assert label in result.matched


@pytest.mark.parametrize("colour", ["pale", "bluish", "dusky"])
def test_finger_colour_red_flags(colour):
    result = check_findings(photo(hand=HandFindings(visible=True, finger_colour=colour, swelling="none")))
    assert result.flags == {SafetyFlag.ARM_URGENT}


def test_photo_wording_admits_uncertainty_and_asks_to_confirm():
    text = check_findings(photo(calm_wound(discharge="pus_like"))).response() or ""
    assert "photo may show" in text.lower()
    assert "if you see" in text.lower()
    assert "surgeon" in text.lower()


def test_red_flag_in_a_hidden_field_is_ignored():
    """A wound the model marked not visible can't raise anything, whatever else it wrote."""
    hidden = WoundFindings(visible=False, discharge="pus_like")
    assert check_findings(photo(hidden).normalized()).flags == set()


def test_xray_findings_never_raise():
    xray = Findings(image_type=ImageType.XRAY, quality=GOOD, wound=calm_wound(discharge="pus_like"))
    assert check_findings(xray.normalized()).flags == set()
