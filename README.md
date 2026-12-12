# Lecture block planner — ChatGPT Phase 1

Python backend: public prerecorded YouTube lecture → source-grounded evidence → authored academic note blocks → merged source audit and bounded recovery → equations, editable diagrams and revision-ready block records.

Read [Phase 1 plan and acceptance criteria](docs/phase1.md) and [the v2 contract](docs/architecture.md). No frontend, public server or multi-user storage is included.

## Setup

Python 3.12 on macOS/Linux, Node.js for KaTeX.

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.lock.txt
npm ci --prefix math_renderer --ignore-scripts
cp .env.example .env
```

Set GEMINI_API_KEY in .env (never commit the key). GEMINI_MODEL defaults to gemini-3-flash-preview as inherited from the baseline; choose a model supported by your account. Configure your own billing/quota intentionally; no automatic paid fallback. Provider access, supported video formats and cost depend on account/model. Use public lectures only.

```sh
.venv/bin/python -m lecture_planner --demo
.venv/bin/python -m pytest -q
.venv/bin/python -m lecture_planner 'https://www.youtube.com/watch?v=aircAruvnKk' --workers 1
.venv/bin/python -m lecture_planner --resume runs/RUN_ID
```

All live lectures use one engine. Six-minute windows with 15-second overlap are defaults; use --segment-seconds, --overlap, --max-repairs, --workers (1–8). Smaller windows can help provider limits but increase call count. Unknown duration requires --duration SECONDS (verified). --notebook-id and --chapter-id attach stable metadata. Resume uses saved configuration; worker count may change. Legacy v1 runs must be restarted for v2. Only one process per run directory.

## Results

- result.json: typed v2 output; note content, stable block records, revision history, evidence, audit, assets and metrics.
- blocks.md: human-readable notes with timestamp links.
- equations.html / math-validation.json: KaTeX syntax/rendering review; not proof of mathematical accuracy.
- diagrams/: scene JSON and generic SVG output; model-generated diagrams require review. Pending assets retry on resume.
- manifest.json: execution status, per-stage attempts, durations, request and token accounting. Successful processing is not verified scientific correctness.
- checkpoints/ and raw/: validated stage caches, quarantined invalid responses, raw attempts and repair diagnostics.
- audit.before-recovery.json / recovery.json: initial findings and targeted recovery outcomes.

## Edits and benchmark

Block UUIDs remain stable on resume. Immutable revisions enable future prompt-driven edits; the Python proposal/application interface already exists. See docs/phase1.md.

```sh
.venv/bin/python -m lecture_planner.benchmark
.venv/bin/python -m lecture_planner.benchmark --execute --case neural
.venv/bin/python -m lecture_planner.export_schemas
```

The benchmark is dry-run by default. All real results require source review; automated tests use mock providers and do not establish live reliability. Treat generated content as untrusted when rendering Markdown; sanitize HTML and external URLs in the future frontend.
