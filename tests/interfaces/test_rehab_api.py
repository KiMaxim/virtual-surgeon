"""The rehab API: the page drives the program, the session player and the coach through it."""

import json
from dataclasses import replace
from datetime import date

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tests.fakes import FakeModel
from virtual_surgeon.application.care_record import CareRecord
from virtual_surgeon.application.exercise_tracking import ExerciseTracker
from virtual_surgeon.application.rehab import RehabCoach, RehabService, SessionPlayer
from virtual_surgeon.domain.medical_records import RecordKind
from virtual_surgeon.interfaces.web.rehab_routes import RehabApi, add_rehab_routes

DOC = "# Part 2\n## Rehabilitation Exercises and Progress Tracking\nNever invent a program.\n"
ELBOW = {"name": "Elbow bends", "body_part": "elbow", "instructions": "Bend slowly.", "sets": 2, "reps": 10,
         "sessions_per_day": 3, "limits": "", "pain_limit": None, "prescribed_by": "physio", "approved_on": "2026-12-10"}


@pytest.fixture
def setup(repos):
    record = CareRecord(repos.patients, repos.measurements, repos.chats, repos.observations, repos.records, repos.events,
                        medical_doc=DOC, today=lambda: date(2026, 12, 15), rehab=repos.rehab)
    model = FakeModel(reply="Bend slowly, then straighten.")
    api = RehabApi(RehabService(repos.rehab, record), SessionPlayer(repos.rehab, record),
                   RehabCoach(record, repos.rehab, model, DOC), repos.records, ExerciseTracker())
    app = FastAPI()
    add_rehab_routes(app, api)
    return TestClient(app), repos, model


def test_an_exercise_typed_in_shows_in_the_program(setup):
    client, _, _ = setup
    assert client.post("/api/rehab/items", json=ELBOW).status_code == 200
    program = client.get("/api/rehab").json()["program"]
    assert [i["name"] for i in program] == ["Elbow bends"] and program[0]["source"] == "patient_reported"


def test_a_bad_exercise_is_refused_with_a_reason(setup):
    client, _, _ = setup
    r = client.post("/api/rehab/items", json={**ELBOW, "reps": 0})
    assert r.status_code == 422


def test_a_whole_session_through_the_api(setup):
    client, repos, _ = setup
    client.post("/api/rehab/items", json=ELBOW)
    start = client.post("/api/rehab/session/start", json={"pain": 2, "symptoms": [], "note": ""}).json()
    assert start["allowed"] and start["step"]["set_no"] == 1
    assert client.post("/api/rehab/session/set", json={"reps": 10, "pain": 2, "symptoms": []}).json()["step"]["set_no"] == 2
    assert client.post("/api/rehab/session/set", json={"reps": 10, "pain": 2, "symptoms": []}).json()["finished"]
    done = client.post("/api/rehab/session/finish", json={"pain": 2}).json()
    assert done["completed"] is True
    assert client.get("/api/rehab").json()["recent"][-1]["completed"] is True


def test_a_stop_rule_ends_the_set_with_its_message(setup):
    client, _, _ = setup
    client.post("/api/rehab/items", json=ELBOW)
    client.post("/api/rehab/session/start", json={"pain": 1, "symptoms": [], "note": ""})
    r = client.post("/api/rehab/session/set", json={"reps": 4, "pain": 1, "symptoms": ["block_or_snap"]}).json()
    assert r["stopped"] == "block_or_snap" and "surgeon" in r["message"]


def test_logging_a_set_without_a_session_is_a_conflict(setup):
    client, _, _ = setup
    assert client.post("/api/rehab/session/set", json={"reps": 4, "pain": 1, "symptoms": []}).status_code == 409


