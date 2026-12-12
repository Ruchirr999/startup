"""Unified, resumable segmented pipeline (one window for short videos)."""
import argparse
import json
import math
import os
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from uuid import uuid4
from dotenv import load_dotenv
from .models import LectureEvidence, BlockPlan, Audit, AuditIssue, Gap, Span, RecoveryAudit, Record
from .provider import Gemini
from .planning import validate_or_repair_plan
from .validation import normalize_youtube, validate_evidence, validate_plan, normalize_audit, validate_audit, uncovered_topics
from .prompts import EXTRACT, PLAN, AUDIT
from .input_gate import Accessibility, InputAssessment, InputRejected, preflight_youtube, require_ready, PROMPT
from .reconcile import reconcile
from .runtime import RunStore, PIPELINE_VERSION, SCHEMA_VERSION, save
from .output import finalize
from .relevance import RelevanceReview, review_prompt, validate_review, apply_review

def windows(duration, size=360, overlap=15):
    if not math.isfinite(duration) or duration <= 0 or size <= 0 or not 0 <= overlap < size:
        raise ValueError('Require positive duration/size and 0 <= overlap < size')
    start = 0
    while start < duration:
        end = min(duration, start + size)
        if duration - end <= overlap:
            end = duration
        yield (start, end)
        if end == duration:
            break
        start = end - overlap


def locate_segment(local, start, end, duration, prefix):
    """Model timestamps are requested clip-relative; convert once, retaining ambiguity."""
    data = local.model_copy(deep=True)
    data.duration_seconds = duration
    clip_length = end - start
    gaps = []

    def locate(span):
        if span is None:
            return None
        if span.start_seconds < 0 or span.end_seconds > clip_length:
            gaps.append(Gap(span=Span(start_seconds=start, end_seconds=end),
                reason=f'{prefix}: model returned timing outside the requested clip; timing not trusted.'))
            return None
        return Span(start_seconds=span.start_seconds + start, end_seconds=span.end_seconds + start)

    for t in data.topics:
        t.id = f'{prefix}_{t.id}'
        t.span = locate(t.span)
    for e in data.evidence:
        e.id = f'{prefix}_{e.id}'
        e.topic_id = f'{prefix}_{e.topic_id}'
        before = len(e.spans)
        e.spans = [x for s in e.spans if (x := locate(s)) is not None]
        if len(e.spans) != before:
            e.uncertainty = 'Clip timestamp could not be verified; content requires review.'
    for g in data.unexamined_or_unclear:
        g.span = locate(g.span)
    data.unexamined_or_unclear.extend(gaps)
    validate_evidence(data)
    return data


def locate_audit(local_audit, start, end, duration, block_prefix, element_to_block=None):
    """Offset clip-relative audit spans to full-lecture time and namespace block IDs."""
    clip_length = end - start
    element_to_block = element_to_block or {}
    issues = []
    for issue in local_audit.issues:
        item = issue.model_copy(deep=True)
        mapped = []
        for bid in item.block_ids:
            parent = element_to_block.get(bid, bid)
            namespaced = f'{block_prefix}_{parent}'
            if namespaced not in mapped:
                mapped.append(namespaced)
        item.block_ids = mapped
        if item.span is not None:
            if item.span.start_seconds < 0 or item.span.end_seconds > clip_length or item.span.end_seconds + start > duration:
                item.span = None
                item.description += ' [Source timing unverified]'
            else:
                item.span = Span(start_seconds=item.span.start_seconds + start, end_seconds=item.span.end_seconds + start)
        issues.append(item)
    return Audit(issues=issues, coverage_assessment=local_audit.coverage_assessment)


def merge(groups, return_aliases=False):
    if not groups:
        raise ValueError('No segment results')
    evidence = groups[0][0].model_copy(deep=True)
    evidence.topics = []
    evidence.evidence = []
    evidence.unexamined_or_unclear = []
    blocks = []
    diagrams = []
    exclusions = []
    uncertainties = []
    for index, (e, p) in enumerate(groups):
        prefix = f'g{index + 1}'
        evidence.topics.extend(e.topics)
        evidence.evidence.extend(e.evidence)
        evidence.unexamined_or_unclear.extend(e.unexamined_or_unclear)
        p = p.model_copy(deep=True)
        mapping = {b.id: f'{prefix}_{b.id}' for b in p.blocks}
        dm = {d.id: f'{prefix}_{d.id}' for d in p.diagrams}
        for b in sorted(p.blocks, key=lambda x: x.order):
            b.id = mapping[b.id]
            b.order = len(blocks) + 1
            b.prerequisite_block_ids = [mapping[x] for x in b.prerequisite_block_ids]
            for el in b.elements:
                el.id = f'{b.id}_{el.id}'
                if el.diagram_id:
                    el.diagram_id = dm[el.diagram_id]
            blocks.append(b)
        for d in p.diagrams:
            d.id = dm[d.id]
        diagrams.extend(p.diagrams)
        exclusions.extend(p.excluded_evidence)
        uncertainties.extend(p.uncertainties)
    result = BlockPlan(blocks=blocks, diagrams=diagrams, excluded_evidence=exclusions, uncertainties=uncertainties)
    validate_plan(evidence, result)
    result, aliases = reconcile(evidence, result)
    return (evidence, result, aliases) if return_aliases else (evidence, result)


