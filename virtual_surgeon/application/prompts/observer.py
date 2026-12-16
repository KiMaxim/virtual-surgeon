"""The camera observer's instructions: the medical doc's visual-inspection sections + a strict JSON contract.

Phase 0 showed: one line of compact JSON validated afterwards works (6/6); schema-constrained decoding
looped. The schema is written out inline (no $refs) because that's the form the model handled.
"""

from __future__ import annotations

import json
from typing import Any

from virtual_surgeon.application.prompts import doc_sections

_VISUAL_SECTIONS = (
    "### What Can Be Assessed Visually",
    "### What Cannot Be Reliably Determined via Camera",
    "## Wound and Suture Assessment Protocol",
)

_ROLE = """\
You are the camera observer in a post-surgery recovery app for a patient after plate fixation of both \
forearm bones. You look at ONE still image and report only what is clearly visible, in the JSON fields. \
You never diagnose and never give advice; another assistant talks to the patient.

Field rules:
- image_type: "skin_photo" for a photo of a body; "xray" for any X-ray or scan; "other" for anything else.
- quality.usable is false if the image is too dark, blurry, too far away, or the area is not visible.
- wound: a surgical wound or scar. redness means skin redness AROUND the wound, not the colour of the scar line.
- hand: the hand and fingers, if visible.
- If you cannot see something clearly, answer "unclear". Never guess.
- Do not identify stitches or suture material.
"""

_UNCLEAR = "unclear"
OBSERVER_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "image_type": {"enum": ["skin_photo", "xray", "other"]},
        "body_area": {"enum": ["forearm_or_wrist", "hand", "elbow", "upper_arm", "torso", "other", _UNCLEAR]},
        "quality": {
            "type": "object",
            "properties": {
                "usable": {"type": "boolean"},
                "problems": {"type": "array", "items": {"enum": ["too_dark", "blurry", "too_far", "area_not_visible", "covered_by_dressing"]}},
            },
        },
        "wound": {
            "type": "object",
            "properties": {
                "visible": {"type": "boolean"},
                "covering": {"enum": ["uncovered", "strips", "dressing", _UNCLEAR]},
                "redness": {"enum": ["none", "edges_only", "beyond_edges", _UNCLEAR]},
                "discharge": {"enum": ["none", "clear", "bloody", "pus_like", _UNCLEAR]},
                "edges": {"enum": ["closed", "gaping", _UNCLEAR]},
                "swelling": {"enum": ["none", "mild", "marked", _UNCLEAR]},
                "note": {"type": "string", "maxLength": 200},
            },
        },
        "hand": {
            "type": "object",
            "properties": {
                "visible": {"type": "boolean"},
                "finger_colour": {"enum": ["normal", "pale", "bluish", "dusky", _UNCLEAR]},
                "swelling": {"enum": ["none", "mild", "marked", _UNCLEAR]},
                "note": {"type": "string", "maxLength": 200},
            },
        },
    },
    "required": ["image_type", "body_area", "quality", "wound", "hand"],
}

INSTRUCTION = (
    "Answer with ONE line of compact JSON (no spaces, no markdown, nothing else) matching this JSON schema:\n"
    + json.dumps(OBSERVER_SCHEMA, separators=(",", ":"))
)
RETRY_INSTRUCTION = "Your previous answer was not valid. " + INSTRUCTION


def build_observer_prompt(medical_doc: str) -> tuple[str, str]:
    """(system prompt, instruction) for one observation."""
    return _ROLE + "\n" + doc_sections.only(medical_doc, _VISUAL_SECTIONS), INSTRUCTION
