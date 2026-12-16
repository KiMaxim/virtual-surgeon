.PHONY: setup models medgemma check test lint types layers eval eval-baseline eval-install site site-dev

PY := .venv/bin
POSE_URL := https://storage.googleapis.com/mediapipe-models/pose_landmarker

# First run: a virtual environment with the app and its dev tools, then the models.
setup:
	python3 -m venv .venv
	$(PY)/pip install -e '.[dev]'

# MediaPipe pose models (heavy on the GPU, full as the CPU fallback), about 40 MB.
models:
	mkdir -p models
	curl -fL -o models/pose_landmarker_heavy.task $(POSE_URL)/pose_landmarker_heavy/float16/latest/pose_landmarker_heavy.task
	curl -fL -o models/pose_landmarker_full.task $(POSE_URL)/pose_landmarker_full/float16/latest/pose_landmarker_full.task

# MedGemma 2 E4B for LiteRT-LM (several GB). The HuggingFace repository may ask you to accept the model's terms
# first; then pass a token with HF_TOKEN=... make medgemma.
medgemma:
	$(PY)/litert-lm import --from-huggingface-repo litert-community/medgemma-2-e4b-it-litert-lm medgemma-2-e4b-it.litertlm

check: lint types layers test

test:
	$(PY)/pytest -q

lint:
	$(PY)/ruff check virtual_surgeon tests evals

types:
	$(PY)/pyright

layers:
	$(PY)/lint-imports

# Model evals (real MedGemma; close the app first). The harness is the sibling project
# ../agent-eval-observability; see evals/agents.py.
EVAL := $(PY)/python -m agenteval.cli --agents evals.agents:register eval --suite evals/suite.yaml --baseline evals/baseline.json

eval-install:
	$(PY)/pip install -e ../agent-eval-observability

eval:
	$(EVAL)

eval-baseline:
	$(EVAL) --update-baseline

# The landing site (React + React Bits) in frontend/. `make site` rebuilds it into the package
# (served at /); `make site-dev` runs Vite with hot reload against the running app on :8765.
site:
	npm --prefix frontend install --no-fund --no-audit
	npm --prefix frontend run build

site-dev:
	npm --prefix frontend run dev
