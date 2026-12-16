import logging
import threading
import time

import numpy as np
import pytest
from fastapi.testclient import TestClient

from tests.fakes import FakeModel, FakeTextReader, FakeVisionModel
from tests.helpers import side_view
from virtual_surgeon.application.consultant import ChatService
from virtual_surgeon.application.measuring import MeasureController
from virtual_surgeon.application.observer import ObserverService
from virtual_surgeon.application.records import RecordsService
from virtual_surgeon.application.report_facts import ReportFactsService
from virtual_surgeon.bootstrap import build_repositories
from virtual_surgeon.infrastructure.voice.not_connected import NotConnectedSpeechToText
from virtual_surgeon.interfaces.web.app import create_app
from virtual_surgeon.interfaces.web.camera_worker import CameraWorker

H, W = 720, 1280
SCAR_ANSWER = (
    '{"image_type":"skin_photo","body_area":"forearm_or_wrist","quality":{"usable":true,"problems":[]},'
    '"wound":{"visible":true,"covering":"uncovered","redness":"edges_only","discharge":"none","edges":"closed","swelling":"none"},'
    '"hand":{"visible":false}}'
)
XRAY_ANSWER = '{"image_type":"xray","body_area":"forearm_or_wrist","quality":{"usable":true,"problems":[]}}'
FACTS_ANSWER = '[{"kind": "implant", "text": "Plate fixation of radius and ulna"}, {"kind": "follow_up", "text": "Control in 4 weeks"}]'
REPORT = "X-RAY LEFT FOREARM, 2 VIEWS. Plate fixation of radius and ulna. Alignment satisfactory. Control in 4 weeks, sooner if pain increases."


def make_app(repos, ctrl, worker, model=None, vision_reply=SCAR_ANSWER, text=""):
    pid = repos.patients.get_or_create().id
    chat = ChatService(
        repos.patients, repos.measurements, repos.chats, repos.observations, repos.records,
        model or FakeModel(reply="I hear you."), medical_doc="# Part 2\nrules",
    )
    observer = ObserverService(FakeVisionModel(vision_reply), repos.photos, repos.observations, pid, medical_doc="# Part 2\nrules")
    records = RecordsService(repos.photos, FakeTextReader(text), observer, repos.records, pid)
    facts = ReportFactsService(repos.facts, repos.records, FakeModel(reply=FACTS_ANSWER), pid)
    return create_app(
        ctrl, chat, worker, repos.patients, repos.measurements, repos.chats, records=records, observations=repos.observations,
        profiles=repos.profiles, speech_to_text=NotConnectedSpeechToText(), facts=facts,
    )


class FakeSource:
    def __init__(self) -> None:
        rng = np.random.default_rng(0)
        self.frame = np.clip(120 + rng.integers(-40, 40, (H, W, 3)), 0, 255).astype(np.uint8)
        self.released = False

    def read(self) -> tuple[bool, np.ndarray | None]:
        time.sleep(1 / 120)
        return True, self.frame.copy()

    def release(self) -> None:
        self.released = True


class FakeEstimator:
    def detect(self, frame, timestamp_ms, side):
        return side_view(25)

    def close(self) -> None:
        pass


@pytest.fixture
def repos(repos):
    """The shared throwaway repositories, with the right arm recorded as operated."""
    repos.patients.set_operated_side(repos.patients.get_or_create().id, "right")
    return repos


@pytest.fixture
def ctrl(repos):
    return MeasureController(repos.patients, repos.measurements)


def wait_until(cond, timeout=3.0):
    deadline = time.monotonic() + timeout
    while not cond() and time.monotonic() < deadline:
        time.sleep(0.01)
    return cond()


@pytest.fixture
def opened():
    return []


@pytest.fixture
def open_source(opened):
    def open_():
        src = FakeSource()
        opened.append(src)
        return src

    return open_


class Watcher:
    """A browser tab watching the stream: keeps pulling frames in the background."""

    def __init__(self, worker: CameraWorker) -> None:
        self._frames = worker.frames()
        self._stop = False
        self.count = 0
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self) -> None:
        for _ in self._frames:
            self.count += 1
            if self._stop:
                break

    def leave(self) -> None:
        self._stop = True
        self._thread.join(timeout=3)


def make_worker(ctrl, open_source, **kw):
    return CameraWorker(ctrl, open_source=open_source, make_estimator=FakeEstimator, idle_release_s=0.1, **kw)


@pytest.fixture
def worker(ctrl, open_source):
    w = make_worker(ctrl, open_source)
    watcher = Watcher(w)  # a page watching the video keeps the camera on
    wait_until(lambda: ctrl.snapshot()["best"] is not None)
    yield w
    watcher.leave()
    w.stop()


@pytest.fixture
def client(repos, ctrl, worker):
    with TestClient(make_app(repos, ctrl, worker)) as c:
        yield c


# --- camera lifecycle: on only while someone is watching ---

def test_camera_stays_off_until_someone_watches(ctrl, open_source, opened):
    w = make_worker(ctrl, open_source)
    time.sleep(0.2)
    assert opened == []
    assert not w.camera_on
    w.stop()


def test_watching_opens_camera_and_measures(ctrl, open_source):
    w = make_worker(ctrl, open_source)
    assert next(w.frames())[:2] == b"\xff\xd8"
    watcher = Watcher(w)
    assert w.camera_on
    assert wait_until(lambda: ctrl.snapshot()["best_deficit"] is not None)
    assert ctrl.snapshot()["best_deficit"] == pytest.approx(25.0, abs=0.5)
    watcher.leave()
    w.stop()


