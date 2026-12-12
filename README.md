# Lecture block planner — ChatGPT Phase 1

Python backend: public prerecorded YouTube lecture → source-grounded evidence → authored academic note blocks → merged source audit and bounded recovery → equations, editable diagrams and revision-ready block records.

Read [Phase 1 plan and acceptance criteria](docs/phase1.md) and [the v2 contract](docs/architecture.md). Includes a local-only whiteboard UI; no public server or multi-user storage is included.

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

## Local whiteboard UI (Gemini layout, ChatGPT pipeline)

```sh
python -m lecture_planner.server
```

Open http://127.0.0.1:8765. Use **+ New → Demo → Generate Blocks** to test without consuming API quota, or paste a public lecture URL for live generation with your configured Gemini key. The original sidebar, whiteboard, source links, diagram cards, drag/selection/zoom and bottom Q&A are retained. KaTeX comes from the locally installed locked dependency; run `npm ci --prefix math_renderer --ignore-scripts` if necessary.

Run progress and resumable failures are shown in the UI. Manual title/objective edits append revisions; canvas movement does not change content revisions. Notebook changes are saved separately in `runs/<id>/notebook.json`; generated `result.json` remains unmodified. Legacy runs are imported at revision 1 with their existing UUID/placement where available. Prompt-driven block changes remain a future UI feature; the validated proposal/apply backend remains available. The server is localhost-only, not a production multi-user service. Use `--no-llm` to disable Gemini Q&A.

### Optional account mode (local prototype)

Apply supabase/migrations/001_notebooks.sql in a new Supabase project. Configure email confirmation, Google OAuth and the site/redirect URL http://127.0.0.1:8765 in Supabase Auth. Set SUPABASE_URL and SUPABASE_PUBLISHABLE_KEY (sb_publishable_...) together in .env and restart. Never use a secret or service role key. With both unset the original local runs remain available without login. Use a separate OS account for each untrusted local user.

Each signed-in account has a separate local directory under account-runs and Postgres JSONB notebook snapshots protected by owner policies. The server validates bearer tokens with Supabase Auth. Generation uploads on completion polling, so keep the page open. Edits use version-checked writes. Refresh after conflicts. Local-only lectures are not automatically imported. Diagram files and raw checkpoints stay on the original machine. This mode is for trusted local development. Deploying publicly still requires HTTPS, hardened session handling, quotas, a durable worker queue, private asset storage and live isolation tests.

Use Edit on a card to request and preview an element change. Apply saves an explicit revision. Undo restores the preceding snapshot as a new revision. Drag corners to resize. Pinch on the canvas or use the zoom buttons. Ask uses the current lecture or selected blocks and recent questions. Without Gemini, lookup results are labelled local.

### Sidebar library

Create empty notebooks and chapters with the plus buttons. Use each item's ••• menu to rename, move or send to Trash. Search matches notebook, chapter or lecture names. Restore a deleted group with its contents from Trash. Restoring to an existing path combines its contents with the current folder. The versioned library.json index is local to the runs directory (separate for each signed-in user). Sidebar changes do not rewrite lecture sources, remove files, revoke direct run access, or sync to other devices. Back up the entire runs directory including this index.

### Whiteboard tools

Open a lecture and choose + Note or Write. The editor supports a Markdown subset (headings, bullets, bold, italics, highlights and dollar-delimited LaTeX) with a live preview. Duplicates and personal cards are separate from source evidence. The original AI Edit control remains for generated cards. Delete hides the card on the board. Undo/Redo restores up to 30 board actions, including moves, grid arrangement, text and drawings. Use Cmd/Ctrl+Z or Cmd/Ctrl+Shift+Z outside the editor. Library operations use Trash separately.

Drag a sidebar lecture onto a chapter, or drop on a notebook for its General chapter. The Move menu also works without a mouse. Click a diagram for a viewport-sized preview. Library hides the sidebar. Focus leaves just the board and tool strip. Press Escape or Focus to exit.

Draw captures pen, mouse or touch pointer input on a transparent SVG overlay. Choose pen, marker, color, width or stroke eraser. Exit drawing to pan, select or move objects. Ink is anchored to the whiteboard, not attached to cards. Board saves include ink and recent undo snapshots and can grow large on heavily annotated lectures. Ask notebook searches visible cards across the current sidebar notebook and links back to the originating lecture. The local fallback is keyword-based.

The server remains loopback-only. iPad access requires a trusted HTTPS deployment or private authenticated tunnel with appropriate origin handling. Do not expose the development server directly to the public network. Physical stylus behavior has not been verified.