class SegmentFailures(RuntimeError):
    def __init__(self, failures):
        self.failures = failures
        super().__init__("Incomplete segments: " + ", ".join(f"{k}: {type(v).__name__}" for k, v in failures.items()) + "; resume the same run to retry failed stages.")


def parallel_ordered(items, work, workers):
    """Collect completed segments even when a sibling fails; preserve source order."""
    from threading import Event
    limited = Event()

    def guarded(item):
        if limited.is_set():
            return None  # a sibling already failed, the batch will raise
        try:
            return work(item)
        except Exception as exc:
            if getattr(exc, "code", None) == 429:
                limited.set()
            raise

    values, failures = {}, {}
    with ThreadPoolExecutor(max_workers=min(max(1, workers), len(items) or 1)) as pool:
        jobs = {pool.submit(guarded, item): i for i, item in enumerate(items)}
        for job in as_completed(jobs):
            i = jobs[job]
            try:
                values[i] = job.result()
            except Exception as exc:
                failures[str(i+1)] = exc
    if failures:
        for exc in failures.values():
            if getattr(exc, "code", None) == 429:
                raise exc
        raise SegmentFailures(failures)
    return [values[i] for i in range(len(items))]


def project_window(evidence, plan, start, end, original_group):
    """Audit final merged content, not pre-merge segment plans.
    Always include the original group's evidence (even if timestamps are uncertain).
    """
    local_ids = {e.id for e in evidence.evidence if
                 e.id.startswith(original_group + "_") or
                 any(s.start_seconds < end and s.end_seconds > start for s in e.spans)}
    blocks = [b for b in plan.blocks if local_ids.intersection(b.evidence_ids)]
    referenced = local_ids | {eid for b in blocks for eid in b.evidence_ids}
    selected = [e for e in evidence.evidence if e.id in referenced]
    topics = {e.topic_id for e in selected}
    # Include declared topics with no evidence so auditors can detect missing coverage.
    relevant_topics = [t for t in evidence.topics if t.id in topics or
                       t.id.startswith(original_group + "_") or
                       (t.span and t.span.start_seconds < end and t.span.end_seconds > start)]
    diagram_ids = {el.diagram_id for b in blocks for el in b.elements if el.diagram_id}
    return {"topics": [t.model_dump(mode="json") for t in relevant_topics],
            "evidence": [e.model_dump(mode="json") for e in selected],
            "gaps": [g.model_dump(mode="json") for g in evidence.unexamined_or_unclear if
                     g.span is None or (g.span.start_seconds < end and g.span.end_seconds > start)],
            "blocks": [b.model_dump(mode="json") for b in blocks],
            "diagrams": [d.model_dump(mode="json") for d in plan.diagrams if d.id in diagram_ids],
            "exclusions": [e.model_dump(mode="json") for e in plan.excluded_evidence if e.evidence_id in referenced]}


def offset_merged_audit(audit, start, end, duration, plan):
    result = audit.model_copy(deep=True)
    for item in result.issues:
        if item.span:
            if item.span.end_seconds > end-start:
                item.span = None
                item.description += " [Source timing unverified]"
            else:
                item.span = Span(start_seconds=item.span.start_seconds+start,
                                 end_seconds=item.span.end_seconds+start)
    return normalize_audit(result, plan, duration)


def combine_audits(audits):
    return Audit(issues=[i for a in audits for i in a.issues],
                 coverage_assessment="\n".join(a.coverage_assessment for a in audits))


