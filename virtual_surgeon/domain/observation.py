"""What the camera observer may say about one photo: closed choices with an explicit "unclear".

The model fills these fields; code (not the model) decides what is shown, blanks findings that
don't apply, and adds what a photo can never show.
"""

from __future__ import annotations

import enum
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Unclear = Literal["unclear"]


class ImageType(enum.StrEnum):
    SKIN_PHOTO = "skin_photo"
    XRAY = "xray"
    OTHER = "other"


BodyArea = Literal["forearm_or_wrist", "hand", "elbow", "upper_arm", "torso", "other", "unclear"]
QualityProblem = Literal["too_dark", "blurry", "too_far", "area_not_visible", "covered_by_dressing"]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)  # small models add stray keys; ignore them


class ImageQuality(_Strict):
    usable: bool
    problems: list[QualityProblem] = Field(default_factory=list)


class WoundFindings(_Strict):
    visible: bool
    covering: Literal["uncovered", "strips", "dressing", "unclear"] = "unclear"
    # Skin redness around the wound, not the colour of the scar line itself.
    redness: Literal["none", "edges_only", "beyond_edges", "unclear"] = "unclear"
    discharge: Literal["none", "clear", "bloody", "pus_like", "unclear"] = "unclear"
    edges: Literal["closed", "gaping", "unclear"] = "unclear"
    swelling: Literal["none", "mild", "marked", "unclear"] = "unclear"
    note: str = Field(default="", max_length=300)


class HandFindings(_Strict):
    visible: bool
    finger_colour: Literal["normal", "pale", "bluish", "dusky", "unclear"] = "unclear"
    swelling: Literal["none", "mild", "marked", "unclear"] = "unclear"
    note: str = Field(default="", max_length=300)


class Findings(_Strict):
    image_type: ImageType
    body_area: BodyArea = "unclear"
    quality: ImageQuality
    wound: WoundFindings = WoundFindings(visible=False)
    hand: HandFindings = HandFindings(visible=False)

    def normalized(self) -> Findings:
        """Findings that can't apply are blanked, whatever the model wrote (seen in Phase 0)."""
        no_wound, no_hand = WoundFindings(visible=False), HandFindings(visible=False)
        if self.image_type is not ImageType.SKIN_PHOTO or not self.quality.usable:
            return self.model_copy(update={"wound": no_wound, "hand": no_hand})
        return self.model_copy(
            update={
                "wound": self.wound if self.wound.visible else no_wound,
                "hand": self.hand if self.hand.visible else no_hand,
            }
        )


class ObservationStatus(enum.StrEnum):
    DESCRIBED = "described"  # a usable skin photo, findings below
    UNUSABLE = "unusable"  # too dark / blurry / area not visible: retake
    NOT_SKIN = "not_skin"  # X-ray or anything else: the observer doesn't interpret it
    FAILED = "failed"  # the model gave no valid answer


# What no photo can show (medical doc, "What Cannot Be Reliably Determined via Camera").
CANNOT_ASSESS = (
    "whether the bones have healed",
    "whether the plate and screws sit correctly",
    "deep or hidden infection",
    "nerve compression or nerve healing",
    "exact swelling, strength, sensation or range of motion",
)

_AREA_WORDS = {
    "forearm_or_wrist": "forearm or wrist",
    "hand": "hand",
    "elbow": "elbow",
    "upper_arm": "upper arm",
    "torso": "torso",
    "other": "another body part",
    "unclear": "an unclear area",
}
_PROBLEM_WORDS = {
    "too_dark": "too dark",
    "blurry": "blurry",
    "too_far": "too far away",
    "area_not_visible": "the area isn't visible",
    "covered_by_dressing": "covered by a dressing",
}


def describe(status: ObservationStatus, findings: Findings | None) -> str:
    """Plain sentences for the patient and the consultant; the single wording of a finding."""
    if status is ObservationStatus.FAILED or findings is None:
        return "I couldn't analyse this photo. Please try again."
    if status is ObservationStatus.NOT_SKIN:
        kind = "an X-ray" if findings.image_type is ImageType.XRAY else "not a photo of skin"
        return f"This looks like {kind}. I can't read X-rays or other medical images; please ask your surgeon about it."
    if status is ObservationStatus.UNUSABLE:
        problems = ", ".join(_PROBLEM_WORDS[p] for p in findings.quality.problems) or "not clear enough"
        return f"The photo is {problems}, so I won't draw conclusions from it. Please take another one."

    parts = [f"Photo of the {_AREA_WORDS[findings.body_area]}."]
    w = findings.wound
    if w.visible:
        parts.append(
            "Wound or scar: "
            + "; ".join(
                [
                    {"uncovered": "uncovered", "strips": "under adhesive strips", "dressing": "under a dressing", "unclear": "covering unclear"}[w.covering],
                    {"none": "no redness around it", "edges_only": "redness only along the edges", "beyond_edges": "redness spreading beyond the edges", "unclear": "redness unclear"}[w.redness],
                    {"none": "no discharge", "clear": "clear discharge", "bloody": "bloody discharge", "pus_like": "pus-like discharge", "unclear": "discharge unclear"}[w.discharge],
                    {"closed": "edges closed", "gaping": "edges gaping", "unclear": "edges unclear"}[w.edges],
                    {"none": "no visible swelling", "mild": "mild swelling", "marked": "marked swelling", "unclear": "swelling unclear"}[w.swelling],
                ]
            )
            + "."
        )
    h = findings.hand
    if h.visible:
        colour = {"normal": "fingers look a normal colour", "pale": "fingers look pale", "bluish": "fingers look bluish", "dusky": "fingers look dusky", "unclear": "finger colour unclear"}[h.finger_colour]
        swelling = {"none": "no visible swelling", "mild": "mild swelling", "marked": "marked swelling", "unclear": "swelling unclear"}[h.swelling]
        parts.append(f"Hand: {colour}; {swelling}.")
    if not w.visible and not h.visible:
        parts.append("No wound, scar or hand is clearly visible.")
    return " ".join(parts)


class Observation(_Strict):
    """One analysed photo, as stored."""

    id: int
    patient_id: int
    photo_id: str | None  # None after the patient deleted the photo
    created_at: datetime
    status: ObservationStatus
    findings: Findings | None  # None when the model gave no valid answer
    summary: str  # `describe(status, findings)`, kept as written at the time
    safety_matched: list[str] = Field(default_factory=list)
