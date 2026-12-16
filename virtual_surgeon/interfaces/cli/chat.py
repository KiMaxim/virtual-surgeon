"""Terminal chat with MedGemma. Type /quit (or Ctrl-D) to end and save a summary to your log."""

from __future__ import annotations

import sys
import textwrap

from virtual_surgeon import bootstrap
from virtual_surgeon.application.consultant import ChatService, ErrorEvent, NoteEvent, ReplyChunk, SafetyEvent
from virtual_surgeon.config import Settings

_RED, _DIM, _BOLD, _RESET = "\033[31m", "\033[2m", "\033[1m", "\033[0m"

INTRO = (
    "I'm here to listen to how your arm and you are doing. I don't replace your surgeon, and I can't "
    "check bone healing, the plate, or your nerves through a chat, but I can help you make sense of "
    "symptoms, notice changes over time, and flag when to contact your doctor. "
    "Type /quit when you're done; I'll save a short summary so I remember next time."
)


def run_chat(settings: Settings, repos: bootstrap.Repositories) -> None:
    print(f"{_DIM}Loading MedGemma (runs locally on your Mac)...{_RESET}", flush=True)
    models = bootstrap.build_models(settings)
    model = models.text
    medical_doc = bootstrap.load_medical_doc(settings, repos)
    service = ChatService(
        repos.patients, repos.measurements, repos.chats, repos.observations, repos.records, model, medical_doc=medical_doc,
        care=bootstrap.build_care_record(repos, medical_doc),
    )
    try:
        service.open()
        print("\n" + textwrap.fill(INTRO, 90) + "\n")
        while True:
            try:
                text = input(f"{_BOLD}You:{_RESET} ").strip()
            except (EOFError, KeyboardInterrupt):
                print()
                break
            if not text:
                continue
            if text.lower() in ("/quit", "/exit", "quit", "exit"):
                break
            _print_turn(service, text)
    finally:
        print(f"{_DIM}Saving a summary of this chat...{_RESET}", flush=True)
        summary = service.close()
        if summary:
            print(f"{_DIM}Saved to your log:\n{summary}{_RESET}")
        models.close()


def _print_turn(service: ChatService, text: str) -> None:
    started = False
    sys.stdout.write(f"{_DIM}(thinking...){_RESET}")
    sys.stdout.flush()
    try:
        for event in service.send(text):
            if isinstance(event, SafetyEvent):
                print(f"\n{_RED}{_BOLD}{textwrap.fill(event.text, 90)}{_RESET}\n")
            elif isinstance(event, ReplyChunk):
                if not started:
                    sys.stdout.write(f"\r\033[K{_BOLD}Assistant:{_RESET} ")
                    started = True
                sys.stdout.write(event.text)
                sys.stdout.flush()
            elif isinstance(event, NoteEvent):
                print(f"\n{_DIM}{event.text}{_RESET}")
            elif isinstance(event, ErrorEvent):
                print(f"\n{_RED}{event.text}{_RESET}")
    except KeyboardInterrupt:
        print(f"\n{_DIM}(stopped){_RESET}")
    print("\n")
