# Lecture intelligence contracts — version 1

This is the initial backend specification. `lecture_planner/models.py` is the executable contract; `schemas/` contains generated JSON Schemas. The prototype produces plans, not fully authored notes or rendered diagrams.

## Connection model

```mermaid
erDiagram
    SOURCE ||--o{ RUN : analyzed_by
    RUN ||--o{ TOPIC : identifies
    TOPIC ||--o{ EVIDENCE : contains
    EVIDENCE }o--o{ CONTENT_ELEMENT : supports
    NOTE_BLOCK ||--|{ CONTENT_ELEMENT : contains
    CONTENT_ELEMENT }o--o| DIAGRAM : references
    DIAGRAM }o--o{ EVIDENCE : supported_by
```

One YouTube source has many analysis runs. Each run has its own immutable evidence and plan. One piece of evidence can support several elements or blocks. A block contains several elements, so a concept, equation and diagram can remain one selectable learning unit.

## Source and run

The manifest records schema_version, pipeline_version, video_id, canonical URL, requested language, model, demo flag, run UUID, status and token usage per completed call. The URL's seek position is discarded: the task analyzes the whole lecture. No video download, transcript scraping or player is implemented.

A source ID is not a content fingerprint: a YouTube video can change. There is no automatic cross-run cache in this prototype. Explicit resume reuses the chosen run's checkpoints, with an exact configuration match.

## LectureEvidence

- `title`, `language`, `duration_seconds`: model-observed metadata, not independently verified YouTube metadata.
- `topics[]`: `id`, `title`, `span`.
- `evidence[]`: the atomic observations listed below.
- `unexamined_or_unclear[]`: source span and reason. These prevent a ready status.

A `Span` has nonnegative `start_seconds` and strictly greater `end_seconds`, bounded by the reported lecture duration. Times are approximate, relative to video start.

An `Evidence` item has:

| Field | Contract |
|---|---|
| id | Run-local unique label such as e1 |
| topic_id | Existing topic ID |
| kind | definition, explanation, equation, derivation, example, diagram, comparison, caveat |
| statement | Faithful paraphrase of an observed teaching point |
| modality | audio, visual, both |
| spans | One or more locations supporting the observation |
| concepts | Searchable concept names; not a global ontology |
| latex | Optional extracted equation |
| symbols | Symbol definitions and units |
| uncertainty | Explicit ambiguity, or null |

Evidence is an AI extraction, not verified ground truth. Do not invent a precise confidence probability. An incomplete or unreadable observation carries an uncertainty explanation.

## NoteBlock and ContentElement

A `NoteBlock` has `id`, `order`, `title`, `learning_objective`, `topic_ids`, `evidence_ids`, `prerequisite_block_ids`, and `elements`.

Each element has `id`, `kind`, `objective`, `key_points`, `evidence_ids`, and nullable `diagram_id`. Kinds are explanation, equation, derivation, example, diagram, comparison and caveat. Key points specify what future authored content must cover; they are not a claim that full notes have been written.

Block orders are consecutive. Prerequisites point only backward, preventing cycles. Each block's evidence IDs equal the union of its element references. A diagram element must reference an existing diagram; other element types may not do so.

The exported block record adds a UUID, revision 1, SHA-256 content hash and search_text. UUIDs persist when resuming a run. A new analysis run creates different UUIDs. Hashes exclude local block ID and order. Future canvas layout belongs in a separate record. Hashes detect exact equality; they do not provide semantic retrieval. Embeddings and database search are deliberately future work.

Future editing will retain a block UUID and append immutable revisions; this prototype only creates revision 1 and does not yet provide editing APIs.

## Diagram specification

A `Diagram` has `id`, `kind` (flow/schematic/graph/comparison/other), `purpose`, `origin`, `evidence_ids`, `elements`, `connections`, `constraints`, and `unresolved_details`.

`origin` is lecture_reconstruction or supplementary. Supplementary diagrams illustrate source-grounded material but must not imply the lecturer drew them.

Each element has `id`, `kind` (node/label/axis/curve/region), `label`, and `description`. Each connection has source_element_id, target_element_id, label and directed. All endpoints must exist. The referencing content element must include the diagram's evidence IDs.

These are semantic blueprints, not render-ready geometry. No arbitrary SVG, JavaScript or executable plotting code is accepted. A later typed renderer will need specialized coordinate, axis-unit and curve-data contracts for each supported scientific diagram family. Unreadable details remain unresolved; the planner must not invent numbers.

## Coverage and validation

Every extracted evidence item must be assigned to a content element or appear in excluded_evidence with a reason. Exclusions trigger human review. No item can be both excluded and covered. No unused diagrams are allowed.

Coverage of extracted evidence is NOT coverage of the entire video. A third model call revisits the video to identify omissions, incorrect equations or diagrams and poor boundaries. Blocking issues produce needs_review. Even a clean run is draft_ready_for_human_review, never “verified complete.” Audit warnings remain visible.

## Processing boundaries

1. Evidence extraction: full YouTube input → LectureEvidence.
2. Planning: persisted evidence text → BlockPlan.
3. Audit: full YouTube input plus evidence and plan → Audit.

Three sequential calls keep the first prototype simple. Full-video extraction and audit can exceed free quotas or context/output limits on long lectures. There is no paid fallback, automatic retry or unlimited repair loop. Failed runs retain checkpoints. Invalid cached output requires fixing/removing that stage checkpoint or starting a new run.

A production pipeline will need duration preflight, overlapping segment extraction, detailed reconciliation, targeted repair, durable job workers, authorization, retention rules and human evaluation. Do not deploy this CLI as a public multi-user backend.

## Storage

Each run folder contains manifest.json, evidence.json, plan.json, audit.json, result.json and blocks.md. JSON files are atomically replaced. The prototype is single-process; don't resume the same run concurrently. SQLite/PostgreSQL and embeddings can be added after validating the schema on real lectures.

## Evaluation before expansion

Use lectures with slides, handwriting, mathematical derivations and diagrams. Manually check missed concepts, missing worked examples, equation correctness, timestamp accuracy and useful block boundaries. Compare against a human outline. An automated source audit is helpful but cannot substitute for this evaluation.


## Timestamp repair update

Raw stage responses are saved before validation. A timestamp failure triggers at most one source-aware repair request. If repair fails or timing remains invalid, topic/gap spans become null and invalid evidence spans are removed, while the content is retained with an explicit uncertainty and review warning. Timestamps are never swapped or fabricated. Evidence span arrays may therefore be empty. A block without usable timing displays an unresolved-source message. This bounded repair supersedes the earlier statement that all invalid output requires manual checkpoint removal.
