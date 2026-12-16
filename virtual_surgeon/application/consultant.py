"""The consultant: chat flow safety net -> model -> persist, with per-chat summaries as long-term memory."""

from __future__ import annotations

import logging
from collections.abc import Callable, Generator, Iterator, Sequence
from dataclasses import dataclass, replace
from datetime import date

from virtual_surgeon.application.care_record import CareRecord, MemoryCareEvents
from virtual_surgeon.application.monitoring import Monitor, NullMonitor
from virtual_surgeon.application.ports import (
    ChatRepository,
    Conversation,
    MeasurementRepository,
    MedicalRecordRepository,
    ObservationRepository,
    PatientRepository,
    TextModel,
)
from virtual_surgeon.application.prompts.consultant import (
    PRIME_OPEN,
    SAFETY_NOTE_PREFIX,
    build_chat_rules,
    observation_note,
)
from virtual_surgeon.application.prompts.context import VIEW_KINDS, news_note
from virtual_surgeon.application.prompts.records import build_document_prompt, build_questions_prompt, record_note
from virtual_surgeon.application.prompts.summary import SUMMARY_SYSTEM, build_summary_prompt
from virtual_surgeon.domain.care import Agent, CareKind
from virtual_surgeon.domain.facts import Source
from virtual_surgeon.domain.medical_records import MedicalRecord, RecordKind, chat_summary
from virtual_surgeon.domain.observation import Observation, ObservationStatus
from virtual_surgeon.domain.quality.checks import Facts
from virtual_surgeon.domain.records import ChatMessage
from virtual_surgeon.domain.safety.text_rules import SafetyFlag, check_message
from virtual_surgeon.domain.safety.visual_rules import VisualSafetyResult

log = logging.getLogger(__name__)

# Start a fresh model conversation (carrying a summary) before the total context gets close to full.
CONTEXT_FILL_LIMIT = 0.85


@dataclass(frozen=True)
class SafetyEvent:
    text: str


@dataclass(frozen=True)
class ReplyChunk:
    text: str


@dataclass(frozen=True)
class ErrorEvent:
    text: str


@dataclass(frozen=True)
class NoteEvent:
    """Something the app did that the patient should know about (not a model reply)."""

    text: str


ChatEvent = SafetyEvent | ReplyChunk | ErrorEvent | NoteEvent

ROLLED_OVER_NOTE = "This chat got long, so I summarised the start of it to keep going. Nothing you wrote is lost."
DOCUMENT_TOO_LONG = (
    "This document is too long for the model to read in one go. "
    "Photograph one page at a time, or delete the parts that don't matter from the text."
)
DOCUMENT_NOT_CHECKED = "Please check the text against the paper first, then ask me to explain it."
ROLLED_OVER_WITHOUT_SUMMARY_NOTE = (
    "This chat got long, so I started fresh with the model. Your messages are saved, "
    "but it may not remember the start of this chat."
)


