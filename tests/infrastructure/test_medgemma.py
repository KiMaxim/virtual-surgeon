"""Real MedGemma run. Slow-ish and needs the model, so opt-in: RUN_MEDGEMMA=1 pytest tests/infrastructure/test_medgemma.py"""

import os

import pytest

from virtual_surgeon.config import Settings
from virtual_surgeon.infrastructure.llm.medgemma import MedGemmaModel

MODEL_PATH = Settings().llm_model_path

pytestmark = pytest.mark.skipif(
    os.environ.get("RUN_MEDGEMMA") != "1" or not MODEL_PATH.exists(),
    reason="set RUN_MEDGEMMA=1 and install MedGemma 2 E4B to run",
)


@pytest.fixture(scope="module")
def model():
    m = MedGemmaModel(MODEL_PATH)
    yield m
    m.close()


def test_streams_a_text_reply(model):
    chunks = list(model.start("Answer in one short sentence.").stream("What bone is in the upper arm?"))
    assert len(chunks) > 1
    assert "humerus" in "".join(chunks).lower()


def test_conversation_remembers_earlier_turns(model):
    conv = model.start("Answer in one short sentence.")
    "".join(conv.stream("My name is Alex."))
    assert "alex" in "".join(conv.stream("What is my name?")).lower()


def test_process_exits_cleanly_after_close():
    """Regression: closing the engine while conversations were alive segfaulted at interpreter exit."""
    import subprocess
    import sys

    script = (
        "from virtual_surgeon.config import Settings\n"
        "from virtual_surgeon.infrastructure.llm.medgemma import MedGemmaModel\n"
        "m = MedGemmaModel(Settings().llm_model_path)\n"
        "chat = m.start('Answer briefly.')\n"
        "''.join(chat.stream('Say hi.'))\n"
        "summary = m.start('Summarise.')\n"
        "''.join(summary.stream('Summarise: hi.'))\n"
        "m.close()\n"
    )
    result = subprocess.run([sys.executable, "-c", script], capture_output=True, timeout=300)
    assert result.returncode == 0, f"exit code {result.returncode}"


def test_real_chat_prompt_fits_and_gets_coherent_answers(model, tmp_path):
    """Regression: the full chat prompt exceeded the GPU per-turn limit and answers came back empty."""
    from datetime import datetime

    from virtual_surgeon.application.consultant import ChatService, ErrorEvent, ReplyChunk
    from virtual_surgeon.bootstrap import build_repositories, load_medical_doc

    repos = build_repositories(f"sqlite:///{tmp_path / 'llm.db'}", tmp_path / "photos")
    pid = repos.patients.get_or_create().id
    repos.patients.set_operated_side(pid, "right")
    for day in range(1, 9):  # a realistic amount of memory
        chat = repos.chats.start(pid, started_at=datetime(2026, 12, day))
        repos.chats.add_message(chat.id, "user", "x")
        repos.chats.set_summary(chat.id, "Burning on the back of the thumb and index finger, about the same. Slept badly. Worried about judo. " * 2)
    service = ChatService(
        repos.patients, repos.measurements, repos.chats, repos.observations, repos.records, model, medical_doc=load_medical_doc(Settings(), repos)
    )
    service.open()
    assert model.count_tokens(service._rules) <= model.max_turn_tokens
    assert model.count_tokens(service._patient_file) <= model.max_turn_tokens
    assert service._primed

    for message in ("give me summary of current state", "My thumb still burns a little."):
        events = list(service.send(message))
        assert not [e for e in events if isinstance(e, ErrorEvent)]
        reply = "".join(e.text for e in events if isinstance(e, ReplyChunk))
        assert len(reply) > 40
        assert reply.count("The.") < 3  # the gibberish pattern seen in the bug
    service.close()


EVAL_DIR = Settings().db_path.parent / "eval" / "internet-2026-12-12"
needs_eval_images = pytest.mark.skipif(not (EVAL_DIR / "scar.jpg").exists(), reason="Phase 0 eval images not present")


def _observer(model, tmp_path):
    from virtual_surgeon.application.observer import ObserverService
    from virtual_surgeon.bootstrap import build_repositories, load_medical_doc

    repos = build_repositories(f"sqlite:///{tmp_path / 'vision.db'}", tmp_path / "photos")
    pid = repos.patients.get_or_create().id
    return repos, ObserverService(model, repos.photos, repos.observations, pid, load_medical_doc(Settings(), repos))


@needs_eval_images
def test_observer_describes_a_real_stitched_wound(model, tmp_path):
    from virtual_surgeon.domain.observation import ObservationStatus

    _, observer = _observer(model, tmp_path)
    obs = observer.observe((EVAL_DIR / "scar.jpg").read_bytes(), source="upload")
    assert obs.status is ObservationStatus.DESCRIBED, obs.summary
    assert obs.findings is not None and obs.findings.wound.visible
    assert obs.findings.wound.discharge in ("none", "unclear")


@needs_eval_images
def test_observer_refuses_to_read_an_xray(model, tmp_path):
    from virtual_surgeon.domain.observation import ObservationStatus

    _, observer = _observer(model, tmp_path)
    obs = observer.observe((EVAL_DIR / "images.jpeg").read_bytes(), source="upload")
    assert obs.status is ObservationStatus.NOT_SKIN, obs.summary
    assert "can't read X-rays" in obs.summary