def test_camera_is_released_after_the_last_viewer_leaves(ctrl, open_source, opened):
    w = make_worker(ctrl, open_source)
    viewer = w.frames()
    next(viewer)
    viewer.close()
    assert wait_until(lambda: opened[0].released)
    assert wait_until(lambda: not w.camera_on)
    w.stop()


def test_camera_stays_on_while_another_viewer_keeps_watching(ctrl, open_source, opened):
    w = make_worker(ctrl, open_source)
    first, second = w.frames(), w.frames()
    next(first)
    next(second)
    first.close()
    deadline = time.monotonic() + 0.4  # longer than idle_release_s
    while time.monotonic() < deadline:
        next(second)  # a watching browser keeps pulling frames
    assert not opened[0].released
    second.close()
    assert wait_until(lambda: opened[0].released)
    w.stop()


def test_camera_is_released_when_a_viewer_vanishes_without_closing(ctrl, open_source, opened):
    """Starlette does not close the frame iterator promptly when the browser disconnects."""
    w = make_worker(ctrl, open_source)
    abandoned = w.frames()
    next(abandoned)  # pulled once, then never again and never closed
    assert wait_until(lambda: opened[0].released)
    assert not w.camera_on
    w.stop()


def test_camera_idle_time_counts_from_when_it_was_last_on(ctrl, open_source, opened):
    """The observer's judge waits for the app to be idle; a camera in use (or just closed) is not idle."""
    w = make_worker(ctrl, open_source)
    assert w.idle_seconds() > 1e6  # never used: no reason to wait
    viewer = w.frames()
    next(viewer)
    assert w.idle_seconds() == 0.0  # on now
    viewer.close()
    assert wait_until(lambda: not w.camera_on)
    assert 0.0 < w.idle_seconds() < 1.0  # just released
    w.stop()


def test_the_app_keeps_the_camera_warm_between_pages():
    """Reopening the Mac camera takes ~1.5 s (measured 2026-12-16), so switching pages must not release it."""
    import inspect

    assert inspect.signature(CameraWorker).parameters["idle_release_s"].default >= 10.0


def test_camera_reopens_for_a_new_viewer(ctrl, open_source, opened):
    w = make_worker(ctrl, open_source)
    viewer = w.frames()
    next(viewer)
    viewer.close()
    wait_until(lambda: not w.camera_on)
    again = w.frames()
    next(again)
    assert len(opened) == 2
    again.close()
    w.stop()


def test_camera_open_failure_is_reported(ctrl):
    def broken():
        raise RuntimeError("Could not open the camera")

    w = make_worker(ctrl, broken)
    assert list(w.frames()) == []
    assert "camera" in (w.error or "").lower()
    w.stop()


def test_camera_read_failure_is_reported(ctrl):
    class Broken(FakeSource):
        def read(self) -> tuple[bool, np.ndarray | None]:
            return False, None

    w = make_worker(ctrl, Broken)
    assert list(w.frames()) == []
    assert "stopped sending frames" in (w.error or "")
    w.stop()


def test_pose_model_failure_is_reported(ctrl, open_source):
    def no_model():
        raise FileNotFoundError("Pose model not found")

    w = CameraWorker(ctrl, open_source=open_source, make_estimator=no_model, idle_release_s=0.1)
    assert list(w.frames()) == []
    assert "Pose model not found" in (w.error or "")
    w.stop()


def test_set_operated_side_via_api(client):
    state = client.post("/api/operated-side", json={"side": "left"}).json()
    assert (state["operated_side"], state["side"]) == ("left", "left")


def test_invalid_operated_side_is_rejected(client):
    assert client.post("/api/operated-side", json={"side": "both"}).status_code == 400


def test_camera_does_not_track_pose_before_the_side_is_chosen(tmp_path, open_source):
    class StrictEstimator(FakeEstimator):
        def detect(self, frame, timestamp_ms, side):
            assert side is not None, "pose tracked for an unknown arm"
            return super().detect(frame, timestamp_ms, side)

        def close(self) -> None:
            pass

    unknown = build_repositories(f"sqlite:///{tmp_path / 'u.db'}", tmp_path / "photos")
    ctrl = MeasureController(unknown.patients, unknown.measurements)
    w = CameraWorker(ctrl, open_source=open_source, make_estimator=StrictEstimator, idle_release_s=0.1)
    frames = w.frames()
    next(frames)
    next(frames)
    assert w.error is None
    assert "Choose which arm was operated" in ctrl.snapshot()["issues"][0]
    frames.close()
    w.stop()


def test_index_page_has_operated_side_picker(client):
    html = client.get("/app").text
    assert 'id="side-left"' in html and 'id="side-right"' in html


def test_state_reports_camera_on(client):
    assert client.get("/api/state").json()["camera_on"] is True


def test_index_page_has_camera_toggle(client):
    assert 'id="camera-toggle"' in client.get("/app").text


def test_index_page_has_video_and_chat(client):
    html = client.get("/app").text
    assert 'id="video"' in html and 'id="chat-log"' in html
    assert "`/video?t=" in client.get("/static/app.js").text  # the camera starts when the Measure page shows


def test_snapshot_jpeg(client):
    r = client.get("/snapshot.jpg")
    assert r.status_code == 200
    assert r.headers["content-type"] == "image/jpeg"


