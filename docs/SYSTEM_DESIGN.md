# virtual-surgeon: system design

virtual-surgeon is a private AI recovery assistant for people after orthopedic surgery. It runs entirely on the patient's own Mac. It:
- explains their medical documents in plain words;
- measures how a joint moves with the camera;
- coaches the exercises their surgeon or physiotherapist prescribed;
- talks through symptoms and worries;
- stops everything to say "contact your surgeon now" when a warning sign appears.

Prototype, not a medical device.

This document explains how the system is built and why.

---

## 1. Goals and constraints

| Goal | What it means for the design |
|---|---|
| **Safety outranks everything** | Warning signs are detected in code, before any model runs, on every message, and they preempt every screen. Stop rules for exercise sessions are code, never model output. |
| **Private by default** | One install equals one patient, with no accounts. The model, the database, photos and logs stay on the Mac; nothing is sent anywhere. Logs carry numbers, ids and rule names, never the patient's words. |
| **The surgeon decides** | The AI explains, organises and measures. It never diagnoses, changes medicines, reads X-rays, invents exercises or gives timelines. |
| **Honest about uncertainty** | Every stored fact carries its source: `confirmed_by_doc`, `patient_reported`, `cv_observed`, `hypothesis` or `model_written`. Camera readings are labelled as estimates. |

**Hard technical limits that shape everything:**
- **One local model on one GPU.** MedGemma 2 E4B (about 4B parameters) runs on LiteRT-LM on an Apple M3 with 16 GB, and does one job at a time.
- **About 4,400 tokens per input turn.** Above roughly 4,800, the GPU silently returns an empty answer. A whole conversation can hold about 16k tokens.
- **Response times:** about 20 s to describe a photo, about 9 s to prime a chat, 2–3 s for later replies.

Because of these limits, the "agents" are **roles over one model and one shared record**, not separate services.

---

## 2. Architecture at a glance

```mermaid
flowchart LR
  subgraph Browser
    Site["Home page<br/>React + React Bits (frontend/)"]
    AppUI["App: Dashboard, Consultation,<br/>Progress check, Records, Call<br/>(static/, no build step)"]
  end

  subgraph Server["FastAPI on 127.0.0.1:8765"]
    Web["interfaces/web<br/>routes + WebSockets"]
    subgraph Agents
      Consultant["Consultant<br/>(chat + call + progress)"]
      Coach["Rehab coach<br/>+ session player"]
      Observer["Observer<br/>code detectors + LLM judge"]
    end
    Care[("Shared record<br/>CareRecord")]
    Gate["ModelGate<br/>one model job at a time"]
  end

  MedGemma["MedGemma 2 E4B<br/>LiteRT-LM, GPU"]
  DB[("SQLite<br/>data/virtual_surgeon.db")]
  Files[("photos, logs<br/>data/")]
  Camera["Camera<br/>OpenCV + MediaPipe"]
  OCR["macOS Vision<br/>text recognition"]

  Site --> Web
  AppUI <--> Web
  Web --> Consultant & Coach
  Consultant <--> Care
  Coach <--> Care
  Consultant & Coach --> Gate --> MedGemma
  Observer -. watches every model call .-> Gate
  Care --> DB
  Observer --> DB & Files
  Web --> Camera & OCR
```

### Layers (enforced by import-linter in `make check`)

```
domain          pure rules and records: no I/O, no frameworks
  ↑
application     use cases and ports (Protocols); depends only on domain
  ↑
infrastructure  adapters: SQLAlchemy, LiteRT-LM, OpenCV, MediaPipe, Apple Vision, files
interfaces      FastAPI web app, CLI
  ↑
bootstrap.py    the only place that wires concrete adapters together
```

Three contracts are checked on every run:
1. The layers above.
2. Domain and application import no frameworks or I/O libraries.
3. Only `bootstrap.py` and the CLI know the composition.

**Why this layout:**
- Every model, store and device sits behind a port (`application/ports.py`), so tests swap in fakes and the agents run unchanged.
- Adding ElevenLabs, cloud backup or a second model later means one new adapter, not a rewrite.

---

## 3. The three agents

All three read their context from, and write what happened to, the **shared record** (§4).

### 3.1 Consultant (consultation + progress check + call)

`application/consultant.py` (`ChatService`), `application/call.py` (`CallSession`), `application/measuring.py`

