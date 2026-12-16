import socket

import pytest

from tests.fakes import FakeModel, FakeVisionModel
from virtual_surgeon import bootstrap
from virtual_surgeon.infrastructure.llm.gate import ModelGate
from virtual_surgeon.interfaces.cli import main as cli


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_port_in_use_detects_a_listening_socket():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        s.listen()
        assert cli.port_in_use("127.0.0.1", s.getsockname()[1])


def test_free_port_is_not_in_use():
    assert not cli.port_in_use("127.0.0.1", free_port())


def test_second_launch_stops_before_loading_anything(monkeypatch, tmp_path, capsys):
    def must_not_load(*a, **k):
        raise AssertionError("MedGemma was loaded although the app is already running")

    monkeypatch.setattr("virtual_surgeon.bootstrap.build_models", must_not_load)
    with socket.socket() as busy:
        busy.bind(("127.0.0.1", 0))
        busy.listen()
        argv = ["--side", "right", "--db", str(tmp_path / "t.db"), "--port", str(busy.getsockname()[1]), "--no-browser"]
        with pytest.raises(SystemExit) as exit_info:
            cli.main(argv)
    assert exit_info.value.code == 1
    assert "already running" in capsys.readouterr().out


def test_app_launch_wires_everything_together(monkeypatch, tmp_path):
    """Regression: _serve still called CameraWorker.start() after the camera became on-demand."""
    port = free_port()
    monkeypatch.setattr(
        "virtual_surgeon.bootstrap.build_models",
        lambda settings: bootstrap.Models(FakeModel(), FakeVisionModel(), ModelGate(), lambda: None),
    )
    monkeypatch.setattr(
        "virtual_surgeon.infrastructure.camera.opencv_source.open_camera",
        lambda index: (_ for _ in ()).throw(AssertionError("camera opened at launch")),
    )
    started = {}
    monkeypatch.setattr("uvicorn.run", lambda app, host, port, log_level: started.update(app=app, host=host, port=port))

    cli.main(["--db", str(tmp_path / "t.db"), "--port", str(port), "--no-browser"])  # no --side: the page asks

    assert started["host"] == "127.0.0.1"
    assert started["port"] == port
    assert {r.path for r in started["app"].routes} >= {"/", "/video", "/api/state", "/ws/chat", "/api/rehab", "/ws/rehab"}


def test_logging_goes_to_a_private_file_and_the_terminal(tmp_path, capsys):
    import logging
    import stat

    log_file = tmp_path / "logs" / "app.log"
    cli.configure_logging(log_file)
    try:
        logging.getLogger("virtual_surgeon.test").warning("404 POST /api/somewhere")
        for h in logging.getLogger("virtual_surgeon").handlers:
            h.flush()
        assert "404 POST /api/somewhere" in log_file.read_text()
        assert stat.S_IMODE(log_file.stat().st_mode) == 0o600
        assert "404 POST /api/somewhere" in capsys.readouterr().err
        cli.configure_logging(log_file)  # a second call replaces the handlers
        assert len(logging.getLogger("virtual_surgeon").handlers) == 2
    finally:
        cli.remove_log_handlers()