def test_state_has_live_reading(client):
    state = client.get("/api/state").json()
    assert state["arm"] == "operated"
    assert state["angle"] == pytest.approx(155.0, abs=0.5)
    assert state["camera_error"] is None


def test_save_then_history(client):
    assert client.post("/api/save").json()["status"].startswith("Saved")
    history = client.get("/api/history").json()
    assert history[0]["deficit"] == pytest.approx(25.0, abs=0.5)


def test_toggle_arm_and_reset(client):
    assert client.post("/api/toggle-arm").json()["arm"] == "healthy"
    assert client.post("/api/reset").json()["status"] == "Session best cleared"


def test_chat_streams_reply_over_websocket(client):
    with client.websocket_connect("/ws/chat") as ws:
        ws.send_json({"text": "my thumb burns"})
        events = []
        while (e := ws.receive_json())["type"] != "done":
            events.append(e)
    assert "".join(e["text"] for e in events if e["type"] == "chunk") == "I hear you."


def test_chat_safety_event_first(client):
    with client.websocket_connect("/ws/chat") as ws:
        ws.send_json({"text": "there is pus"})
        first = ws.receive_json()
        while ws.receive_json()["type"] != "done":
            pass
    assert first["type"] == "safety"


def test_chat_messages_survive_page_reload(client):
    with client.websocket_connect("/ws/chat") as ws:
        ws.send_json({"text": "elbow tight"})
        while ws.receive_json()["type"] != "done":
            pass
    msgs = client.get("/api/chat/messages").json()
    assert [m["role"] for m in msgs] == ["user", "assistant"]


def test_end_chat_returns_summary_and_starts_fresh(client):
    with client.websocket_connect("/ws/chat") as ws:
        ws.send_json({"text": "elbow tight"})
        while ws.receive_json()["type"] != "done":
            pass
    assert client.post("/api/chat/end").json()["summary"] == "I hear you."
    assert client.get("/api/chat/messages").json() == []


def test_empty_chat_message_is_ignored(client):
    with client.websocket_connect("/ws/chat") as ws:
        ws.send_json({"text": "   "})
        assert ws.receive_json()["type"] == "done"


def test_event_json_covers_every_chat_event():
    from virtual_surgeon.application.consultant import ErrorEvent, NoteEvent, ReplyChunk, SafetyEvent
    from virtual_surgeon.interfaces.web.app import _event_json

    kinds = [_event_json(cls("x"))["type"] for cls in (SafetyEvent, ReplyChunk, ErrorEvent, NoteEvent)]
    assert kinds == ["safety", "chunk", "error", "note"]


def test_index_page_handles_note_events(client):
    assert 'ev.type === "note"' in client.get("/static/app.js").text



# --- photos: camera snapshot / upload -> observer -> chat ---

def a_jpeg() -> bytes:
    import cv2

    img = np.clip(120 + np.random.default_rng(1).integers(-40, 40, (300, 400, 3)), 0, 255).astype(np.uint8)
    return cv2.imencode(".jpg", img)[1].tobytes()


def test_camera_photo_is_analysed_and_viewable(client):
    result = client.post("/api/images/capture").json()
    assert result["kind"] == "observation" and result["record"] is None
    obs = result["observation"]
    assert obs["status"] == "described"
    assert "redness only along the edges" in obs["summary"]
    assert "whether the bones have healed" in obs["cannot_assess"]
    photo = client.get(obs["photo_url"])
    assert photo.status_code == 200 and photo.headers["content-type"] == "image/jpeg"
    assert photo.headers["cache-control"] == "no-store"


def test_camera_photo_is_not_mirrored(worker):
    import cv2

    jpeg = worker.capture_best()
    img = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
    source = FakeSource().frame
    assert np.abs(img.astype(int) - source.astype(int)).mean() < np.abs(img.astype(int) - source[:, ::-1].astype(int)).mean()


def test_camera_photo_needs_the_camera_on(repos, ctrl, open_source):
    idle = make_worker(ctrl, open_source)  # nobody is watching the video
    with TestClient(make_app(repos, ctrl, idle)) as c:
        r = c.post("/api/images/capture")
    idle.stop()
    assert r.status_code == 409 and "camera" in r.json()["detail"].lower()


def test_uploaded_photo_is_analysed(client):
    r = client.post("/api/images/upload", content=a_jpeg(), headers={"Content-Type": "image/jpeg"})
    assert r.status_code == 200 and r.json()["observation"]["status"] == "described"


def test_upload_that_is_not_an_image_is_refused(client):
    r = client.post("/api/images/upload", content=b"%PDF-1.4", headers={"Content-Type": "application/pdf"})
    assert r.status_code == 400 and "image" in r.json()["detail"]


def test_photo_can_be_deleted(client):
    obs = client.post("/api/images/upload", content=a_jpeg()).json()["observation"]
    assert client.delete(f"/api/photos/{obs['photo_id']}").json() == {"deleted": True}
    assert client.get(obs["photo_url"]).status_code == 404


def test_photo_ids_are_checked(client):
    assert client.get("/api/photos/..%2F..%2Fetc").status_code == 404
    assert client.get("/api/photos/not-a-photo-id").status_code == 404


def chat_turn(client, request) -> list[dict]:
    with client.websocket_connect("/ws/chat") as ws:
        ws.send_json(request)
        events = []
        while (e := ws.receive_json())["type"] != "done":
            events.append(e)
    return events


