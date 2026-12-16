from datetime import datetime

import pytest

from virtual_surgeon.domain.care import Agent, CareEvent, CareKind
from virtual_surgeon.domain.facts import Source


def event(**overrides) -> CareEvent:
    fields = dict(
        id=None, patient_id=1, kind=CareKind.COACH_NOTE, agent=Agent.COACH, source=Source.PATIENT_REPORTED,
        summary="Pain rose from 2 to 4 during elbow bends.", occurred_at=datetime(2026, 12, 15, 9, 0),
    )
    fields.update(overrides)
    return CareEvent(**fields)


def test_an_event_carries_who_wrote_it_and_where_the_fact_came_from():
    e = event()
    assert e.agent is Agent.COACH and e.source is Source.PATIENT_REPORTED and e.data == {}


def test_a_summary_is_one_short_line():
    with pytest.raises(ValueError):
        event(summary="")
    with pytest.raises(ValueError):
        event(summary="x" * 401)
    assert event(summary="first line\nsecond line").summary == "first line second line"


def test_model_written_text_is_its_own_source():
    assert event(source=Source.MODEL_WRITTEN).source.value == "model_written"


def test_safety_flags_are_marked_as_such():
    assert event(kind=CareKind.SAFETY_FLAG).is_safety
    assert not event(kind=CareKind.COACH_NOTE).is_safety
