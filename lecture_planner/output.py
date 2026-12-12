"""One result contract and shared final checks for all lecture lengths."""
from pathlib import Path
from typing import Literal
from pydantic import Field
from .models import Record, AuditIssue, LectureEvidence, BlockPlan, Audit
from .block_records import build_block_records, BlockRecord
from .runtime import save, SCHEMA_VERSION
from .validation import validate_plan, validate_audit, normalize_audit, uncovered_topics
from .math_quality import check_math
from .diagrams import export_diagrams

class DiagramAssets(Record):
    assets: list[dict]

class RunResult(Record):
    board: dict = Field(default_factory=dict)
    history: dict = Field(default_factory=dict)
    board_version: int = 0
    schema_version: Literal["2.0"]
    status: Literal["demo", "needs_review", "draft_ready_for_human_review"]
    source: dict
    evidence: LectureEvidence
    plan: BlockPlan
    audit: Audit
    block_records: list[BlockRecord]
    diagram_assets: list[dict]
    metrics: dict
    edited_block_ids: list[str] = Field(default_factory=list)

def report(url, lecture, plan, status, audit, citations=None):
    lines = [f'# {lecture.title}', '', f'Source: {url}', f'Status: {status}', '',
             'These are AI-generated draft notes. Completeness and timestamps require human review.', '']
    for b in sorted(plan.blocks, key=lambda x: x.order):
        lines += [f'## {b.order}. {b.title}', b.learning_objective, '']
        for el in b.elements:
            lines += [f'**{el.kind}: {el.objective}**']
            if el.latex: lines += ['', '$$', el.latex, '$$', '']
            if el.body_markdown: lines += ['', el.body_markdown, '']
            else: lines += [f'- {p}' for p in el.key_points]
        ev = [e for e in lecture.evidence if e.id in b.evidence_ids]
        start = min((s.start_seconds for e in ev for s in e.spans), default=None)
        if citations:
            lines += [f"Source · {citations[i]['label']} · {citations[i]['location']}" for i in b.evidence_ids]
            continue
        lines += ['', (f'[Source at {int(start)}s]({url}&t={int(start)})' if start is not None else 'Source timestamp unresolved — review required'), f'Evidence: {", ".join(b.evidence_ids)}', '']
    lines += ['## Diagram requirements', *[f'- {d.id}: {d.purpose}; unresolved: {d.unresolved_details}' for d in plan.diagrams], '',
              '## Coverage review', audit.coverage_assessment, *[f'- {i.severity}: {i.description}' for i in audit.issues]]
    return '\n'.join(lines) + '\n'



def finalize(run, config, evidence, plan, audit, store, factory=None, demo=False):
    validate_plan(evidence, plan)
    normalize_audit(audit, plan, evidence.duration_seconds)
    validate_audit(evidence, plan, audit)
    for topic in uncovered_topics(evidence):
        audit.issues.append(AuditIssue(severity="blocking", description=f"Declared topic lacks evidence: {topic.title}",
                                       span=topic.span, block_ids=[]))
    for b in plan.blocks:
        for el in b.elements:
            if not el.body_markdown or not el.body_markdown.strip():
                audit.issues.append(AuditIssue(severity="warning", description=f"Missing authored notes in {b.id}/{el.id}",
                                               span=None, block_ids=[b.id]))
    audit.issues.extend(check_math(evidence, plan, run))
    assets = []
    if plan.diagrams:
        assets = store.stage("diagrams", DiagramAssets,
                             {"plan": plan.model_dump(mode="json"), "evidence": evidence.model_dump(mode="json"),
                              "model": config["model"]},
                             lambda c, _: DiagramAssets(assets=export_diagrams(plan, evidence, config["url"], run, c)),
                             factory=factory,
                             cache_if=lambda result: all(a["status"] != "pending_generation" for a in result.assets)).assets
        # A cached manifest is only useful if assets still exist. Regenerate missing files on next resume.
        for asset in assets:
            if asset.get("svg") and not (run/"diagrams"/asset["svg"]).exists():
                asset.update(status="pending_generation", svg=None, scene=None)
                (run/"checkpoints"/"diagrams.json").unlink(missing_ok=True)
    review = bool(audit.issues or evidence.unexamined_or_unclear or plan.uncertainties or
                  plan.excluded_evidence or any(e.uncertainty or not e.spans and e.modality!="imported" for e in evidence.evidence) or
                  any(d.unresolved_details for d in plan.diagrams) or assets)
    status = "demo" if demo else "needs_review" if review else "draft_ready_for_human_review"
    metrics = store.metrics()
    covered = {eid for b in plan.blocks for eid in b.evidence_ids}
    metrics.update(evidence_count=len(evidence.evidence), covered_evidence_count=len(covered),
                   excluded_evidence_count=len(plan.excluded_evidence), block_count=len(plan.blocks),
                   blocking_issues=sum(i.severity=="blocking" for i in audit.issues),
                   review_issues=len(audit.issues), missing_timestamps=sum(not e.spans and e.modality!="imported" for e in evidence.evidence),
                   pending_diagrams=sum(a["status"]=="pending_generation" for a in assets),
                   coverage_fraction=len(covered)/len(evidence.evidence))
    records = build_block_records(plan, run.name, config.get("notebook_id"), config.get("chapter_id"), config["model"])
    result = {"schema_version": SCHEMA_VERSION, "status": status, "source": config, "evidence": evidence.model_dump(mode="json"),
              "plan": plan.model_dump(mode="json"), "audit": audit.model_dump(mode="json"),
              "block_records": records, "diagram_assets": assets, "metrics": metrics}
    result = RunResult.model_validate(result).model_dump(mode="json", exclude_unset=True)
    for name in ("evidence", "plan", "audit"):
        save(run/f"{name}.json", result[name])
    save(run/"result.json", result)
    (run/"blocks.md").write_text(report(config["url"], evidence, plan, status, audit, config.get("citations")))
    store.set_status(status, execution_completed=True, metrics=metrics)
    return result