def test_observation_is_discussed_in_the_chat_and_kept_on_reload(client):
    obs = client.post("/api/images/upload", content=a_jpeg()).json()["observation"]
    events = chat_turn(client, {"type": "observation", "id": obs["id"]})
    assert "".join(e["text"] for e in events if e["type"] == "chunk") == "I hear you."
    msgs = client.get("/api/chat/messages").json()
    assert msgs[0]["role"] == "observation" and msgs[0]["observation"]["id"] == obs["id"]
    assert msgs[1]["role"] == "assistant"


# --- medical records: X-rays and documents ---

def test_an_xray_upload_becomes_a_record_that_can_be_dated_and_annotated(repos, ctrl, worker):
    with TestClient(make_app(repos, ctrl, worker, vision_reply=XRAY_ANSWER)) as c:
        result = c.post("/api/images/upload", content=a_jpeg()).json()
        assert result["kind"] == "xray"
        rec = result["record"]
        assert rec["kind"] == "xray" and rec["photo_url"] and rec["record_date"] is None
        assert c.get(rec["photo_url"]).status_code == 200

        r = c.patch(f"/api/records/{rec['id']}", json={"record_date": "2026-12-02", "notes": "Surgeon: callus forming", "text": "", "text_checked": False})
        assert r.status_code == 200
        assert r.json()["record_date"] == "2026-12-02" and r.json()["notes"] == "Surgeon: callus forming"
        assert [x["id"] for x in c.get("/api/records").json()] == [rec["id"]]


def test_a_document_upload_returns_the_text_read_from_it(repos, ctrl, worker):
    with TestClient(make_app(repos, ctrl, worker, text=REPORT)) as c:
        result = c.post("/api/images/upload", content=a_jpeg()).json()
    assert result["kind"] == "document" and result["observation"] is None
    assert result["record"]["text"] == REPORT and result["record"]["text_checked"] is False
    assert result["record"]["source"] == "patient_reported"


def test_record_edits_are_validated(repos, ctrl, worker):
    with TestClient(make_app(repos, ctrl, worker, text=REPORT)) as c:
        rec = c.post("/api/images/upload", content=a_jpeg()).json()["record"]
        bad_date = c.patch(f"/api/records/{rec['id']}", json={"record_date": "02.12.2026", "notes": "", "text": REPORT, "text_checked": True})
        too_long = c.patch(f"/api/records/{rec['id']}", json={"record_date": None, "notes": "x" * 5000, "text": REPORT, "text_checked": True})
        missing = c.patch("/api/records/999", json={"record_date": None, "notes": "", "text": "", "text_checked": False})
    assert bad_date.status_code == 422 and too_long.status_code == 400 and missing.status_code == 404


def test_a_document_is_added_to_the_chat_checked_and_explained(repos, ctrl, worker):
    model = FakeModel(reply="This is an X-ray report. Questions for your surgeon:\n- Is the bone joining?")
    with TestClient(make_app(repos, ctrl, worker, model=model, text=REPORT)) as c:
        rec = c.post("/api/images/upload", content=a_jpeg()).json()["record"]
        assert chat_turn(c, {"type": "record", "id": rec["id"], "action": "add"}) == []

        refused = chat_turn(c, {"type": "record", "id": rec["id"], "action": "explain"})
        assert refused[0]["type"] == "error"  # not checked yet

        c.patch(f"/api/records/{rec['id']}", json={"record_date": "2026-12-02", "notes": "", "text": REPORT, "text_checked": True})
        events = chat_turn(c, {"type": "record", "id": rec["id"], "action": "explain"})
        assert "".join(e["text"] for e in events if e["type"] == "chunk").startswith("This is an X-ray report.")

        msgs = c.get("/api/chat/messages").json()
        assert msgs[0]["role"] == "record" and msgs[0]["record"]["id"] == rec["id"]
        assert msgs[0]["record"]["explanation"].startswith("This is an X-ray report.")
        assert msgs[0]["record"]["source"] == "confirmed_by_doc"
        assert msgs[-1]["role"] == "assistant"


def test_questions_for_the_surgeon_about_an_xray(repos, ctrl, worker):
    model = FakeModel(reply="Questions for your surgeon:\n- When can I start loading?")
    with TestClient(make_app(repos, ctrl, worker, model=model, vision_reply=XRAY_ANSWER)) as c:
        rec = c.post("/api/images/upload", content=a_jpeg()).json()["record"]
        chat_turn(c, {"type": "record", "id": rec["id"], "action": "add"})
        events = chat_turn(c, {"type": "record", "id": rec["id"], "action": "questions"})
    assert "".join(e["text"] for e in events if e["type"] == "chunk").startswith("Questions for your surgeon")


def test_deleting_a_records_photo_keeps_the_record(repos, ctrl, worker):
    with TestClient(make_app(repos, ctrl, worker, vision_reply=XRAY_ANSWER)) as c:
        rec = c.post("/api/images/upload", content=a_jpeg()).json()["record"]
        c.delete(f"/api/photos/{rec['photo_id']}")
        kept = c.get("/api/records").json()[0]
    assert kept["id"] == rec["id"] and kept["photo_url"] is None


def test_unknown_record_is_ignored(client):
    assert chat_turn(client, {"type": "record", "id": 999, "action": "add"}) == []
    assert chat_turn(client, {"type": "record", "id": "x", "action": "explain"}) == []