class ChatService:
    def __init__(
        self,
        patients: PatientRepository,
        measurements: MeasurementRepository,
        chats: ChatRepository,
        observations: ObservationRepository,
        records: MedicalRecordRepository,
        model: TextModel,
        medical_doc: str,
        today: Callable[[], date] = date.today,
        care: CareRecord | None = None,
        monitor: Monitor | None = None,
    ) -> None:
        """`care` is the shared record the other agents read and write; without one, the consultant keeps a
        private journal in memory (terminal chat, older callers)."""
        self._patients = patients
        self._chats = chats
        self._records = records
        self._model = model
        self._doc = medical_doc
        self._care = care or CareRecord(
            patients, measurements, chats, observations, records, MemoryCareEvents(), medical_doc, today=today
        )
        self._monitor = monitor or NullMonitor()  # the observer: measures and checks every turn, developers only
        self._patient = patients.get_or_create()
        self._seen_event = 0  # the newest shared-record entry the model conversation already knows
        self._conversation: Conversation | None = None
        # The context goes in two turns (prompts/consultant.py): the rules, then the patient's file.
        self._rules = ""
        self._patient_file = ""
        self._primed = False  # the current conversation has read both
        self._context_tokens = 0  # tokens the current model conversation already holds
        self._earlier_in_chat: str | None = None
        self._new_records: dict[int, MedicalRecord] = {}  # added since the consultant's last reply
        self.chat_id: int | None = None

    def open(self) -> None:
        for old in self._chats.unsummarized(self._patient.id):
            self._summarise(old.id)

        self._earlier_in_chat = None
        self._prepare_context()
        self._start_conversation()
        self.chat_id = self._chats.start(self._patient.id).id

    def _prepare_context(self) -> None:
        self._rules = build_chat_rules(self._doc)
        tokens = self._model.count_tokens(self._rules) + self._model.count_tokens(PRIME_OPEN)
        if tokens > self._model.max_turn_tokens:
            raise ValueError(
                f"The chat rules are too long for one model turn ({tokens} tokens, limit {self._model.max_turn_tokens}). "
                "Shorten the medical knowledge the chat reads (prompts.consultant._CHAT_EXCLUDED_HEADINGS)."
            )
        self._patient_file = self._fitting_patient_file()

    def _fitting_patient_file(self) -> str:
        """The consultant's view of the shared record, newest data kept first (see CareRecord.context_for)."""
        self._seen_event = self._care.latest_event_id()
        return self._care.context_for(
            "consultant", self._model.count_tokens, self._model.max_turn_tokens, self._earlier_in_chat
        )

    def _start_conversation(self) -> None:
        """A fresh model conversation that has read the rules and the patient's file.

        If the model fails while reading them, the app keeps running: the next message tries again.
        """
        self._close_conversation()
        self._conversation = self._model.start(self._rules)
        self._context_tokens = self._model.count_tokens(self._rules)
        self._primed = False
        try:
            with self._monitor.turn("consultant_prime"):
                self._prime()
            self._primed = True
        except Exception:  # native model code; never let it stop the app from starting
            log.warning("priming the chat model failed; the next message tries again", exc_info=True)

    def _prime(self) -> None:
        """Turn 1 opens on the rules, turn 2 hands over the patient's file; each must come back non-empty."""
        assert self._conversation is not None
        for message in (PRIME_OPEN, self._patient_file):
            reply = "".join(self._conversation.stream(message))
            if not reply.strip():
                raise RuntimeError("the model returned an empty answer")
            self._context_tokens += self._model.count_tokens(message) + self._model.count_tokens(reply)

    def send(self, text: str, live_context: str | None = None) -> Iterator[ChatEvent]:
        """`live_context` (e.g. the unsaved camera reading) is shown to the model only, never stored."""
        if self._conversation is None or self.chat_id is None:
            raise RuntimeError("call open() first")

        safety = check_message(text)
        flags = sorted(f.value for f in safety.flags)
        self._chats.add_message(self.chat_id, "user", text, safety_flags=flags)

        notes = []
        safety_text = safety.response()
        if safety_text is not None:
            self._chats.add_message(self.chat_id, "safety", safety_text, safety_flags=flags)
            self._record_warning(flags, safety.matched, Source.PATIENT_REPORTED, "chat")
            yield SafetyEvent(safety_text)
            notes.append(f"{SAFETY_NOTE_PREFIX} {', '.join(flags)}]")
        if live_context:
            notes.append(f"[{live_context}]")
        news = self._care.news_since(self._seen_event, VIEW_KINDS["consultant"], exclude_agent=Agent.CONSULTANT)
        if news:
            notes.append(news_note(news))
            self._seen_event = max(e.id or 0 for e in news)
        with self._monitor.turn(
            "consultant", ("chat_sessions", self.chat_id), message=text,
            grounding="\n".join([self._patient_file, *notes]),
            facts=Facts(operated_side=self._care.patient.operated_side, warning_shown=safety_text is not None),
        ):
            yield from self._ask_model("\n".join([*notes, text]))

    def discuss_observation(self, observation: Observation) -> Iterator[ChatEvent]:
        """Put a camera observation into the chat; the model explains it only when there are findings."""
        if self._conversation is None or self.chat_id is None:
            raise RuntimeError("call open() first")
        self._chats.add_message(self.chat_id, "observation", observation.summary, observation_id=observation.id)
        if observation.status is not ObservationStatus.DESCRIBED:
            return  # X-ray, unusable or failed: the fixed summary is the whole answer

        notes = []
        safety_text = VisualSafetyResult(
            flags={SafetyFlag.ARM_URGENT} if observation.safety_matched else set(),
            matched=list(observation.safety_matched),
        ).response()
        if safety_text is not None:
            flags = [SafetyFlag.ARM_URGENT.value]
            self._chats.add_message(self.chat_id, "safety", safety_text, safety_flags=flags)
            self._record_warning(flags, list(observation.safety_matched), Source.CV_OBSERVED, "photo")
            yield SafetyEvent(safety_text)
            notes.append(f"{SAFETY_NOTE_PREFIX} {', '.join(flags)}]")
        notes.append(observation_note(observation))
        with self._monitor.turn(
            "consultant", ("chat_sessions", self.chat_id), grounding="\n".join([self._patient_file, *notes]),
            facts=Facts(operated_side=self._care.patient.operated_side, warning_shown=safety_text is not None),
        ):
            yield from self._ask_model("\n".join(notes))

    def add_record(self, record: MedicalRecord) -> Iterator[ChatEvent]:
        """Put an X-ray or document into the chat. The consultant hears about it with its next turn."""
        self._require_open()
        assert self.chat_id is not None
        self._chats.add_message(self.chat_id, "record", chat_summary(record), record_id=record.id)
        self._new_records[record.id] = record
        yield from ()

    def explain_document(self, record: MedicalRecord) -> Iterator[ChatEvent]:
        """Plain-language explanation of a document's checked text, in its own short conversation."""
        self._require_open()
        if record.kind is not RecordKind.DOCUMENT or not record.text_checked:
            yield ErrorEvent(DOCUMENT_NOT_CHECKED)
            return
        explanation = yield from self._side_turn(*build_document_prompt(self._doc, record), role="document_explainer")
        if explanation is not None:
            self._new_records[record.id] = self._records.update(replace(record, explanation=explanation))

    def prepare_questions(self, record: MedicalRecord) -> Iterator[ChatEvent]:
        """Questions for the surgeon about a record; the X-ray image itself is never shown to a model."""
        self._require_open()
        system, message = (
            build_questions_prompt(self._doc, record)
            if record.kind is RecordKind.XRAY
            else build_document_prompt(self._doc, record)
        )
        role = "xray_questions" if record.kind is RecordKind.XRAY else "document_explainer"
        if (yield from self._side_turn(system, message, role=role)) is not None:
            self._new_records[record.id] = record

    def _side_turn(self, system_prompt: str, message: str, role: str) -> Generator[ChatEvent, None, str | None]:
        """One reply from a fresh, closed-after-use conversation; shown and stored as an assistant message."""
        assert self.chat_id is not None
        with self._monitor.turn(role, ("chat_sessions", self.chat_id), grounding=f"{system_prompt}\n{message}",
                                facts=Facts(operated_side=self._care.patient.operated_side)):
            return (yield from self._side_reply(system_prompt, message))

    def _side_reply(self, system_prompt: str, message: str) -> Generator[ChatEvent, None, str | None]:
        assert self.chat_id is not None
        tokens = self._model.count_tokens(system_prompt) + self._model.count_tokens(message)
        if tokens > self._model.max_turn_tokens:
            log.warning("side turn too long: %d tokens, limit %d", tokens, self._model.max_turn_tokens)
            yield ErrorEvent(DOCUMENT_TOO_LONG)
            return None
        conversation = self._model.start(system_prompt)
        reply: list[str] = []
        try:
            for chunk in conversation.stream(message):
                reply.append(chunk)
                yield ReplyChunk(chunk)
        except Exception as exc:  # native model code; the record itself is already saved
            log.exception("model failed during a side turn (document explanation or surgeon questions)")
            yield ErrorEvent(f"The model failed to answer ({exc}). Please try again.")
            return None
        finally:
            conversation.close()
            if reply:
                self._chats.add_message(self.chat_id, "assistant", "".join(reply))
        answer = "".join(reply)
        if not answer.strip():
            log.warning("model returned an empty side-turn reply (%d tokens in)", tokens)
            yield ErrorEvent("The model returned an empty answer. Please try again.")
            return None
        return answer

    def _require_open(self) -> None:
        if self._conversation is None or self.chat_id is None:
            raise RuntimeError("call open() first")

    def _with_record_notes(self, to_model: str, incoming: int, limit: int) -> tuple[str, int]:
        """Tell the consultant about new records: with their text if it fits this turn, else briefly."""
        if not self._new_records:
            return to_model, incoming
        for with_text in (True, False):
            notes = "\n".join(record_note(r, with_text) for r in self._new_records.values())
            extra = self._model.count_tokens(notes)
            if incoming + extra <= limit:
                return f"{notes}\n{to_model}", incoming + extra
        return to_model, incoming  # no room; the next conversation's instructions list the records

    def _ask_model(self, to_model: str) -> Iterator[ChatEvent]:
        """One model turn: context guard, per-turn limit, streaming, persistence, failure recovery."""
        assert self.chat_id is not None
        if not self._primed:
            self._start_conversation()
            if not self._primed:
                yield ErrorEvent("The model couldn't start this conversation. Your message was saved; please send it again.")
                return
        incoming = self._model.count_tokens(to_model)

        if self._would_overflow(incoming):
            yield NoteEvent(ROLLED_OVER_NOTE if self._roll_over() else ROLLED_OVER_WITHOUT_SUMMARY_NOTE)

        limit = self._model.max_turn_tokens  # the rules and the file were separate turns
        if incoming > limit:
            log.warning("chat turn too long: %d tokens, limit %d", incoming, limit)
            yield ErrorEvent(
                "That message is too long for the model to read in one go. "
                "Your message was saved; please send it again in shorter parts."
            )
            return
        to_model, incoming = self._with_record_notes(to_model, incoming, limit)

        reply: list[str] = []
        try:
            assert self._conversation is not None
            for chunk in self._conversation.stream(to_model):
                reply.append(chunk)
                yield ReplyChunk(chunk)
        except Exception as exc:  # the model runs native code; never lose the patient's message
            log.exception("model failed during a chat reply; restarting the model conversation")
            self._start_conversation()  # a failed turn can leave the model's state broken
            yield ErrorEvent(f"The model failed to answer ({exc}). Your message was saved; please send it again.")
            return
        finally:
            if reply:
                self._chats.add_message(self.chat_id, "assistant", "".join(reply))

        answer = "".join(reply)
        if not answer.strip():
            # Seen with MedGemma on GPU: after an empty answer the next ones are gibberish.
            log.warning("model returned an empty chat reply (%d tokens in); restarting the model conversation", incoming)
            self._start_conversation()
            yield ErrorEvent(
                "The model returned an empty answer, so I restarted the conversation with it. "
                "Your message was saved; please send it again."
            )
            return
        self._context_tokens += incoming + self._model.count_tokens(answer)
        self._new_records.clear()

    def _would_overflow(self, incoming: int) -> bool:
        needed = self._context_tokens + incoming + self._model.max_output_tokens
        return needed > CONTEXT_FILL_LIMIT * self._model.max_context_tokens

    def _roll_over(self) -> bool:
        """Carry a summary of this chat into a fresh model conversation; the stored chat stays one chat.

        Returns whether the summary worked (if not, the fresh conversation starts without it).
        """
        assert self.chat_id is not None
        messages = self._chats.messages(self.chat_id)[:-1]  # the message being sent goes to the new conversation
        self._earlier_in_chat = self._summary_of(messages)
        self._prepare_context()
        self._start_conversation()
        return self._earlier_in_chat is not None

    def close(self, summarise: bool = True) -> str | None:
        """Frees the model conversation and (by default) writes the chat's summary.
        Without a summary the chat stays unsummarised and is summarised on the next open()."""
        self._close_conversation()
        if self.chat_id is None or not summarise:
            return None
        return self._summarise(self.chat_id)

    def _close_conversation(self) -> None:
        if self._conversation is not None:
            self._conversation.close()  # frees the model's memory for this chat
            self._conversation = None

    def _summarise(self, chat_id: int) -> str | None:
        summary = self._summary_of(self._chats.messages(chat_id))
        if summary:
            self._chats.set_summary(chat_id, summary)
            self._care.record(
                CareKind.CONSULTATION_SUMMARY, Agent.CONSULTANT, Source.MODEL_WRITTEN, summary[:400],
                ref=("chat_sessions", chat_id),
            )
        return summary

    def _record_warning(self, flags: Sequence[str], matched: Sequence[str], source: Source, where: str) -> None:
        """Tell the other agents a warning sign came up: the rule's labels, never the patient's own words."""
        assert self.chat_id is not None
        signs = f": {'; '.join(matched)}" if matched else ""
        self._care.record(
            CareKind.SAFETY_FLAG, Agent.CONSULTANT, source,
            f"Warning sign in {where} ({', '.join(flags)}){signs}. The urgent message was shown.",
            data={"flags": list(flags)}, ref=("chat_sessions", self.chat_id),
        )

    def _summary_of(self, messages: Sequence[ChatMessage]) -> str | None:
        if not any(m.role == "user" for m in messages):
            return None
        # Keep the newest messages that fit in one input turn.
        budget = self._model.max_turn_tokens - self._model.count_tokens(SUMMARY_SYSTEM)
        while len(messages) > 1 and self._model.count_tokens(build_summary_prompt(messages)) > budget:
            messages = messages[1:]
        prompt = build_summary_prompt(messages)
        conversation = self._model.start(SUMMARY_SYSTEM)
        try:
            with self._monitor.turn("summarizer", grounding=prompt):
                summary = "".join(conversation.stream(prompt)).strip()
        except Exception:
            log.exception("model failed while summarising a chat; it stays unsummarised until the next start")
            return None  # stays unsummarised; retried on the next open()
        finally:
            conversation.close()
        return summary or None