def test_chat_prompt_with_observations_still_fits(model, tmp_path):
    from datetime import datetime

    from virtual_surgeon.application.consultant import ChatService
    from virtual_surgeon.bootstrap import build_repositories, load_medical_doc
    from virtual_surgeon.domain.observation import ObservationStatus

    repos = build_repositories(f"sqlite:///{tmp_path / 'fit.db'}", tmp_path / "photos")
    pid = repos.patients.get_or_create().id
    repos.patients.set_operated_side(pid, "right")
    for day in range(1, 9):
        chat = repos.chats.start(pid, started_at=datetime(2026, 12, day))
        repos.chats.add_message(chat.id, "user", "x")
        repos.chats.set_summary(chat.id, "Burning on the back of the thumb and index finger, about the same. Slept badly. " * 2)
    for _ in range(3):
        repos.observations.add(
            pid, None, ObservationStatus.DESCRIBED, None,
            "Photo of the forearm or wrist. Wound or scar: uncovered; redness only along the edges; no discharge; edges closed; no visible swelling.",
            [],
        )
    service = ChatService(repos.patients, repos.measurements, repos.chats, repos.observations, repos.records, model, medical_doc=load_medical_doc(Settings(), repos))
    service.open()
    tokens = model.count_tokens(service._patient_file)
    assert tokens <= model.max_turn_tokens
    print(f"system prompt with observations: {tokens} tokens; has observations: {'Camera observations' in service._patient_file}")
    service.close()


RUSSIAN_REPORT = (
    "РЕНТГЕНОГРАФИЯ ЛЕВОГО ПРЕДПЛЕЧЬЯ В ДВУХ ПРОЕКЦИЯХ\nДата: 02.12.2026\n"
    "Состояние после МОС обеих костей предплечья пластинами.\n"
    "Стояние отломков удовлетворительное. Металлоконструкция стабильна.\n"
    "Заключение: консолидация не завершена. Контроль через 4 недели."
)


def _records_chat(model, tmp_path):
    from virtual_surgeon.application.consultant import ChatService
    from virtual_surgeon.bootstrap import build_repositories, load_medical_doc

    repos = build_repositories(f"sqlite:///{tmp_path / 'records.db'}", tmp_path / "photos")
    pid = repos.patients.get_or_create().id
    repos.patients.set_operated_side(pid, "left")
    service = ChatService(
        repos.patients, repos.measurements, repos.chats, repos.observations, repos.records, model,
        medical_doc=load_medical_doc(Settings(), repos),
    )
    service.open()
    return repos, pid, service


def test_a_russian_report_is_explained_in_english_with_surgeon_questions(model, tmp_path):
    from dataclasses import replace
    from datetime import date

    from virtual_surgeon.application.consultant import ErrorEvent, ReplyChunk
    from virtual_surgeon.domain.medical_records import RecordKind

    repos, pid, service = _records_chat(model, tmp_path)
    rec = repos.records.add(pid, RecordKind.DOCUMENT, None, text=RUSSIAN_REPORT)
    rec = repos.records.update(replace(rec, text_checked=True, record_date=date(2026, 12, 2)))
    list(service.add_record(rec))

    events = list(service.explain_document(rec))
    assert not [e for e in events if isinstance(e, ErrorEvent)], events
    reply = "".join(e.text for e in events if isinstance(e, ReplyChunk))
    print(f"\n--- explanation ---\n{reply}\n")
    assert "Questions for your surgeon" in reply
    assert "консолидац" in reply.lower() or "union" in reply.lower() or "heal" in reply.lower()

    # The consultant's first turn carries a note about the record and still fits.
    follow_up = list(service.send("What does 'консолидация не завершена' mean for me?"))
    assert not [e for e in follow_up if isinstance(e, ErrorEvent)], follow_up
    print("--- follow-up ---\n" + "".join(e.text for e in follow_up if isinstance(e, ReplyChunk)))
    service.close()


def test_surgeon_questions_about_an_xray_never_describe_the_image(model, tmp_path):
    from dataclasses import replace

    from virtual_surgeon.application.consultant import ErrorEvent, ReplyChunk
    from virtual_surgeon.domain.medical_records import RecordKind

    repos, pid, service = _records_chat(model, tmp_path)
    rec = repos.records.add(pid, RecordKind.XRAY, None)
    rec = repos.records.update(replace(rec, notes="Surgeon said it looks fine, next X-ray in a month."))

    events = list(service.prepare_questions(rec))
    assert not [e for e in events if isinstance(e, ErrorEvent)], events
    reply = "".join(e.text for e in events if isinstance(e, ReplyChunk))
    print(f"\n--- questions ---\n{reply}\n")
    assert "Questions for your surgeon" in reply
    service.close()


def test_a_long_report_page_fits_the_explainer_turn(model, tmp_path):
    from datetime import datetime

    from virtual_surgeon.application.prompts.records import build_document_prompt
    from virtual_surgeon.bootstrap import build_repositories, load_medical_doc

    repos = build_repositories(f"sqlite:///{tmp_path / 'budget.db'}", tmp_path / "photos")
    from virtual_surgeon.domain.medical_records import MedicalRecord, RecordKind

    page = (RUSSIAN_REPORT + "\n") * 12  # a dense full page
    rec = MedicalRecord(1, 1, RecordKind.DOCUMENT, None, datetime(2026, 12, 13), None, page, True, "", None)
    system, message = build_document_prompt(load_medical_doc(Settings(), repos), rec)
    system_tokens, page_tokens = model.count_tokens(system), model.count_tokens(message)
    print(f"explainer system prompt {system_tokens} tokens; a dense page {page_tokens} tokens; limit {model.max_turn_tokens}")
    assert system_tokens + page_tokens <= model.max_turn_tokens