def test_unknown_observation_is_ignored(client):
    with client.websocket_connect("/ws/chat") as ws:
        ws.send_json({"type": "observation", "id": 999})
        assert ws.receive_json()["type"] == "done"


# --- logging: what broke is visible in the terminal and the log file ---

def test_failed_requests_are_logged_with_status_method_and_path(client, caplog):
    with caplog.at_level(logging.WARNING, logger="virtual_surgeon"):
        client.post("/api/observations/upload", content=b"x")  # a route an old page might still call
        client.get("/api/no-such-thing")
        client.post("/api/images/upload", content=b"%PDF-1.4")
    assert "410 POST /api/observations/upload" in caplog.text
    assert "404 GET /api/no-such-thing" in caplog.text
    assert "400 POST /api/images/upload" in caplog.text


def test_successful_requests_are_not_logged(client, caplog):
    with caplog.at_level(logging.INFO, logger="virtual_surgeon.web"):
        client.get("/api/state")
        client.get("/favicon.ico")
    assert caplog.text == ""


def test_a_crash_is_logged_with_its_traceback(repos, ctrl, worker, caplog, monkeypatch):
    def boom(self, image, source):
        raise RuntimeError("disk on fire")

    monkeypatch.setattr(RecordsService, "take_in", boom)
    with caplog.at_level(logging.ERROR, logger="virtual_surgeon"), TestClient(make_app(repos, ctrl, worker), raise_server_exceptions=False) as c:
        r = c.post("/api/images/upload", content=a_jpeg())
    assert r.status_code == 500
    assert "POST /api/images/upload" in caplog.text and "disk on fire" in caplog.text
    assert any(rec.exc_info for rec in caplog.records)


def test_a_chat_turn_that_crashes_is_logged(repos, ctrl, worker, caplog, monkeypatch):
    def boom(self, record):
        raise RuntimeError("explainer exploded")
        yield

    monkeypatch.setattr(ChatService, "explain_document", boom)
    with caplog.at_level(logging.ERROR, logger="virtual_surgeon"), TestClient(make_app(repos, ctrl, worker, text=REPORT)) as c:
        rec = c.post("/api/images/upload", content=a_jpeg()).json()["record"]
        events = chat_turn(c, {"type": "record", "id": rec["id"], "action": "explain"})
        assert chat_turn(c, {"text": "still there?"})  # the chat keeps working
    assert "explainer exploded" in caplog.text and "record explain" in caplog.text
    assert events[-1]["type"] == "error" and "explainer exploded" in events[-1]["text"]


def test_state_tells_the_page_which_server_run_it_talks_to(repos, ctrl, worker):
    with TestClient(make_app(repos, ctrl, worker)) as c:
        first = c.get("/api/state").json()["app_version"]
        assert first == c.get("/api/state").json()["app_version"]
    with TestClient(make_app(repos, ctrl, worker)) as c:
        assert c.get("/api/state").json()["app_version"] != first  # a restarted app is a new run


@pytest.mark.parametrize("old_path", ["/api/observations/capture", "/api/observations/upload"])
def test_an_out_of_date_page_is_told_to_reload(client, old_path):
    r = client.post(old_path, content=b"x")
    assert r.status_code == 410
    assert "Reload the page" in r.json()["detail"]  # old pages show `detail` as the chat note


def test_the_page_is_never_served_from_the_browser_cache(client):
    assert client.get("/app").headers["cache-control"] == "no-cache"


def test_page_assets_are_served_and_always_revalidated(client):
    for path, kind in (("/static/app.css", "text/css"), ("/static/app.js", "javascript")):
        r = client.get(path)
        assert r.status_code == 200 and kind in r.headers["content-type"]
        assert r.headers["cache-control"] == "no-cache"


def test_only_page_assets_are_served(client):
    assert client.get("/static/..%2Fapp.py").status_code == 404
    assert client.get("/static/index.html").status_code == 404  # the page itself is served at /
    assert client.get("/static/nope.js").status_code == 404


def test_a_startup_crash_is_logged_with_its_traceback(repos, ctrl, worker, caplog, monkeypatch):
    def too_long(self):
        raise ValueError("The chat instructions are too long for the model")

    monkeypatch.setattr(ChatService, "open", too_long)
    with caplog.at_level(logging.ERROR, logger="virtual_surgeon"), pytest.raises(ValueError), TestClient(make_app(repos, ctrl, worker)):
        pass
    assert "startup failed" in caplog.text and "too long for the model" in caplog.text


# --- patient journey: intro once, speakable sentences ---

def test_the_intro_is_shown_until_the_patient_has_seen_it(client):
    assert client.get("/api/profile").json()["intro_seen"] is False
    assert client.post("/api/profile/intro-seen").json()["intro_seen"] is True
    assert client.get("/api/profile").json()["intro_seen"] is True


def test_text_is_turned_into_speakable_sentences(client):
    r = client.post("/api/voice/sentences", json={"text": "## Result\nYou are **18°** short. Pain 6/10."})
    assert r.json() == {"sentences": ["Result.", "You are 18 degrees short.", "Pain 6 out of 10."]}


def test_new_static_files_are_served_and_others_stay_private(client):
    assert client.get("/static/motion.css").status_code == 200
    assert client.get("/static/journey.js").headers["content-type"].startswith("text/javascript")
    assert client.get("/static/../app.py").status_code == 404


