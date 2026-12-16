"""How the shared record's journal reads inside an agent's context (see application/care_record.py)."""

from __future__ import annotations

from collections.abc import Sequence

from virtual_surgeon.domain.care import Agent, CareEvent, CareKind

# What each agent reads from the journal. The consultant already gets measurements, chat summaries,
# photos and records from their own tables, so it reads only what other parts of the app wrote.
VIEW_KINDS: dict[str, tuple[CareKind, ...]] = {
    "consultant": (CareKind.SAFETY_FLAG, CareKind.REHAB_SESSION, CareKind.PROGRAM_CHANGE, CareKind.COACH_NOTE,
                   CareKind.CONSULT_NOTE, CareKind.REPORT_FACT, CareKind.PATIENT_DETAILS, CareKind.DOCUMENT,
                   CareKind.OBSERVATION, CareKind.CHECK_IN),
    # The coach reads its program and sessions from their own tables; from the journal it needs what the
    # consultant learned, warning signs, and its own notes.
    "coach": (CareKind.SAFETY_FLAG, CareKind.CONSULTATION_SUMMARY, CareKind.CONSULT_NOTE, CareKind.COACH_NOTE,
              CareKind.DOCUMENT, CareKind.REPORT_FACT, CareKind.CHECK_IN),
}


# Kinds an open conversation hears about as news, but which the patient file already shows in full ("About the
# patient", "From the patient's reports", the records and photo observations), so the file leaves their journal lines out.
FILE_SHOWS_IN_FULL = frozenset({CareKind.REPORT_FACT, CareKind.PATIENT_DETAILS, CareKind.DOCUMENT, CareKind.OBSERVATION})


def _line(e: CareEvent) -> str:
    return f"- {e.occurred_at:%Y-%m-%d %H:%M} ({e.kind.value}, source: {e.source.value}): {e.summary}"


def events_block(events: Sequence[CareEvent]) -> str:
    """Warning signs first (they are never dropped), then what rehab and consultation left for each other."""
    safety = [e for e in events if e.is_safety]
    rehab = [e for e in events if not e.is_safety and e.agent is Agent.COACH]
    consult = [e for e in events if not e.is_safety and e.agent is not Agent.COACH]
    parts = []
    if safety:
        parts.append("## Recent warning signs (from the app's safety net)\n" + "\n".join(map(_line, safety)))
    if rehab:
        parts.append("## From rehabilitation (the rehab coach and its session log; pain scores are patient_reported)\n"
                     + "\n".join(map(_line, rehab)))
    if consult:
        parts.append("## From consultation (notes left for the other parts of the app)\n" + "\n".join(map(_line, consult)))
    return "\n\n".join(parts)


def news_note(events: Sequence[CareEvent]) -> str:
    """What happened elsewhere in the app since this conversation read the patient's file."""
    return "[New in the patient's shared record since this conversation began:\n" + "\n".join(map(_line, events)) + "]"
