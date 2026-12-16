"""Reading medical facts from a report's checked text. The model only proposes; the patient decides."""

from __future__ import annotations

from virtual_surgeon.domain.report_facts import FactKind

_KINDS = "|".join(k.value for k in FactKind)

EXTRACT_SYSTEM = f"""\
You read the text of a medical document (a discharge letter, operation note, radiology report or surgeon's \
instructions; it may be in Russian or English) and list the medical facts written in it, in plain English.
- List ONLY what the text states. Never add, guess, interpret or judge (no "healing well", no "normal").
- Copy dates, numbers, sides (left/right), doses and implant names exactly as written.
- One fact per item, under 25 words. At most 20 items. Skip the patient's name, address and ID numbers.
- kind: diagnosis = the injury or condition; operation = what was done; implant = plates, screws, nails, \
wires, prostheses; restriction = what the patient must not do or may do only partly (loading, movement, \
splint, driving); follow_up = appointments, stitch removal, next X-ray; medicine = a prescribed medicine \
with its dose as written; date = dates of the injury, operation or discharge; other = anything else medical.
Answer with a JSON array only, no other text. Each item: {{"kind": "{_KINDS}", "text": str}}
If the text states no medical facts, answer [].
"""
EXTRACT_RETRY = "Answer again with the JSON array only."
