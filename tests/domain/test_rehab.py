"""Rehab rules in code: who may prescribe, when to stop, and how a session moves from set to set."""

from datetime import date

import pytest

from virtual_surgeon.domain.facts import Source
from virtual_surgeon.domain.rehab import (
    ItemStatus,
    Prescriber,
    ProgramItem,
    SessionState,
    StopReason,
    Symptom,
    check_stop,
    pre_check,
)


def item(**overrides) -> ProgramItem:
    fields = dict(
        id=1, patient_id=1, name="Elbow bends", body_part="elbow", instructions="Bend and straighten slowly, no forcing.",
        sets=3, reps=10, hold_seconds=None, sessions_per_day=3, limits="stop at pain 4/10", pain_limit=4,
        approved_by=Prescriber.PHYSIO, approved_on=date(2026, 12, 10), source=Source.CONFIRMED_BY_DOC,
        status=ItemStatus.ACTIVE,
    )
    fields.update(overrides)
    return ProgramItem(**fields)


# ---- who may prescribe ----

def test_an_item_counts_only_once_someone_who_treats_the_patient_approved_it():
    assert item().exercisable
    assert not item(status=ItemStatus.PROPOSED, approved_by=None, approved_on=None).exercisable


def test_an_active_item_must_say_who_approved_it_and_when():
    with pytest.raises(ValueError):
        item(approved_by=None)
    with pytest.raises(ValueError):
        item(approved_on=None)


def test_numbers_cannot_be_negative_or_absurd():
    with pytest.raises(ValueError):
        item(reps=0)
    with pytest.raises(ValueError):
        item(sets=50)


# ---- before the session ----

def test_a_warning_sign_blocks_the_session():
    assert pre_check(pain=2, symptoms=set(), warning_sign=True, pain_limit=None) is StopReason.WARNING_SIGN


def test_new_numbness_or_a_wound_change_blocks_the_session():
    assert pre_check(pain=1, symptoms={Symptom.NUMBNESS}, warning_sign=False, pain_limit=None) is StopReason.NUMBNESS
    assert pre_check(pain=1, symptoms={Symptom.SWELLING_OR_WOUND}, warning_sign=False, pain_limit=None) is StopReason.SWELLING_OR_WOUND


def test_too_much_pain_before_starting_means_rest_today():
    assert pre_check(pain=6, symptoms=set(), warning_sign=False, pain_limit=None) is StopReason.PAIN_OVER_LIMIT
    assert pre_check(pain=4, symptoms=set(), warning_sign=False, pain_limit=3) is StopReason.PAIN_OVER_LIMIT
    assert pre_check(pain=3, symptoms=set(), warning_sign=False, pain_limit=4) is None


# ---- during the session ----

def test_sharp_pain_a_block_or_a_snap_stops_at_once():
    assert check_stop(pain_before=2, pain_now=2, pain_limit=None, symptoms={Symptom.SHARP_PAIN}) is StopReason.SHARP_PAIN
    assert check_stop(pain_before=2, pain_now=2, pain_limit=None, symptoms={Symptom.BLOCK_OR_SNAP}) is StopReason.BLOCK_OR_SNAP


def test_the_prescribed_pain_limit_wins_over_the_default():
    assert check_stop(pain_before=1, pain_now=5, pain_limit=4, symptoms=set()) is StopReason.PAIN_OVER_LIMIT
    assert check_stop(pain_before=1, pain_now=4, pain_limit=4, symptoms=set()) is StopReason.PAIN_RISE  # still +3


def test_without_a_limit_a_rise_of_two_points_or_pain_above_five_stops():
    assert check_stop(pain_before=2, pain_now=4, pain_limit=None, symptoms=set()) is StopReason.PAIN_RISE
    assert check_stop(pain_before=5, pain_now=6, pain_limit=None, symptoms=set()) is StopReason.PAIN_OVER_LIMIT
    assert check_stop(pain_before=2, pain_now=3, pain_limit=None, symptoms=set()) is None


# ---- moving through the program ----

def test_a_session_walks_every_set_of_every_item_in_order():
    state = SessionState.begin([item(id=1, sets=2), item(id=2, name="Wrist circles", sets=1)])
    seen = []
    while not state.done:
        seen.append((state.item.id, state.set_no))
        state = state.after_set()
    assert seen == [(1, 1), (1, 2), (2, 1)]


def test_a_session_with_nothing_exercisable_cannot_begin():
    with pytest.raises(ValueError):
        SessionState.begin([item(status=ItemStatus.PROPOSED, approved_by=None, approved_on=None)])
