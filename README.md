# Lecture block planner

A Python backend prototype: public YouTube lecture → timestamped evidence → ordered note-block blueprint → source audit. It prints necessary blocks and saves JSON plus a readable Markdown report. No frontend or web server is included.

Read [the exact data contracts](docs/architecture.md) before extending the code. Models are in `lecture_planner/models.py` and machine-readable schemas are in `schemas/`.

## Setup

The delivered Desktop copy includes a self-contained Python 3.12 runtime and installed dependencies. Add your key to its `.env`, then use the Run command below. These setup commands are for a fresh checkout.

Python 3.12 recommended (tested). From this project folder:

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.lock.txt
cp .env.example .env
```

Create a key at https://aistudio.google.com/api-keys in a project with billing disabled, and enter it in `.env` next to `GEMINI_API_KEY=`. Do not paste your key into chat or commit it. `.env` is ignored by Git. No key is bundled or created automatically.

The default `gemini-3-flash-preview` has a documented free tier at the time of authoring. Availability and quotas depend on your project and may change. The program cannot inspect whether your project has billing enabled; using a key from a paid project can incur charges. It never enables billing, switches models, or falls back to a paid model. Free-tier data usage differs from paid usage; check Google's terms before submitting nonpublic material.

## Run

```bash
.python3 -m lecture_planner 'https://www.youtube.com/watch?v=plv9ovmwHmA'
```

Replace the placeholder with a real public lecture's 11-character video ID. Start with a short lecture. Optional flags: `--language English`, `--model MODEL_ID`, `--output runs`.

Console output lists each block's title and learning objective. Open `runs/<run-id>/blocks.md` for elements, key points, sources and review issues; `result.json` is the frontend-ready blueprint payload.

Resume after a transient failure with the original arguments and:

```bash
.python/bin/python3.12 -m lecture_planner 'YOUTUBE_URL' --resume runs/RUN_ID
```

Resume reuses completed JSON checkpoints. It does not repair invalid outputs automatically. Model/version/language must match. Unknown URLs are rejected before network access. Only public prerecorded videos supported by the provider are intended; live, private and restricted videos are not promised.

## Offline demo and tests

```bash
.python/bin/python3.12 -m lecture_planner --demo
.python/bin/python3.12 -m pytest -q
```

The demo is a small synthetic Ohm's law fixture. It never accesses a video or Gemini and is explicitly labeled demo. It demonstrates the data flow, not real model quality.

## Modules

- `models.py`: strict Pydantic contracts.
- `validation.py`: URL normalization, IDs, timestamps (`fit_span` 5s end tolerance), uncovered-topic checks, audit ID normalization, coverage and diagram checks.
- `prompts.py`: evidence extraction, block planning and source-audit instructions.
- `provider.py`: Gemini adapter with structured outputs, 10-minute default timeout (`GEMINI_TIMEOUT_MS`), and bounded retries on transient `429`/`503`/`504` errors (skipping daily quota limits).
- `__main__.py`: CLI orchestration, oEmbed/duration preflight, auto-routing > 360s videos to `segmented.py`, pre-save validation (`*.rejected.json`), checkpoints and reports.
- `tests/`: offline regression and mocked provider tests.

## Limitations

This plans blocks; it does not yet author final notes, embed search vectors or edit existing blocks. It sends the video twice (extraction and audit), so long lectures may exceed free-tier limits. It records usage without estimating unsupported prices. A live resumed run of the short photosynthesis video completed through planning, source audit and export; its content remains flagged for review. SDK compatibility and local validation tests are separate from end-to-end API verification.

A passing coverage check only proves all *extracted* evidence is accounted for. A second source pass can also miss material. Outputs require human review. Evidence timestamps and duration are model-reported. Keep the checkpoint files to inspect errors.

## Official references checked 2026-12-10

- https://aistudio.google.com/docs/video-understanding
- https://aistudio.google.com/docs/structured-output
- https://aistudio.google.com/docs/pricing

YouTube URL input is documented as a preview feature. The adapter uses the Google GenAI SDK's generate_content interface; live support for your chosen model/project must be verified with your key.

## Incomplete-response handling

The Gemini adapter uses LOW thinking for Gemini 3 and a 32,768-token output limit. MAX_TOKENS, empty responses and malformed JSON receive one compact-regeneration attempt. Safety finishes are not retried. Raw text, finish reasons and usage are saved per attempt. Plan reference errors receive one validated repair attempt; evidence checkpoints remain unchanged. These are bounded retries, not a guarantee that every lecture will complete. A successful run may have status needs_review when source or content warnings remain.

## Segmented extraction

Videos longer than `360` seconds (detected automatically via `fetch_youtube_duration()` during preflight) are routed to `segmented.py` automatically when running `python -m lecture_planner URL`. You can also invoke `python -m lecture_planner.segmented URL --duration SECONDS` directly to extract overlapping six-minute clips, build plans per clip, repair any declared topics with zero evidence (`tfix*`), audit coverage, and extract up to three audit-identified missing regions (`fix*`) before re-auditing. Use `--prior-audit PATH` to seed known omissions. Resume with identical URL/duration and `--resume runs/segmented-RUN_ID`; completed stages are reused.

Clip timestamps are requested relative to the clip and converted to lecture time once. IDs are namespaced per segment. Overlap evidence is retained for traceability, so adjacent blocks may repeat boundary concepts; semantic deduplication is not yet implemented. Supplemental recovery blocks are appended. Unknown audit references are normalized to parent block IDs or flagged as warnings.

## Input and equation checks

Both live entry points run a fast YouTube oEmbed preflight (`preflight_youtube()`) and watch-page duration check (`fetch_youtube_duration()`) before extraction, saving `input-assessment.json` without consuming a Gemini video call or hitting full-video preflight timeouts. Private/unavailable videos are still rejected cleanly via `require_ready()`.

Content elements now accept a nullable `latex` field. New equation elements should populate it with bare LaTeX. Existing plans remain readable; missing formula fields generate review warnings. KaTeX validates syntax and renders a standalone MathML equation gallery (`equations.html`) alongside `math-validation.json`. Node.js is required; install the locked renderer dependency with `npm ci --prefix math_renderer --ignore-scripts`. Unsafe links/HTML/macro definitions are rejected. Renderer failure produces not_checked warnings, not a false pass.

Formatting validation cannot establish mathematical truth, units, source accuracy, or pedagogical completeness. The source audit checks for these errors probabilistically; no symbolic proof engine is implemented. The new gate was tested offline with mocked decisions. Daily quota prevented fresh live input-assessment verification. Seven existing source formulas passed rendering; two legacy equation blocks lack dedicated LaTeX fields and remain flagged.

## Diagram generation

Gemini designs diagram geometry from each saved diagram specification and its supporting evidence. There are no subject-specific templates or template fallbacks. A generic SVG renderer draws the validated scene primitives. Generation uses your configured GEMINI_MODEL and GEMINI_API_KEY, consumes Gemini quota, and does not use OpenAI.

Both entry points export diagrams/index.html, SVG files, editable scene JSON, specifications and a manifest linking diagrams to blocks and evidence spans. Identical successful generations are cached. Failures remain pending_generation without a substitute image. Generated diagrams require review; schema validation does not prove scientific correctness. Historical runs/diagram-preview files were made by the removed template renderer.

Generate from saved evidence and a plan:
```bash
.python/bin/python3.12 -m lecture_planner.diagrams --plan PATH_TO_PLAN_JSON --evidence PATH_TO_EVIDENCE_JSON --output runs/my-diagrams
```

Rerender a generated scene without an API call:
```bash
.python/bin/python3.12 -m lecture_planner.diagrams --scene PATH_TO_SCENE_JSON --output runs/edited-diagram
```

Shapes and text remain editable in scene JSON. There is no graphical editor yet. Labels are escaped and arbitrary SVG markup is not accepted. Diagram labels currently use Unicode; LaTeX typesetting remains in the separate equation gallery.
