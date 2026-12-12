# Lecture intelligence contracts — v2

Executable contracts: lecture_planner/models.py, block_records.py, output.py and generated schemas/. One versioned result schema for all lecture lengths. The original Gemini history preserves v1 documentation.

## Data flow

1. YouTube metadata accessibility + duration discovery; actual media sample assessment.
2. Clip-relative atomic evidence and topics converted once to absolute source time; namespaced IDs, uncertain timings retained as null/empty rather than fabricated.
3. Structured blocks with student-facing body_markdown, key_points, formula LaTeX and diagram references. Evidence IDs are the immutable source anchors; references must resolve and every extracted observation must be covered or explicitly excluded.
4. Merge namespaced segment plans; only exact content/evidence/diagram equivalence with overlapping times is reconciled. Union references and dependencies, topologically order by available source timing. No fuzzy deletion.
5. Independent source audit per original window using the **merged** plan projection. Bounded recovery and explicit dispositions of prior issues. Missing topic evidence, exclusions, ambiguity, math/diagram review and incomplete prose remain visible.
6. Finalize v2 result. One UUID per run-local block, revision-1 snapshot, hash, searchable text, notebook/chapter metadata and separate canvas_bounds. Revision history belongs to notebook persistence, not source evidence.

## Storage and reliability

Each run has a pipeline/schema version, exact config match on resume, atomic manifest updates, process lock, independent stage clients and fingerprinted validated checkpoints. Fingerprints cover prompts, model, source range, schema and pipeline version. Raw attempts are separated by attempt number. Failed stages do not overwrite validated outputs; corrupt/stale checkpoints are quarantined. Concurrency is bounded and successful segments retained. Stage metrics track cumulative attempts/seconds/tokens; summed stage time is not wall-clock latency. No arbitrary provider switches. One run per process directory; production auth, database, quotas and retention are not yet implemented.

## Frontend/edit interface

A NoteBlock carries title, objective, topic and evidence IDs, prerequisites and ContentElements. Elements have typed kinds, body_markdown (nullable for legacy notes; missing triggers review), key points, evidence IDs, optional formula and diagram ID. Diagram specifications remain independent from scene geometry. A BlockRecord points to a local ID, persistent UUID and revision with immutable snapshots. Source evidence never changes when a block is edited; canvas_bounds is not hashed into the content. EditRequest includes UUID, expected_revision and user prompt. EditProposal contains a validated next revision. apply_block_edit returns a copied result, rejects stale revisions and preserves source references; review is mandatory. Apply using atomic compare-and-swap in future persistent storage, never automatically accept model output. Frontend must sanitize Markdown and asset URLs.

## Quality semantics

Structural coverage counts extracted evidence, not all teaching in a video. Source audit is probabilistic. Neither KaTeX nor diagram validation establishes truth. A result status of draft_ready_for_human_review means no known warnings from available checks, not verified notes. needs_review may still represent a completed job; see manifest and audit. Source timestamp gaps are preserved transparently. Human acceptance benchmark in phase1.md remains required.