def test_vendored_modules_and_the_heart_are_served_locally(client):
    for name in ("react.mjs", "react-dom.mjs", "react-dom-client.mjs", "scheduler.mjs", "ogl.mjs"):
        r = client.get(f"/static/vendor/{name}")
        assert r.status_code == 200 and r.headers["content-type"].startswith("text/javascript"), name
    for name in ("dither-veil.js", "strands.js"):
        assert client.get(f"/static/{name}").headers["content-type"].startswith("text/javascript"), name
    assert client.get("/static/heart.svg").headers["content-type"].startswith("image/svg+xml")
    assert client.get("/static/vendor/LICENSES.md").status_code == 404  # only the modules the page loads
    assert client.get("/static/vendor/..%2F..%2Fapp.py").status_code == 404


def test_fonts_are_self_hosted(client):
    r = client.get("/static/fonts/hanken-grotesk-latin.woff2")
    assert r.status_code == 200 and r.headers["content-type"] == "font/woff2"
    assert client.get("/static/fonts/atkinson-hyperlegible-next-latin.woff2").status_code == 200
    assert client.get("/static/fonts/../app.py").status_code == 404
    assert client.get("/static/fonts/missing.woff2").status_code == 404


def test_the_site_opens_at_the_root_and_the_app_at_app(client):
    site = client.get("/")
    assert site.status_code == 200 and site.headers["cache-control"] == "no-cache"
    assert 'id="root"' in site.text and "/site/assets/" in site.text
    assert 'id="chat-log"' in client.get("/app").text


def test_built_site_files_are_served_and_nothing_else(client):
    from virtual_surgeon.interfaces.web.app import SITE_DIR

    name = next((SITE_DIR / "assets").glob("*.js")).name
    r = client.get(f"/site/assets/{name}")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/javascript")
    assert "immutable" in r.headers["cache-control"]  # file names carry a content hash
    assert client.get("/site/assets/..%2F..%2Fapp.py").status_code == 404
    assert client.get("/site/assets/missing.js").status_code == 404


def test_without_a_built_site_the_root_opens_the_app(client, monkeypatch, tmp_path):
    import virtual_surgeon.interfaces.web.app as web

    monkeypatch.setattr(web, "SITE_DIR", tmp_path)
    r = client.get("/", follow_redirects=False)
    assert r.status_code in (302, 307) and r.headers["location"] == "/app"


def test_a_call_turn_is_heard_spoken_and_ends_listening(client):
    with client.websocket_connect("/ws/call") as ws:
        ws.send_json({"type": "text", "text": "My elbow is stiff"})
        events = []
        while (e := ws.receive_json())["type"] != "done":
            events.append(e)
    kinds = [e["type"] for e in events]
    assert kinds[0] == "state" and {"type": "heard", "text": "My elbow is stiff"} in events
    assert [e["text"] for e in events if e["type"] == "speak"] == ["I hear you."]
    assert events[-1] == {"type": "state", "state": "listening"}


def test_voice_input_on_a_call_says_it_is_not_connected_yet(client):
    import base64

    with client.websocket_connect("/ws/call") as ws:
        ws.send_json({"type": "audio", "mime": "audio/webm", "data": base64.b64encode(b"x").decode()})
        events = []
        while (e := ws.receive_json())["type"] != "done":
            events.append(e)
    assert any(e["type"] == "error" and "ElevenLabs" in e["text"] for e in events)


class FakeVoice:
    """Stands in for ElevenLabs: counts what would have left the Mac."""

    def __init__(self):
        self.sent = 0

    def transcribe(self, audio, mime):
        self.sent += 1
        return "My elbow is stiff"

    def synthesize(self, text):
        self.sent += 1
        return b"ID3-mp3"


@pytest.fixture
def voiced(repos, ctrl, worker):
    from fastapi.testclient import TestClient

    from virtual_surgeon.application.voice import GatedSpeechToText, GatedTextToSpeech, VoiceGate

    voice, gate = FakeVoice(), VoiceGate(available=True)
    chat = ChatService(repos.patients, repos.measurements, repos.chats, repos.observations, repos.records,
                       FakeModel(reply="I hear you."), medical_doc="# Part 2\nrules")
    app = create_app(ctrl, chat, worker, repos.patients, repos.measurements, repos.chats,
                     speech_to_text=GatedSpeechToText(voice, gate), text_to_speech=GatedTextToSpeech(voice, gate),
                     voice_gate=gate)
    with TestClient(app) as c:
        yield c, voice


def test_without_a_key_the_call_offers_no_outside_voice(client):
    assert client.get("/api/voice/status").json() == {"available": False, "consent": False, "service": None}
    assert client.post("/api/voice/consent", json={"on": True}).status_code == 400
    assert client.post("/api/voice/speak", json={"text": "Hello."}).status_code == 400


