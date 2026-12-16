# virtual-surgeon

A private AI recovery assistant for people after orthopedic surgery, built first for plate fixation (ORIF) of both
forearm bones. It runs entirely on your own Mac: a local medical language model, the camera, and a local database.
Nothing about you leaves the computer unless you turn on the optional ElevenLabs voice.

> **Prototype, not a medical device.** It never diagnoses, never changes medicines, never reads X-rays and never
> replaces your surgeon. Medical content beyond the original forearm rules has not been clinically reviewed.

## What it does

- **Explains your papers.** Upload discharge letters, radiology reports or physio sheets in any format (PDF, Word,
  photos, iPhone HEIC). The text is read on the Mac; you check it against the paper, then get it in plain words with
  questions to ask your surgeon. X-rays are stored with their date, never interpreted.
- **Measures your elbow.** The camera estimates how straight your elbow gets (MediaPipe pose, heavy model on the GPU)
  and tracks it over time. Readings are labelled as camera estimates.
- **Guides your prescribed exercises.** Exercises come only from your surgeon's or physiotherapist's instructions
  (read from a document and confirmed by you, or typed in). A session goes step by step; the camera counts elbow reps
  and times holds. Stop rules (sharp pain, numbness, a rise in pain...) are code, not model output.
- **Talks things through.** A consultation chat (and a hands-free call) about symptoms, worries and recovery, with
  the context of your records, readings and earlier conversations.
- **Flags warning signs first.** Every message goes through a deterministic safety net before any model answers:
  numb or cold fingers, spreading redness, calf pain, breathlessness, crisis language and more. Urgent text is shown
  at once and stays on screen until you acknowledge it.

## How it is built

| Layer | What |
|---|---|
| Model | MedGemma 2 E4B (about 4B parameters) on LiteRT-LM, on the Mac's GPU; one model, several roles (consultant, document explainer, photo observer, rehab coach, quality judge) |
| Camera | OpenCV + MediaPipe Pose Landmarker; One-Euro smoothing, view checks and steady-hold detection in pure Python |
| Documents | macOS frameworks only: PDFKit, ImageIO, `textutil`, Apple Vision text recognition |
| Backend | FastAPI, SQLAlchemy + Alembic (SQLite), clean layers (domain ← application ← infrastructure / interfaces) enforced by import-linter |
| App UI | Vanilla JS pages served by the app (`/app`) |
| Home page | React + Vite + React Bits (`frontend/`, built into the package and served at `/`) |
| Voice (optional) | ElevenLabs speech-to-text and text-to-speech, behind an explicit consent switch |
| Quality | 570+ unit and integration tests, pyright, ruff, an observer that checks every model reply in code, and an eval suite with repeated trials for the model roles |

More: [`docs/SYSTEM_DESIGN.md`](docs/SYSTEM_DESIGN.md) explains the architecture and the reasons behind it. The
medical rules the models follow are in [`virtual_surgeon/knowledge/`](virtual_surgeon/knowledge).

## Requirements

- A Mac with Apple Silicon (built and tested on an M3 with 16 GB of memory) and a camera
- macOS (document reading uses macOS frameworks)
- Python 3.12 or newer (tested on 3.14)
- About 8 GB of free disk space for the models
- Node.js 20+ only if you want to rebuild the home page

## Setup

```bash
make setup      # .venv with the app and its dev tools
make models     # MediaPipe pose models (~40 MB) into models/
make medgemma   # MedGemma for LiteRT-LM (several GB); the HuggingFace repo may ask you to accept its terms first,
                # then run it as: HF_TOKEN=<your token> make medgemma
cp .env.example .env   # optional: ElevenLabs voice (see below)
```

## Run

```bash
.venv/bin/python -m virtual_surgeon
```

This loads MedGemma, starts the app at <http://127.0.0.1:8765> and opens the browser. The home page is `/`, the app is
`/app`. Choose your operated arm on the Progress check page. Other commands:

| Command | What |
|---|---|
| `python -m virtual_surgeon measure` | elbow measuring in an OpenCV window |
| `python -m virtual_surgeon chat` | the consultant in the terminal |
| `python -m virtual_surgeon history` | saved readings |
| `python -m virtual_surgeon monitor` | the observer's report on model replies |

Flags: `--port`, `--db`, `--camera`, `--side`, `--no-browser`. Environment overrides: `VS_DB`, `VS_PORT`,
`VS_PHOTO_DIR`, `VS_LLM_MODEL`, `VS_POSE_MODEL`, `VS_LOG`.

Your data lives in `data/` (database, photos, uploads, logs). It is ignored by git and never leaves the Mac.

### Optional: ElevenLabs voice

Put your key in `.env` (`ELEVENLABS_API_KEY=...`, see [`.env.example`](.env.example)). Then:

- the intro speaks in the ElevenLabs voice: its fixed sentences hold no personal data, are fetched once and cached in
  `data/voice-cache/`;
- in a call, after you tick the consent box, your speech is transcribed and the replies are spoken by ElevenLabs.
  Without the tick nothing is sent.

On the free plan, use one of ElevenLabs' default voices (listed in `.env.example`); shared library voices need a paid
plan.

## Development

```bash
make check       # ruff + pyright + layer contracts + pytest
make site        # rebuild the home page (frontend/) into the package
make site-dev    # Vite with hot reload against the running app
RUN_MEDGEMMA=1 .venv/bin/pytest tests/infrastructure/test_medgemma.py   # opt-in tests on the real model
```

The model evals (`make eval`, `evals/suite.yaml`) run on a separate eval harness, `agent-eval-observability`, expected
next to this folder (`make eval-install`). It is not part of this repository.

## Project layout

```
virtual_surgeon/
  domain/          pure rules: elbow geometry, safety net, rehab stop rules, records
  application/     use cases: consultant, observer, records, rehab coach, voice, monitoring
  infrastructure/  MedGemma, camera + MediaPipe, macOS documents, SQLite, ElevenLabs
  interfaces/      web app (FastAPI + static pages + built home page) and CLI
  knowledge/       medical rules (core + one pack per surgery)
  bootstrap.py     the only place where everything is wired together
frontend/          home page sources (React + React Bits)
tests/             unit and integration tests (fake models; real-model tests are opt-in)
evals/             model eval cases, fixtures with a fictional patient and synthetic reports
docs/              system design, results, plans
```

## Third-party code and models

- React Bits components (`frontend/src/reactbits/`, ported ones in `virtual_surgeon/interfaces/web/static/`): MIT +
  Commons Clause; the components themselves may not be sold. Details in [`frontend/LICENSES.md`](frontend/LICENSES.md)
  and [`virtual_surgeon/interfaces/web/static/vendor/LICENSES.md`](virtual_surgeon/interfaces/web/static/vendor/LICENSES.md).
- React, React DOM, motion, Hugeicons: MIT. ogl: Unlicense. GSAP: GreenSock Standard License.
- Fonts Hanken Grotesk and Atkinson Hyperlegible Next: SIL Open Font License 1.1 (texts next to the font files).
- Models are not included: MediaPipe Pose Landmarker (Apache 2.0) and MedGemma (Health AI Developer Foundations terms
  of use), each downloaded from its source.

## License

No license has been chosen yet, so all rights are reserved by the author.