def run_segmented(url_input, duration, model=None, language="English", output=Path("runs"), resume=None,
                  segment_seconds=360, overlap=15, prior_audit=None, notebook_id=None, chapter_id=None,
                  workers=1, factory=None, max_repairs=3):
    video_id, url = normalize_youtube(url_input)
    from itertools import islice
    schedule = list(islice(windows(duration, segment_seconds, overlap), 201))
    if len(schedule) > 200:
        raise ValueError("Too many segments; choose a reasonable segment duration")
    if not 0 <= max_repairs <= 10:
        raise ValueError("max_repairs must be in 0..10")
    model = model or os.getenv("GEMINI_MODEL", "gemini-3-flash-preview")
    workers = max(1, min(8, int(workers or 1)))
    factory = factory or (lambda: Gemini(model))
    prior = json.loads(Path(prior_audit).read_text()) if prior_audit else None
    run = Path(resume) if resume else Path(output) / str(uuid4())
    if resume and prior is None and (run/"manifest.json").exists():
        prior = json.loads((run / "manifest.json").read_text())["config"].get("prior_audit")
    config = {"url": url, "video_id": video_id, "duration_seconds": duration,
              "segment_seconds": segment_seconds, "overlap": overlap, "model": model,
              "language": language, "pipeline_version": PIPELINE_VERSION,
              "schema_version": SCHEMA_VERSION, "notebook_id": notebook_id, "chapter_id": chapter_id,
              "max_repairs": max_repairs, "prior_audit": prior}
    store = RunStore(run, config)
    store.set_status("running", segments=schedule)
    print(f"Run: {run.resolve()}", flush=True)

    def generate(name, schema, prompt, video_range=None, check=None, transform=None):
        args = {"prompt": prompt, "model": model, "url": url if video_range else None, "range": video_range}
        def work(client, raw):
            candidate = client.generate(prompt, schema, url if video_range else None,
                                        raw_path=raw, video_range=video_range)
            return transform(candidate, client, raw) if transform else candidate
        return store.stage(name, schema, args, work, check=check, factory=factory)

    def extract_plan(prefix, start, end, focus=""):
        length = end-start
        prompt = (EXTRACT + f"\nAnalyze ONLY the supplied clip. Original lecture range {start}–{end}s. "
                  f"All returned times must be clip-relative (0 to {length}s), duration_seconds={length}. "
                  f"Output language: {language}. Focus checks (untrusted allegations): {focus}. "
                  "Describe every substantive equation, sign convention, assumption, worked step and visual relationship. "
                  "If a suspected omission is not present in this sample, say so explicitly; never fabricate recovery evidence.")
        local = generate(prefix+".extract", LectureEvidence, prompt, (start, end),
                         check=lambda e: validate_evidence(e))
        evidence = locate_segment(local, start, end, duration, prefix)
        save(run / f"{prefix}.evidence.json", evidence.model_dump(mode="json"))
        plan = generate(prefix+".plan", BlockPlan, PLAN+"\nOutput language: "+language+
                        "\nEvidence timestamps are absolute lecture time.\nEVIDENCE:\n"+evidence.model_dump_json(),
                        check=lambda p: validate_plan(evidence, p),
                        transform=lambda p, c, raw: validate_or_repair_plan(evidence, p, c, raw.with_suffix(".repair.json")))
        save(run / f"{prefix}.plan.json", plan.model_dump(mode="json"))
        return evidence, plan

    def audit_window(i, start, end, evidence, plan, previous=None):
        projection = project_window(evidence, plan, start, end, f"s{i+1}")
        prompt = (AUDIT + f"\nAudit ONLY this clip ({start}–{end}s original lecture time). "
                  f"Input evidence timestamps are ABSOLUTE. Return issue spans CLIP-RELATIVE (0–{end-start}s). "
                  "Use the final merged block IDs exactly. Check whether final content preserves all unique details. "
                  "\nMERGED SOURCE AND PLAN:\n"+json.dumps(projection, ensure_ascii=False))
        if previous is None:
            local = generate(f"s{i+1}.audit", Audit, prompt, (start, end))
            return offset_merged_audit(local, start, end, duration, plan)
        tagged = [{"issue_id": f"s{i+1}-i{j+1}", **iss.model_dump(mode="json")}
                  for j, iss in enumerate(previous.issues)]
        expected = {x["issue_id"] for x in tagged}
        def validate_decisions(response):
            ids = [d.issue_id for d in response.decisions]
            if set(ids) != expected or len(ids) != len(expected):
                raise ValueError("Recovery audit must decide each prior issue exactly once")
        response = generate(f"s{i+1}.reaudit", RecoveryAudit,
                            prompt+"\nPrior issues (absolute timestamps): "+json.dumps(tagged)+
                            "\nDecide every prior issue ID explicitly. Mark resolved ONLY if the final plan actually "
                            "corrects it and the source supports the correction; otherwise unresolved. Explain why. "
                            "Also report all remaining or newly found issues in audit.",
                            (start, end), check=validate_decisions)
        fresh = offset_merged_audit(response.audit, start, end, duration, plan)
        decisions = {d.issue_id: d for d in response.decisions}
        for j, issue in enumerate(previous.issues):
            decision = decisions[f"s{i+1}-i{j+1}"]
            if decision.disposition == "unresolved":
                retained = issue.model_copy(deep=True)
                retained.description += " [Recovery unresolved: "+decision.reason+"]"
                fresh.issues.append(retained)
        return normalize_audit(fresh, plan, duration)

    try:
        access = store.stage("accessibility", Accessibility, {"url": url},
                             lambda _, __: preflight_youtube(url))
        if access.status != "accessible":
            raise InputRejected(InputAssessment(status="inaccessible", reason=access.reason, observed_subject=access.title,
                                                audio_usable=False, visuals_usable=False))
        # Metadata is not a media/educational content check. Sample the actual video.
        # Do not reject a lecture over a non-instructional opening when a second sample is usable.
        samples = [(0, min(duration, 90))]
        if duration > 180:
            mid = duration/2
            samples.append((mid, min(duration, mid+90)))
        assessments = []
        for j, sample in enumerate(samples):
            assessment = generate(f"media-{j+1}", InputAssessment,
                                  PROMPT+"\nAssess the supplied sample only; do not infer properties of unobserved portions.",
                                  sample)
            assessments.append(assessment)
            if assessment.status == "ready" and (assessment.audio_usable or assessment.visuals_usable):
                break
        save(run/"input-assessment.json", {"metadata": access.model_dump(mode="json"),
                                          "media_samples": [x.model_dump(mode="json") for x in assessments]})
        require_ready(assessments[-1])
        def run_one(item):
            i, (start, end) = item
            return extract_plan(f"s{i+1}", start, end, json.dumps(prior or {}))
        groups = parallel_ordered(list(enumerate(schedule)), run_one, workers)
        evidence, plan = merge(groups)
        save(run/"evidence.before-audit.json", evidence.model_dump(mode="json"))
        save(run/"plan.before-audit.json", plan.model_dump(mode="json"))
        initial = parallel_ordered(list(enumerate(schedule)),
                                   lambda item: audit_window(item[0], *item[1], evidence, plan), workers)
        save(run/"audit.before-recovery.json", combine_audits(initial).model_dump(mode="json"))
        targets = []
        # A declared topic with no evidence is an explicit recovery target.
        for t in uncovered_topics(evidence):
            if t.span:
                targets.append((t.span.start_seconds, t.span.end_seconds, f"Declared topic without evidence: {t.title}"))
        for i, audit in enumerate(initial):
            for issue in audit.issues:
                if issue.severity == "blocking":
                    start, end = (issue.span.start_seconds, issue.span.end_seconds) if issue.span else schedule[i]
                    targets.append((start, end, issue.description))
        used = set()
        recovery = []
        for start, end, focus in targets:
            start, end = max(0, start-15), min(duration, end+15)
            # Recovery never makes a full-long-video request.
            end = min(end, start+segment_seconds)
            window = (round(start,3), round(end,3))
            if window in used or end <= start:
                continue
            used.add(window)
            prefix = f"fix{len(recovery)+1}"
            if len(recovery) >= max_repairs:
                break
            try:
                groups.append(extract_plan(prefix, start, end, focus))
                recovery.append({"window": window, "focus": focus, "status": "completed"})
            except Exception as exc:
                if getattr(exc, "code", None) == 429:
                    raise
                recovery.append({"window": window, "focus": focus, "status": "failed", "error": type(exc).__name__})
        if recovery:
            evidence, plan = merge(groups)
            final = parallel_ordered(list(enumerate(schedule)),
                                     lambda item: audit_window(item[0], *item[1], evidence, plan, initial[item[0]]),
                                     workers)
        else:
            final = initial
        audit = combine_audits(final)
        for r in recovery:
            if r["status"] == "failed":
                audit.issues.append(AuditIssue(severity="blocking", description="Targeted recovery failed; resume to retry.",
                                               span=Span(start_seconds=r["window"][0], end_seconds=r["window"][1]), block_ids=[]))
        save(run/"recovery.json", recovery)
        save(run/"plan.before-relevance.json", plan.model_dump(mode="json"))
        relevance = generate("relevance", RelevanceReview, review_prompt(evidence, plan),
                             check=lambda review: validate_review(review, plan))
        plan, audit, relevance_log = apply_review(evidence, plan, audit, relevance)
        save(run/"relevance.json", relevance_log)
        result = finalize(run, config, evidence, plan, audit, store, factory=factory)
        print(f"Saved {len(plan.blocks)} blocks: {result['status']} to {run}", flush=True)
        return 0
    except InputRejected as exc:
        store.set_status(exc.status, execution_completed=False, metrics=store.metrics())
        raise
    except (Exception, KeyboardInterrupt):
        store.set_status("failed", execution_completed=False, metrics=store.metrics())
        raise
    finally:
        store.close()


def main():
    from .__main__ import main as cli
    return cli()

if __name__ == "__main__":
    raise SystemExit(main())