def test_elevenlabs_is_used_only_after_the_patient_says_yes(voiced):
    import base64

    c, voice = voiced
    assert c.get("/api/voice/status").json() == {"available": True, "consent": False, "service": "ElevenLabs"}
    assert c.post("/api/voice/speak", json={"text": "Hello."}).status_code == 403
    with c.websocket_connect("/ws/call") as ws:
        ws.send_json({"type": "audio", "mime": "audio/webm", "data": base64.b64encode(b"x").decode()})
        events = []
        while (e := ws.receive_json())["type"] != "done":
            events.append(e)
    assert any(e["type"] == "error" and "Turn on the ElevenLabs voice" in e["text"] for e in events)
    assert voice.sent == 0  # nothing left the Mac

    assert c.post("/api/voice/consent", json={"on": True}).json()["consent"] is True
    r = c.post("/api/voice/speak", json={"text": "Hello."})
    assert r.status_code == 200 and r.content == b"ID3-mp3" and r.headers["content-type"] == "audio/mpeg"
    with c.websocket_connect("/ws/call") as ws:
        ws.send_json({"type": "audio", "mime": "audio/webm", "data": base64.b64encode(b"x").decode()})
        events = []
        while (e := ws.receive_json())["type"] != "done":
            events.append(e)
    assert {"type": "heard", "text": "My elbow is stiff"} in events

    assert c.post("/api/voice/consent", json={"on": False}).json()["consent"] is False
    assert c.post("/api/voice/speak", json={"text": "Hello."}).status_code == 403


# --- the patient's own details and facts read from reports ---

def test_details_are_saved(client):
    body = {"full_name": "Alex", "date_of_birth": "2005-04-02", "country": "Portugal", "surgery_date": "2026-11-20",
            "activity": "judo, competitive"}
    saved = client.put("/api/profile/details", json=body).json()
    assert saved["details"]["full_name"] == "Alex" and saved["details"]["surgery_date"] == "2026-11-20"
    assert saved["details_given"] is True
    assert client.get("/api/profile").json()["details"]["activity"] == "judo, competitive"


def test_details_with_impossible_dates_are_refused(client):
    assert client.put("/api/profile/details", json={"surgery_date": "2999-01-01"}).status_code == 400
    assert client.put("/api/profile/details", json={"date_of_birth": "1850-01-01"}).status_code == 400


def test_facts_are_read_from_a_checked_report_and_decided(repos, ctrl, worker):
    with TestClient(make_app(repos, ctrl, worker, text=REPORT)) as client:
        _read_and_decide_facts(client)


def _read_and_decide_facts(client):
    rec = client.post("/api/images/upload", content=a_jpeg()).json()["record"]
    assert client.post(f"/api/records/{rec['id']}/facts").status_code == 400  # text not checked yet
    client.patch(f"/api/records/{rec['id']}", json={"text": REPORT, "text_checked": True})
    proposed = client.post(f"/api/records/{rec['id']}/facts").json()
    assert [(f["kind"], f["status"]) for f in proposed] == [("implant", "proposed"), ("follow_up", "proposed")]
    fixed = client.patch(f"/api/facts/{proposed[1]['id']}", json={"status": "confirmed", "text": "Control X-ray in 4 weeks"})
    assert fixed.json()["source"] == "patient_reported"
    client.patch(f"/api/facts/{proposed[0]['id']}", json={"status": "rejected"})
    assert [f["text"] for f in client.get("/api/facts").json()] == ["Control X-ray in 4 weeks"]
    assert client.patch(f"/api/facts/{proposed[0]['id']}", json={"status": "maybe"}).status_code == 400
    assert client.patch("/api/facts/999", json={"status": "confirmed"}).status_code == 404


def test_the_judge_waits_while_the_camera_is_in_use():
    from types import SimpleNamespace

    from virtual_surgeon.bootstrap import judge_waits_for

    gate, player = SimpleNamespace(busy_with=None), SimpleNamespace(active=False)
    camera = SimpleNamespace(camera_on=True, idle_seconds=lambda: 0.0)
    monitor = SimpleNamespace(idle_seconds=lambda: 600.0)  # no chat for 10 minutes
    busy, idle = judge_waits_for(gate, player, camera, monitor)
    assert busy() and idle() == 0.0
    camera.camera_on, camera.idle_seconds = False, lambda: 30.0  # closed half a minute ago
    assert not busy() and idle() == 30.0  # still below the judge's 2 minutes
    camera.idle_seconds = lambda: float("inf")
    assert idle() == 600.0


def test_the_app_has_a_rehabilitation_page(client):
    html = client.get("/app").text
    assert 'id="page-rehab"' in html and 'href="#/rehab"' in html and "/static/rehab.js" in html
    js = client.get("/static/rehab.js")
    assert js.status_code == 200 and "/api/rehab/session/start" in js.text


def _app_with_files(repos, ctrl, worker, pages, mime="application/pdf", text=""):
    from virtual_surgeon.application.observer import ObserverService as Observer

    pid = repos.patients.get_or_create().id
    chat = ChatService(repos.patients, repos.measurements, repos.chats, repos.observations, repos.records,
                       FakeModel(reply="I hear you."), medical_doc="# Part 2\nrules")
    observer = Observer(FakeVisionModel(SCAR_ANSWER), repos.photos, repos.observations, pid, medical_doc="# Part 2\nrules")

    class Converter:
        def convert(self, data, file_name):
            if data == b"junk":
                from virtual_surgeon.domain.uploads import UnsupportedFile

                raise UnsupportedFile("I can't read this kind of file.")
            return mime, pages

    records = RecordsService(repos.photos, FakeTextReader(text), observer, repos.records, pid,
                             converter=Converter(), uploads=repos.uploads)
    return create_app(ctrl, chat, worker, repos.patients, repos.measurements, repos.chats, records=records,
                      observations=repos.observations, profiles=repos.profiles, speech_to_text=NotConnectedSpeechToText())


