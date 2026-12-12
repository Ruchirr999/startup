# ChatGPT branch — Phase 1 implementation and acceptance plan

Baseline: Gemini commit a8eccc2f6e50ebc5384b97ac788edc0f8c3c6169. Main and Gemini are unchanged. This branch deliberately extends Gemini; it does not merge unrelated main history.

## Implementation sequence

1. Reconcile overlapping windows conservatively. Merge only exact note content, diagram specifications and evidence observations with overlapping timing; union source IDs, redirect dependencies, and retain distinct material. If merging would violate the plan contract, retain the original blocks.
2. Unify live short and long processing; one window serves short lectures, multiple for long lectures. Verify accessibility separately from actual media with bounded samples. Fail safely if duration is unknown, or accept a manually verified duration.
3. Use validated, fingerprinted checkpoints for all model stages. Quarantine malformed/stale caches, keep raw responses by attempt, journal independent stages/usage under a lock, and permit only one process per run. Parallel jobs do not share Gemini clients. Successful sibling stages remain cached after a failure. Provider retries and repairs are bounded; no automatic model/billing switch.
4. Audit the **merged** plan on each original clip. Store initial findings, target up to three missing ranges (configurable), merge recovered evidence, then explicitly re-audit original findings. Every prior issue must receive a reasoned resolution or remain visible. Preserve source gaps, missing topics, and failed recovery warnings.
5. Author student-facing markdown plus typed key points, LaTeX, evidence references and diagram specs. Missing authored prose, unresolved source timings, pending diagrams and formatting problems require review. A syntax check is not mathematical proof; an AI audit is not ground truth.
6. Export typed result v2 and stable block records, separate layout, immutable revision snapshots, search text and model provenance. Implement propose/apply prompt-edit service boundary (not graphical editor). Revisions preserve identity, source coverage and other blocks; reject stale proposals; mark prior audit stale.
7. Run offline unit and integration tests, export schemas, and prepare a real lecture benchmark. Live acceptance needs credentials, network, provider quota and human review.

## Gate for moving to Phase 2

Proposed target, not measured yet: at least 9/10 benchmark lectures finish (including full university lectures), 100% structurally accounted evidence, no unexplained blocking audit issues, >=95% manually scored key-concept recall, >=95% equation and sampled timestamp accuracy (within 15s), and no serious hallucinations or silent content-loss cases. Manually score diagrams and readability; require pedagogy >=4/5. Measure median and worst per-lecture latency, token/request counts, resumability and cost using the selected provider's real billing terms. Do not claim these thresholds are met until measured.

Use the supplied cases (visual, board, formulas, Hindi, worked examples). Prepare a human outline independently of generated notes; sample equations, timestamps and diagram labels against original videos. Treat search-indexed URLs as candidates; actual video usability is checked at runtime.

## Operations

```sh
python -m lecture_planner --demo
python -m pytest -q
python -m lecture_planner.export_schemas
python -m lecture_planner 'https://www.youtube.com/watch?v=aircAruvnKk' --workers 1
python -m lecture_planner --resume runs/RUN_ID --workers 1
python -m lecture_planner.benchmark                                 # dry run
python -m lecture_planner.benchmark --execute --case neural          # consumes Gemini quota
```

Use a suitable Gemini account/key configured locally in .env; no API key is stored in Git. Benchmark each selected case deliberately; do not launch 10 long runs without considering quota and cost. Node/KaTeX must be installed for actual math rendering. Checkpoints are local files, not a production multitenant job database. Old Gemini manifests cannot resume with the new version; keep old artifacts for comparison, start new version runs. If a resumed run fails, previously exported result.json is a last-successful snapshot; consult manifest status before display.

## Prompt edit contract

```python
from lecture_planner.block_records import EditRequest, propose_block_edit, apply_block_edit

request = EditRequest(block_id=block_uuid, expected_revision=1,
                      prompt="Explain this derivation in simpler steps")
proposal = propose_block_edit(result, request, provider)
# Inspect and approve the candidate before applying.
updated = apply_block_edit(result, proposal)
# Future storage layer must atomically compare-and-swap expected_revision.
```

A proposal cannot replace source IDs, diagram references, layout, order or prerequisites. It can rewrite the title, objective, explanations, key points and add source-supported elements. The previous revision is retained, search text and content hash are recalculated, and the edited block is marked for review. Model compliance alone does not verify correctness. Diagram editing, collaborative persistence, auth, retrieval and UI are future work. Do not rerun lecture generation over a user-edited notebook; keep notebook edit history in independent storage.

## Remaining live acceptance work

Offline tests exercise mocked end-to-end processing, partial worker failure/resume, explicit audit decisions, exact versus non-equivalent overlapping source material, and prompt-edit preservation. They cannot establish Gemini media access or quality. No real API key or external network was available during this implementation. Live benchmark results must be obtained before claiming Phase 1 production readiness.

## Verification performed for this branch

- 45 offline tests passed (including the real KaTeX renderer using locally installed locked dependencies).
- Mocked 45-minute lecture completed with bounded windows, parallel workers, merged output and coverage accounting.
- Injected network/segment failure: sibling checkpoints survived and resume retried the failed stage only.
- Corrupted and altered checkpoint payloads were quarantined and regenerated; duplicate resume was rejected.
- Unique evidence across overlapping segments survived; identical content retained both source references.
- Mock media marked noneducational was rejected before extraction; mock daily quota was not retried.
- Valid equations rendered; disallowed external math commands were rejected.
- Prompt edit preserved UUID, source evidence, canvas placement and revision history; stale revision and invalid evidence changes were rejected.

Real video processing and the ten-case acceptance benchmark remain **not run**: no configured Gemini key in the environment. Offline success is not a guarantee of production performance.