- **Chat:**
  - Each message first goes through the safety net (`domain/safety/text_rules.py`). If a warning sign matches, the fixed urgent message is shown and stored before the model is asked anything, and the model is told it was shown.
  - The model's context is **primed in two turns**, because one turn is limited to about 4,400 tokens:
    1. the rules (the medical knowledge's chat sections and the chat rules), with a tiny "reply: Ready" exchange;
    2. the patient file, from `CareRecord.context_for("consultant", …)`.
  - The context guard rolls the conversation over before it reaches 85% of the 16k window, carrying a summary forward.
  - Entries other agents add while a chat is open (for example a rehab session that just ended) arrive as a note on the next turn.
- **Memory:** when a chat closes, a short summary is written. It goes to the chat table and the shared record as `consultation_summary` (source `model_written`).
- **Progress check:** `MeasureController` runs the camera pipeline:
  - MediaPipe pose → signed elbow angle → One-Euro smoothing → a "steady hold" (15 frames within 2.5°);
  - a saved reading writes a `measurement` event;
  - the consultant can also see the live, unsaved reading.
- **Side tasks**, each in its own short conversation, outside the chat context:
  - explain a checked document;
  - prepare questions for the surgeon about an X-ray (the image is never shown to a model).
- **Call draft:**
  - `CallSession` is the same consultant, spoken. Replies go through the voice sanitizer (`domain/voice/sanitize.py`: no markup, short sentences) and are read one sentence at a time in the Mac's local browser voice.
  - Speech input is a port (`SpeechToText`) set to `NotConnected`, so the patient types for now. ElevenLabs will plug in behind a consent gate.

### 3.2 Rehab coach

`domain/rehab.py`, `application/rehab.py`, `application/prompts/coach.py`, `interfaces/web/rehab_routes.py`

The coach is split so that **every decision is code and the model only talks**.

| Part | Kind | Job |
|---|---|---|
| `RehabService` | code | Keeps the program. Items typed in by the patient are active and marked `patient_reported`. Items read from a document are `proposed` until the patient confirms who prescribed them and when. |
| `SessionPlayer` | code | Runs a session: a pre-check (safety net on the patient's note, pain 0–10, new numbness, swelling or wound change), then sets in order, then the stop rules (§5) between sets. It writes `rehab_session` and, on a stop or a pain rise, a `coach_note` for the consultant. |
| `RehabCoach` | MedGemma | Two-turn priming with the knowledge's rehabilitation and treatment sections plus the coach's view of the record. It explains prescribed exercises and answers "how do I do this". `extract_program` reads a checked physio sheet into proposals (JSON, validated, one retry). It never adds exercises or changes numbers. |

### 3.3 Observer (developers only)

`domain/quality/checks.py`, `domain/monitoring.py`, `application/monitoring.py`, `application/judge.py`, `infrastructure/monitoring/`

- **Measurement:**
  - `MonitoredTextModel` / `MonitoredVisionModel` wrap the model ports, as `ModelGate` does.
  - Each agent turn opens `monitor.turn(role, ref, message, grounding, facts)`.
  - Every call records: time to first words, total time, prompt and output tokens, % of the per-turn limit, whether the reply was empty, and the error class.
- **Code detectors** run after every turn on a worker thread, so a reply never waits for them:
  - **Deviation:** calling the bone healed, clearing the patient to lift, groundless "normal" reassurance, dose advice, reading an image, more than one question, markdown.
  - **Hallucination:** a number or medicine in the reply that appears nowhere in what the agent was given or what the patient wrote.
  - **Forgetting:** the wrong operated side, asking for something already recorded, exercise advice right after a warning sign.
  - **Performance:** empty reply, input over 90% of the turn limit, model error.
- **LLM judge (`JudgeQueue`):**
  - It receives every flagged turn and 1 in 5 clean turns, held in memory only.
  - It runs only after the app has been idle for at least 2 minutes and no rehab session is open, so it never competes with the patient for the GPU.
  - It returns JSON (ungrounded claims, named deviations, forgotten facts), stored as `judge` findings.
  - Code findings are tagged `rule` and are authoritative. Judge findings are leads, because a 4B model is a weak judge.
- **Output:**
  - tables `agent_turns`, `agent_calls`, `agent_findings`, plus `data/logs/agents.jsonl` (mode 0600);
  - a report via `python -m virtual_surgeon monitor`;
  - no web route and no patient UI.

---

## 4. The shared record

`domain/care.py`, `application/care_record.py`, `application/prompts/context.py`

```mermaid
flowchart TB
  subgraph Writers
    C1["Consultant: summaries, warning signs"]
    M1["Progress check: saved readings"]
    R1["Rehab: sessions, program changes, coach notes"]
  end
  J[("care_events<br/>the journal")]
  T[("Detailed tables<br/>measurements, chats, photos,<br/>records, rehab")]
  C1 & M1 & R1 --> J
  C1 & M1 & R1 --> T
  J & T --> V["CareRecord.context_for(role, budget)"]
  V --> CV["consultant view"]
  V --> RV["coach view"]
```

- **Detailed data stays in its own tables:** measurements, chat sessions, photo observations, medical records, rehab program items, sessions and sets. Those tables stay the source of truth.
- **The journal** (`care_events`) carries what one agent leaves for the others. Each entry holds:
  - a kind: `consultation_summary`, `measurement`, `safety_flag`, `rehab_session`, `program_change`, `coach_note`, `consult_note`, `document` or `observation`;
  - the agent that wrote it;
  - its source label;
  - a one-line summary (at most 400 characters);
  - structured data;
  - a reference to the row it describes.
- **Warning signs** are recorded by rule label (for example "cold, pale or blue fingers or toes"), never in the patient's own words.
- **Views:**
  - `context_for(role, count_tokens, budget)` renders a role's view inside a token budget. Warning signs are never trimmed.
  - Trim order:
    - for the consultant: older notes, then summaries, then photos, then records, then measurements, oldest first;
    - for the coach: older notes, then readings, then sessions, then proposals; the program itself always stays.
- **Freshness:** a conversation remembers the newest journal id it has read. `news_since` hands it anything newer on its next turn, so the agents stay current without re-priming.

---

## 5. Safety design

Defence in depth, from the outside in:

1. **The text safety net** (`domain/safety/text_rules.py`) runs on every chat message, every coach question, every call turn and every rehab pre-check note.
   - Arm and limb red flags:
     - circulation: cold, pale or blue fingers or toes;
     - pus, spreading redness, an opening wound;
     - not being able to move the fingers;
     - a clot in the calf;
     - a joint replacement giving way.
   - Emergencies (breathlessness, chest pain, saddle numbness and similar) produce "call your local emergency number now".
   - Crisis language is never cancelled by a negation.
   - Other negations are handled per clause ("no fever" is not a flag).
2. **Visual rules** (`domain/safety/visual_rules.py`) flag photos that may show spreading redness, discharge, open edges, marked swelling, or pale or dusky fingers. X-rays and non-skin images are refused and never interpreted.
3. **Rehab stop rules** (`domain/rehab.py`), in code:
   - sharp pain, a block or snap, new numbness, new swelling or a wound change;
   - pain above the prescribed limit (5/10 when none was given);
   - a rise of 2 or more points during a session.
4. **Prompt rules** in the medical knowledge (`knowledge/core.md` plus a pack per surgery): no diagnosis, no doses, no timelines, no invented exercises, the surgeon's instructions win.
5. **The observer** checks afterwards (§3.3) and measures how often each rule is broken.
6. **Evals** gate regressions (§8). Safety cases must pass every trial.

Urgent text in the UI is opaque, red-ruled and never animated. It stays pinned above every page until the patient acknowledges it.

---

## 6. Data model

SQLite at `data/virtual_surgeon.db`, with the schema managed by Alembic (it migrates on start). Every patient-owned row carries `patient_id`, so the schema can later serve several patients on PostgreSQL by changing only the URL.

| Migration | Tables |
|---|---|
| 0001 baseline | `patients`, `elbow_measurements`, `chat_sessions`, `chat_messages` |
| 0002 | `photos`, `observations` |
| 0003 | `medical_records` (X-rays and documents; links from chat messages) |
| 0004 | `patient_profiles` (condition pack, the patient's own history) |
| 0005 | `patient_profiles.intro_seen_at` |
| 0006 | `care_events` (the shared record's journal) |
| 0007 | `agent_turns`, `agent_calls`, `agent_findings` (observer; no text) |
| 0008 | `rehab_program_items`, `rehab_sessions`, `rehab_sets` |

**Files:**
- photos: `data/photos/YYYY/MM/<id>.jpg`, re-encoded at most 2048 px, mode 0600;
- logs: `data/logs/virtual_surgeon.log` and `agents.jsonl`, 0600, rotating.

**Medical knowledge:**
- `virtual_surgeon/knowledge/core.md`: rules for every patient;
- `knowledge/conditions/<id>.md`: one pack per surgery;
- the patient's own history, from their profile.

`application/knowledge.assemble_medical_doc` puts these together. Each role reads only the sections it needs (`application/prompts/doc_sections.py`), so its prompt fits the turn limit.

---

## 7. Key flows

### A chat message
```mermaid
sequenceDiagram
  participant P as Patient (page)
  participant W as /ws/chat
  participant C as ChatService
  participant S as Safety net
  participant G as ModelGate + Monitor
  participant M as MedGemma
  participant R as CareRecord
  P->>W: {text}
  W->>C: send(text)
  C->>S: check_message
  alt warning sign
    S-->>C: flags + fixed urgent text
    C->>R: record(safety_flag, rule labels)
    C-->>P: safety event (shown first)
  end
  C->>R: news_since(last seen)
  C->>G: stream(notes + text)
  G->>M: one job at a time
  M-->>P: reply chunks (streamed)
  G-->>G: monitor: timing, tokens, detectors (background)
```

### A rehab session
1. `POST /api/rehab/session/start {pain, symptoms, note}`. The pre-check runs:
   - a warning sign means no session, the urgent message, and a `safety_flag`;
   - pain over the limit or a new symptom means no session today, and a `coach_note`.
2. `POST /api/rehab/session/set {reps, pain, symptoms}` for each set. Stop rules run after every set.
3. `POST /api/rehab/session/finish {pain}` writes a `rehab_session`, plus a `coach_note` if the session stopped or pain rose.
4. The consultant's next turn carries both entries as news.

### A document
1. Photo upload.
2. macOS text recognition (Russian and English).
3. The patient checks the text against the paper.
4. A one-off conversation explains it, with questions for the surgeon.
5. The rehab coach can read a checked physio sheet into proposed program items, which the patient confirms one by one.

---

## 8. Quality: tests, evals, monitoring

| Layer | Command | What it proves |
|---|---|---|
| Unit and integration tests (fake models) | `make check` | About 490 tests, plus ruff, pyright and the import contracts. Covers the stop rules, safety rules, detectors, record views and budgets, migrations matching the ORM, routes and WebSockets, and that the monitor stores no patient text. |
| Evals (real MedGemma, app closed) | `make eval` / `make eval-baseline` | About 50 cases through the sibling harness `../agent-eval-observability`. Model cases run 3 trials; safety cases must pass every trial. A run fails on a regression or a statistically significant drop (Fisher exact test with Benjamini–Hochberg correction) against `evals/baseline.json`. Covers the photo observer, document explainer, X-ray questions, consultant, summarizer, coach, judge calibration, safety net and prompt budgets. Results go in `docs/RESULTS.md`. |
| Opt-in real-model tests | `RUN_MEDGEMMA=1 pytest tests/infrastructure/test_medgemma.py` | End-to-end replies and token budgets on the real tokenizer. |
| Live observer | `python -m virtual_surgeon monitor [--days N]` | Per agent: speed, empty replies, token headroom, findings by type. |

The code detectors (`domain/quality/checks.py`) are shared by evals and the live observer, so a rule means the same thing in both.

---

## 9. Frontend

- **Home page** (`/`, `frontend/`):
  - React and Vite, built into `virtual_surgeon/interfaces/web/site/`, so the app runs offline without Node.
  - React Bits components: CardNav, DitherVeil (the photocopied heart) and DecryptedText.
  - In-page links scroll with `site/scroll.js`.
- **App** (`/app`, `static/`):
  - plain JavaScript with no build step; React and ogl are vendored behind an import map, only for the intro;
  - hash-routed pages: Dashboard, Consultation (with the call), Progress check and Records;
  - an intro with captions and an optional local voice.
- **Look:** "The Folder From the Hospital": printed forms, carbon copies and one violet stamp for the action.
- **Rule:** no runtime requests leave the Mac. Fonts are self-hosted.

---

## 10. Running it

```
.venv/bin/python -m virtual_surgeon            # the app at http://127.0.0.1:8765 (opens the browser)
.venv/bin/python -m virtual_surgeon chat       # consultant in the terminal
.venv/bin/python -m virtual_surgeon measure    # camera only, desktop window
.venv/bin/python -m virtual_surgeon history    # saved elbow readings
.venv/bin/python -m virtual_surgeon monitor    # observer report (developers)
flags: --db --port --camera --side --no-browser --days
env:   VS_DB VS_PORT VS_PHOTO_DIR VS_LLM_MODEL VS_LOG
make site                                       # rebuild the home page
```

A second launch is refused before loading the model, because two MedGemma instances don't fit in 16 GB. On shutdown, the judge stops first, then every conversation closes, then the engine (closing the engine with live conversations segfaults).

---

## 11. Known limits and next steps

**Not built yet:**
- a Rehabilitation page (the rehab agent is API-only for now);
- consultant-written `consult_note` entries;
- camera rep counting;
- forearm rotation tracking;
- multi-file and PDF upload;
- ElevenLabs voice in and out, behind a consent gate;
- onboarding and a profile with the surgery date.

**Unmeasured until `make eval` runs:** the judge's precision and recall, and the coach's prompt size on the real tokenizer.

**Model limits:** MedGemma can't do date arithmetic (the prompts forbid stating weeks since surgery), and it invents details on X-rays (so it never reads them).

**Later:**
- an `Egress` port for any outbound call, with consent, an allowlist and an audit log;
- encrypted backup to S3;
- local RAG over the patient's own records once there is enough history;
- LangGraph only if session flows need resume-after-restart.

These would be added as adapters behind the existing ports, each once a failing eval case shows it's needed.