def test_a_pdf_upload_lands_in_the_records_page_by_page_with_its_original(repos, ctrl, worker):
    from urllib.parse import quote

    from virtual_surgeon.domain.uploads import PageContent

    pages = [PageContent(a_jpeg(), REPORT), PageContent(None, REPORT + " Second page.")]
    with TestClient(_app_with_files(repos, ctrl, worker, pages)) as c:
        r = c.post("/api/records/upload", content=b"%PDF-1.4 original", headers={"X-File-Name": quote("выписка 1.pdf")})
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["file_name"] == "выписка 1.pdf" and body["pages"] == 2
        listed = c.get("/api/records").json()
        assert [(x["file_name"], x["page_no"], x["pages"]) for x in listed] == [("выписка 1.pdf", 1, 2), ("выписка 1.pdf", 2, 2)]
        original = c.get(listed[0]["file_url"])
        assert original.content == b"%PDF-1.4 original" and original.headers["content-type"] == "application/pdf"
        assert "filename*=UTF-8''" in original.headers["content-disposition"]
        assert c.get("/api/uploads/" + "0" * 32).status_code == 404


def test_an_unreadable_file_gets_a_plain_answer(repos, ctrl, worker):
    with TestClient(_app_with_files(repos, ctrl, worker, [])) as c:
        r = c.post("/api/records/upload", content=b"junk", headers={"X-File-Name": "x.bin"})
    assert r.status_code == 415 and "can't read" in r.json()["detail"]


def test_wound_photos_are_listed_for_the_records_page(repos, ctrl, worker):
    from virtual_surgeon.domain.uploads import PageContent

    with TestClient(_app_with_files(repos, ctrl, worker, [PageContent(a_jpeg(), None)], mime="image/heic")) as c:
        c.post("/api/records/upload", content=b"heic", headers={"X-File-Name": "IMG_1.HEIC"})
        photos = c.get("/api/observations").json()
    assert len(photos) == 1 and photos[0]["status"] == "described" and photos[0]["photo_url"]


def test_a_document_is_explained_on_the_records_page_without_the_chat(repos, ctrl, worker):
    with TestClient(make_app(repos, ctrl, worker, text=REPORT)) as c:
        rec = c.post("/api/images/upload", content=a_jpeg()).json()["record"]
        assert c.post(f"/api/records/{rec['id']}/explain").status_code == 503  # text not checked yet: says so
        c.patch(f"/api/records/{rec['id']}", json={"text": REPORT, "text_checked": True})
        r = c.post(f"/api/records/{rec['id']}/explain")
        assert r.status_code == 200 and r.json()["text"] == "I hear you."
        assert r.json()["record"]["explanation"] == "I hear you."
        assert c.post("/api/records/999/explain").status_code == 404


def _app_with_care(repos, ctrl, worker):
    from virtual_surgeon.application.care_record import CareRecord

    care = CareRecord(repos.patients, repos.measurements, repos.chats, repos.observations, repos.records, repos.events,
                      medical_doc="")
    chat = ChatService(repos.patients, repos.measurements, repos.chats, repos.observations, repos.records,
                       FakeModel(reply="I hear you."), medical_doc="# Part 2\nrules", care=care)
    return create_app(ctrl, chat, worker, repos.patients, repos.measurements, repos.chats, profiles=repos.profiles,
                      speech_to_text=NotConnectedSpeechToText(), care=care), care


def test_the_daily_pain_check_in_is_saved_for_the_agents(repos, ctrl, worker):
    from virtual_surgeon.domain.care import CareKind

    app, care = _app_with_care(repos, ctrl, worker)
    with TestClient(app) as c:
        assert c.get("/api/checkin").json() == {"today": None}
        saved = c.post("/api/checkin", json={"pain": 3}).json()
        assert saved["today"]["pain"] == 3 and saved["note"] is None
        assert c.get("/api/checkin").json()["today"]["pain"] == 3
        severe = c.post("/api/checkin", json={"pain": 9}).json()
        assert "contact your surgeon today" in severe["note"]
        assert c.post("/api/checkin", json={"pain": 11}).status_code == 422
    events = care.news_since(0, [CareKind.CHECK_IN])
    assert [e.data["pain"] for e in events] == [3, 9] and events[0].summary == "Daily check-in: pain 3/10."


def test_the_intro_is_served_and_only_its_sentences_are_spoken(repos, ctrl, worker):
    from fastapi.testclient import TestClient

    from virtual_surgeon.application.intro import intro_sentences
    from virtual_surgeon.application.voice import AppLineSpeech

    voice = FakeVoice()
    chat = ChatService(repos.patients, repos.measurements, repos.chats, repos.observations, repos.records,
                       FakeModel(reply="I hear you."), medical_doc="# Part 2\nrules")
    app = create_app(ctrl, chat, worker, repos.patients, repos.measurements, repos.chats,
                     app_speech=AppLineSpeech(voice, intro_sentences()))
    with TestClient(app) as c:
        body = c.get("/api/intro").json()
        assert body == {"sentences": intro_sentences(), "voice": "ElevenLabs"}
        r = c.post("/api/voice/app-line", json={"text": body["sentences"][0]})
        assert r.status_code == 200 and r.headers["content-type"] == "audio/mpeg"
        assert c.post("/api/voice/app-line", json={"text": "My elbow hurts."}).status_code == 403
    assert voice.sent == 1


def test_without_a_key_the_intro_uses_the_macs_voice(client):
    assert client.get("/api/intro").json()["voice"] is None
    assert client.post("/api/voice/app-line", json={"text": "Hello."}).status_code == 400