def test_a_proposal_from_a_document_is_confirmed_through_the_api(setup):
    client, repos, model = setup
    sheet = repos.records.add(repos.patients.get_or_create().id, RecordKind.DOCUMENT, None, "Wrist circles 1x5")
    repos.records.update(replace(sheet, text_checked=True))
    model.reply = json.dumps([{"name": "Wrist circles", "body_part": "wrist", "sets": 1, "reps": 5}])
    proposed = client.post("/api/rehab/extract", json={"record_id": sheet.id}).json()["proposed"]
    assert [p["name"] for p in proposed] == ["Wrist circles"] and client.get("/api/rehab").json()["program"] == []
    r = client.post(f"/api/rehab/items/{proposed[0]['id']}/confirm", json={"approved_by": "surgeon", "approved_on": "2026-12-12"})
    assert r.status_code == 200
    assert [i["name"] for i in client.get("/api/rehab").json()["program"]] == ["Wrist circles"]


def test_the_coach_explains_an_exercise_over_the_socket(setup):
    client, _, _ = setup
    item = client.post("/api/rehab/items", json=ELBOW).json()
    with client.websocket_connect("/ws/rehab") as ws:
        ws.send_json({"type": "explain", "item_id": item["id"]})
        events = []
        while (e := ws.receive_json())["type"] != "done":
            events.append(e)
    assert "".join(e["text"] for e in events if e["type"] == "chunk").startswith("Bend slowly")


def test_an_elbow_set_is_counted_by_the_camera_and_saved_with_its_angle(setup):
    client, repos, _ = setup
    client.post("/api/rehab/items", json=ELBOW)
    client.post("/api/rehab/items", json={**ELBOW, "name": "Finger fists", "body_part": "fingers"})
    step = client.post("/api/rehab/session/start", json={"pain": 1, "symptoms": [], "note": ""}).json()["step"]
    assert step["camera"] is True and step["body_part"] == "elbow"
    started = client.post("/api/rehab/track/start", json={"mode": "reps", "target": 10}).json()
    assert started["active"] and started["reps"] == 0
    assert client.get("/api/rehab/track").json()["mode"] == "reps"
    result = client.post("/api/rehab/track/stop").json()
    assert result["active"] is True and client.get("/api/rehab/track").json()["active"] is False
    r = client.post("/api/rehab/session/set", json={"reps": 9, "pain": 1, "symptoms": [], "counted_by": "camera", "angle": 168.5})
    assert r.status_code == 200
    sets = repos.rehab.sets(repos.rehab.recent_sessions(repos.patients.get_or_create().id)[-1].id)
    assert (sets[0].counted_by, sets[0].angle_deg, sets[0].reps_done) == ("camera", 168.5, 9)
    client.post("/api/rehab/session/set", json={"reps": 10, "pain": 1, "symptoms": []})
    fingers = client.get("/api/rehab").json()["session"]["step"]
    assert fingers["item_name"] == "Finger fists" and fingers["camera"] is False  # the camera can't see fingers


def test_a_hold_without_seconds_or_a_strange_count_is_refused(setup):
    client, _, _ = setup
    assert client.post("/api/rehab/track/start", json={"mode": "hold"}).status_code == 422
    assert client.post("/api/rehab/session/set", json={"reps": 1, "pain": 1, "symptoms": [], "counted_by": "robot"}).status_code == 422


def test_the_patient_can_correct_the_part_when_confirming(setup):
    client, repos, model = setup
    sheet = repos.records.add(repos.patients.get_or_create().id, RecordKind.DOCUMENT, None, "Elbow bends 3x10")
    repos.records.update(replace(sheet, text_checked=True))
    model.reply = json.dumps([{"name": "Elbow bends", "body_part": "other", "sets": 3, "reps": 10}])
    item = client.post("/api/rehab/extract", json={"record_id": sheet.id}).json()["proposed"][0]
    r = client.post(f"/api/rehab/items/{item['id']}/confirm", json={"approved_by": "physio", "approved_on": "2026-12-14", "body_part": "elbow"})
    assert r.json()["body_part"] == "elbow"
    assert client.post(f"/api/rehab/items/{item['id']}/confirm", json={"approved_by": "physio", "approved_on": "2026-12-14", "body_part": "tail"}).status_code == 422
