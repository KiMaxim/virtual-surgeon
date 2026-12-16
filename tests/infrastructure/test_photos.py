import stat

import cv2
import numpy as np
import pytest

from virtual_surgeon.domain.observation import Findings, ImageQuality, ImageType, ObservationStatus, WoundFindings


def jpeg(w=640, h=480) -> bytes:
    img = np.clip(120 + np.random.default_rng(0).integers(-40, 40, (h, w, 3)), 0, 255).astype(np.uint8)
    return cv2.imencode(".jpg", img)[1].tobytes()


@pytest.fixture
def pid(repos):
    return repos.patients.get_or_create().id


def test_photo_is_saved_owner_only_and_loads_back(repos, pid, tmp_path):
    photo = repos.photos.save(pid, jpeg(), "camera")
    files = list((tmp_path / "photos").rglob("*.jpg"))
    assert len(files) == 1 and files[0].stem == photo.id
    assert stat.S_IMODE(files[0].stat().st_mode) == 0o600
    assert repos.photos.load(photo.id).startswith(b"\xff\xd8")


def test_png_and_webp_are_stored_as_jpeg(repos, pid):
    img = np.zeros((50, 80, 3), dtype=np.uint8)
    for ext in (".png", ".webp"):
        photo = repos.photos.save(pid, cv2.imencode(ext, img)[1].tobytes(), "upload")
        assert repos.photos.load(photo.id).startswith(b"\xff\xd8")


def test_huge_photos_are_shrunk(repos, pid):
    photo = repos.photos.save(pid, jpeg(4000, 3000), "upload")
    img = cv2.imdecode(np.frombuffer(repos.photos.load(photo.id), np.uint8), cv2.IMREAD_COLOR)
    assert max(img.shape[:2]) == 2048


def test_not_an_image_is_rejected_and_nothing_is_written(repos, pid, tmp_path):
    with pytest.raises(ValueError):
        repos.photos.save(pid, b"%PDF-1.4 not an image", "upload")
    assert not list((tmp_path / "photos").rglob("*.jpg"))


def test_deleting_a_photo_removes_the_file(repos, pid, tmp_path):
    photo = repos.photos.save(pid, jpeg(), "camera")
    repos.photos.delete(photo.id)
    assert not list((tmp_path / "photos").rglob("*.jpg"))
    with pytest.raises(LookupError):
        repos.photos.load(photo.id)


def test_observation_round_trip_and_forgetting_the_photo(repos, pid):
    photo = repos.photos.save(pid, jpeg(), "camera")
    findings = Findings(
        image_type=ImageType.SKIN_PHOTO,
        body_area="forearm_or_wrist",
        quality=ImageQuality(usable=True),
        wound=WoundFindings(visible=True, redness="beyond_edges"),
    )
    obs = repos.observations.add(pid, photo.id, ObservationStatus.DESCRIBED, findings, "Photo of the forearm.", ["redness spreading beyond the wound edges"])
    assert repos.observations.get(obs.id) == obs
    assert repos.observations.recent(pid) == [obs]

    repos.observations.forget_photo(photo.id)
    repos.photos.delete(photo.id)
    kept = repos.observations.get(obs.id)
    assert kept is not None and kept.photo_id is None and kept.findings == findings


def test_chat_message_can_point_at_an_observation(repos, pid):
    obs = repos.observations.add(pid, None, ObservationStatus.FAILED, None, "I couldn't analyse this photo.", [])
    chat = repos.chats.start(pid)
    repos.chats.add_message(chat.id, "observation", obs.summary, observation_id=obs.id)
    assert repos.chats.messages(chat.id)[0].observation_id == obs.id
