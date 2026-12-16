import pytest

from virtual_surgeon.application.knowledge import (
    CONDITION_MARKER,
    NO_PACK_NOTICE,
    assemble_medical_doc,
    history_from_legacy_doc,
)
from virtual_surgeon.domain.knowledge import parse_pack

CORE = f"""# Part 2. Master Prompt for the Virtual Assistant

## Role
You are an assistant.

{CONDITION_MARKER}

# Part 3. First-Launch Onboarding Scenario
Ask one question at a time.

# Part 5. Important Unknowns to Fill In
- Surgery type: **unknown**.

# Core Principle
Be careful.
"""

PACK = """---
id: forearm-orif
name: Forearm fracture fixed with plates
body_part: forearm
status: original
measurable: elbow:extension, elbow:flexion
---
# Condition: Forearm fracture fixed with plates

## Condition Range of Motion: elbow and forearm
- Ask about the elbow.
"""

HISTORY = """# Part 1. Patient History and Current Situation

## 1. Primary Injury and Surgery
- Both forearm bones were fixed with plates.

# Part 5. Important Unknowns to Fill In
- Exact surgery date: **unknown**.
"""


def test_a_pack_has_front_matter_and_a_body():
    pack = parse_pack(PACK)
    assert (pack.id, pack.name, pack.body_part, pack.status) == ("forearm-orif", "Forearm fracture fixed with plates", "forearm", "original")
    assert pack.measurable == (("elbow", "extension"), ("elbow", "flexion"))
    assert pack.body.startswith("# Condition: Forearm fracture")


@pytest.mark.parametrize("bad", ["no front matter", "---\nname: x\n---\nbody", "---\nid: x\nname: y\nstatus: maybe\n---\nb"])
def test_a_malformed_pack_is_refused(bad):
    with pytest.raises(ValueError):
        parse_pack(bad)


def test_the_patients_history_the_core_and_their_pack_are_assembled_in_order():
    doc = assemble_medical_doc(CORE, parse_pack(PACK), HISTORY)
    order = [doc.index(s) for s in ("# Part 1.", "## Role", "# Condition: Forearm", "# Part 3.", "- Exact surgery date", "# Core Principle")]
    assert order == sorted(order)
    assert "Surgery type: **unknown**" not in doc  # the patient's own Part 5 replaces the default
    assert CONDITION_MARKER not in doc and NO_PACK_NOTICE not in doc


def test_without_a_pack_or_history_the_core_says_so():
    doc = assemble_medical_doc(CORE, None, "")
    assert NO_PACK_NOTICE in doc
    assert "No history recorded yet" in doc
    assert "Surgery type: **unknown**" in doc  # the default unknowns


def test_the_legacy_document_yields_only_the_patients_own_parts():
    legacy = "# Title\n\n> note about the history\n\n" + HISTORY.replace("# Part 5.", "# Part 2. Master Prompt\n## Role\nrules\n\n# Part 5.") + "\n# Core Principle\nx\n"
    history = history_from_legacy_doc(legacy)
    assert history.startswith("# Part 1. Patient History")
    assert "Both forearm bones" in history and "Exact surgery date" in history
    assert "## Role" not in history and "# Core Principle" not in history
    assert "note about the history" not in history  # the doc's own notes stay behind
