"""python -m virtual_surgeon [--side left|right]   camera + chat in one browser window (default; the page also lets you choose the operated arm)
python -m virtual_surgeon measure                  camera only, desktop window
python -m virtual_surgeon chat                     chat only, in the terminal
python -m virtual_surgeon history                  progress report
python -m virtual_surgeon monitor [--days N]       the observer's report on the agents (developers only)
"""

from __future__ import annotations

import argparse
import logging
import logging.handlers
import os
import socket
from pathlib import Path

# Quiet the native INFO/WARNING logs from MediaPipe and LiteRT in the terminal.
os.environ.setdefault("GLOG_minloglevel", "2")
os.environ.setdefault("TF_CPP_MIN_LOG_LEVEL", "2")

from virtual_surgeon import bootstrap
from virtual_surgeon.config import Settings
from virtual_surgeon.interfaces.cli.history import format_history

LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"


def configure_logging(log_path: Path) -> None:
    """What the app does and what breaks: to the terminal and to a private, size-capped file.

    Only the app's own loggers ("virtual_surgeon.*"); messages hold paths, ids, counts and errors,
    never the patient's words or document text.
    """
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_path.touch(mode=0o600, exist_ok=True)
    log_path.chmod(0o600)
    file_handler = logging.handlers.RotatingFileHandler(log_path, maxBytes=1_000_000, backupCount=3, encoding="utf-8")
    terminal = logging.StreamHandler()
    logger = logging.getLogger("virtual_surgeon")
    logger.setLevel(logging.INFO)
    remove_log_handlers()  # calling this twice must not log every line twice
    for handler in (file_handler, terminal):
        handler.setFormatter(logging.Formatter(LOG_FORMAT, datefmt="%H:%M:%S"))
        handler.set_name(_HANDLER_NAME)
        logger.addHandler(handler)


_HANDLER_NAME = "virtual_surgeon"


def remove_log_handlers() -> None:
    logger = logging.getLogger("virtual_surgeon")
    for handler in [h for h in logger.handlers if h.get_name() == _HANDLER_NAME]:
        logger.removeHandler(handler)
        handler.close()


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="virtual_surgeon", description="Forearm recovery: elbow tracking and chat")
    parser.add_argument("command", nargs="?", choices=["app", "measure", "history", "chat", "monitor"], default="app")
    parser.add_argument("--side", choices=["left", "right"], help="operated arm (saved after first use)")
    parser.add_argument("--camera", type=int, help="camera index (default 0)")
    parser.add_argument("--db", type=Path, help="database file")
    parser.add_argument("--port", type=int, help="web app port (default 8765)")
    parser.add_argument("--no-browser", action="store_true", help="don't open the browser automatically")
    parser.add_argument("--days", type=int, default=7, help="monitor: how many days back (default 7)")
    args = parser.parse_args(argv)

    settings = Settings().with_overrides(db_path=args.db, camera_index=args.camera, port=args.port)
    settings.db_path.parent.mkdir(parents=True, exist_ok=True)
    configure_logging(settings.log_path)
    repos = bootstrap.build_repositories(settings.db_url, settings.photo_dir)
    patient = repos.patients.get_or_create()
    if args.side:
        repos.patients.set_operated_side(patient.id, args.side)

    if args.command == "history":
        print(format_history(repos.measurements.history(patient.id, "operated")))
        return

    if args.command == "monitor":
        from datetime import datetime, timedelta

        from virtual_surgeon.infrastructure.monitoring.store import SqlMonitorStore
        from virtual_surgeon.interfaces.cli.monitor import format_report

        store = SqlMonitorStore(repos.db, settings.log_path.parent / "agents.jsonl")
        print(format_report(store.report(since=datetime.now() - timedelta(days=args.days))))
        return

    if args.command == "chat":
        from virtual_surgeon.interfaces.cli.chat import run_chat

        run_chat(settings, repos)
        return

    if args.command == "measure":
        if repos.patients.get_or_create().operated_side is None:
            parser.error("first run: tell me which arm was operated, e.g. --side right")
        from virtual_surgeon.interfaces.cli.desktop import run  # imports OpenCV/MediaPipe only when measuring

        run(settings, repos)
        return

    _serve(settings, repos, open_browser=not args.no_browser)


def port_in_use(host: str, port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex((host, port)) == 0


def _serve(settings: Settings, repos: bootstrap.Repositories, open_browser: bool) -> None:
    url = f"http://{settings.host}:{settings.port}"
    if port_in_use(settings.host, settings.port):
        # Check before loading MedGemma, so a second launch fails fast and clearly.
        print(f"The app is already running at {url}. Open that page, or quit the other copy first (Ctrl-C in its terminal).")
        raise SystemExit(1)

    import threading
    import webbrowser

    import uvicorn

    print("Loading MedGemma (runs locally on your Mac)...", flush=True)
    models = bootstrap.build_models(settings)
    app, worker = bootstrap.build_web_app(settings, repos, models, bootstrap.load_medical_doc(settings, repos))

    print(f"Open {url}  (Ctrl-C here to quit; the chat summary is saved on exit)", flush=True)
    print(f"Problems are logged here and in {settings.log_path}", flush=True)
    if open_browser:
        threading.Timer(1.5, webbrowser.open, args=(url,)).start()
    try:
        uvicorn.run(app, host=settings.host, port=settings.port, log_level="warning")
    finally:
        worker.stop()
        models.close()
