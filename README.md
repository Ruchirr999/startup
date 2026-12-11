# Lecture block planner

A Python backend prototype: public YouTube lecture → timestamped evidence → ordered note-block blueprint → source audit. It prints necessary blocks and saves JSON plus a readable Markdown report. No frontend or web server is included.

Read [the exact data contracts](docs/architecture.md) before extending the code. Models are in `lecture_planner/models.py` and machine-readable schemas are in `schemas/`.

## Setup

The delivered Desktop copy includes a local Python 3.12 environment and installed dependencies. Add your key to its `.env`, then use the Run command below. These setup commands are for a fresh checkout.

Python 3.12 recommended (tested). From this project folder:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
cp .env.example .env
```

Create a key at https://aistudio.google.com/api-keys in a project with billing disabled, and enter it in `.env` next to `GEMINI_API_KEY=`. Do not paste your key into chat or commit it. `.env` is ignored by Git. No key is bundled or created automatically.

The default `gemini-3-flash-preview` has a documented free tier at the time of authoring. Availability and quotas depend on your project and may change. The program cannot inspect whether your project has billing enabled; using a key from a paid project can incur charges. It never enables billing, switches models, or falls back to a paid model. Free-tier data usage differs from paid usage; check Google's terms before submitting nonpublic material.

## Run

```bash
.venv/bin/python -m lecture_planner 'https://www.youtube.com/watch?v=YOUR_VIDEO_ID'
```

Replace the placeholder with a real public lecture's 11-character video ID. Start with a short lecture. Optional flags: `--language English`, `--model MODEL_ID`, `--output runs`.

Console output lists each block's title and learning objective. Open `runs/<run-id>/blocks.md` for elements, key points, sources and review issues; `result.json` is the frontend-ready blueprint payload.

Resume after a transient failure with the original arguments and:

```bash
.venv/bin/python -m lecture_planner 'YOUTUBE_URL' --resume runs/RUN_ID
```

Resume reuses completed JSON checkpoints. It does not repair invalid outputs automatically. Model/version/language must match. Unknown URLs are rejected before network access. Only public prerecorded videos supported by the provider are intended; live, private and restricted videos are not promised.

## Offline demo and tests

```bash
.venv/bin/python -m lecture_planner --demo
.venv/bin/python -m pytest -q
```

The demo is a small synthetic Ohm's law fixture. It never accesses a video or Gemini and is explicitly labeled demo. It demonstrates the data flow, not real model quality.

## Modules

- `models.py`: strict Pydantic contracts.
- `validation.py`: URL normalization, IDs, timestamps, coverage and diagram checks.
- `prompts.py`: evidence extraction, block planning and source-audit instructions.
- `provider.py`: Gemini adapter with structured outputs and bounded request timeout.
- `__main__.py`: CLI orchestration, checkpoints, version metadata and reports.
- `tests/`: offline regression and mocked provider tests.

## Limitations

This plans blocks; it does not yet author final notes, render scientific diagrams, embed search vectors or edit existing blocks. It sends the video twice (extraction and audit), so long lectures may exceed free-tier limits. It records usage without estimating unsupported prices. No live Gemini test has been completed without a supplied key. SDK compatibility and local validation tests are separate from end-to-end API verification.

A passing coverage check only proves all *extracted* evidence is accounted for. A second source pass can also miss material. Outputs require human review. Evidence timestamps and duration are model-reported. Keep the checkpoint files to inspect errors.

## Official references checked 2026-12-10

- https://aistudio.google.com/docs/video-understanding
- https://aistudio.google.com/docs/structured-output
- https://aistudio.google.com/docs/pricing

YouTube URL input is documented as a preview feature. The adapter uses the Google GenAI SDK's generate_content interface; live support for your chosen model/project must be verified with your key.
