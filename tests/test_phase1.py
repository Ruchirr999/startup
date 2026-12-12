import json
import math
from pathlib import Path
from collections import Counter
import pytest
from lecture_planner.models import LectureEvidence, BlockPlan, Audit, AuditIssue, RecoveryAudit
from lecture_planner.input_gate import Accessibility, InputAssessment
from lecture_planner.segmented import run_segmented, merge, locate_segment, windows, SegmentFailures
from lecture_planner.runtime import RunStore, SCHEMA_VERSION
from lecture_planner.block_records import build_block_records, propose_block_edit, apply_block_edit, EditRequest, EditContent
from lecture_planner.validation import validate_plan

ROOT = Path(__file__).parents[1]
URL = "https://www.youtube.com/watch?v=abcdefghijk"

def fixture():
    raw = json.loads((ROOT/"examples/demo.json").read_text())
    return LectureEvidence.model_validate(raw["evidence"]), BlockPlan.model_validate(raw["plan"])

def prefix_plan(p, prefix):
    p = p.model_copy(deep=True)
    for b in p.blocks:
        b.topic_ids = [f"{prefix}_{t}" for t in b.topic_ids]
        b.evidence_ids = [f"{prefix}_{e}" for e in b.evidence_ids]
        for el in b.elements:
            el.evidence_ids = [f"{prefix}_{e}" for e in el.evidence_ids]
    for d in p.diagrams:
        d.evidence_ids = [f"{prefix}_{e}" for e in d.evidence_ids]
    return p

def test_distinct_overlapping_observations_are_retained_even_if_same_title():
    e, p = fixture()
    e2 = e.model_copy(deep=True)
    e2.evidence[0].statement += " A unique second derivation."
    ev, plan = merge([(locate_segment(e, 0, 60, 120, "s1"), prefix_plan(p,"s1")),
                      (locate_segment(e2, 45, 105, 120, "s2"), prefix_plan(p,"s2"))])
    assert len(plan.blocks) == 2
    assert not plan.excluded_evidence
    assert {x for b in plan.blocks for x in b.evidence_ids} == {e.id for e in ev.evidence}
    validate_plan(ev, plan)

def test_nonfinite_duration_rejected():
    for duration in (math.nan, math.inf, -1):
        with pytest.raises(ValueError):
            list(windows(duration))

def test_checkpoint_validates_inputs_and_quarantines_corruption(tmp_path):
    store = RunStore(tmp_path, {"test": True})
    schema = InputAssessment
    calls = []
    def work(*args):
        calls.append(1)
        return InputAssessment(status="ready", reason="ok", observed_subject=None, audio_usable=True, visuals_usable=False)
    try:
        store.stage("input", schema, {"x":1}, work)
        store.stage("input", schema, {"x":1}, work)
        assert len(calls) == 1
        (tmp_path/"checkpoints/input.json").write_text("{corrupt")
        store.stage("input", schema, {"x":1}, work)
        store.stage("input", schema, {"x":2}, work)
        assert len(calls) == 3
        assert len(list(tmp_path.glob("checkpoints/input.invalid-*.json"))) == 2
        with pytest.raises(ValueError, match="Another process"):
            RunStore(tmp_path, {"test": True})
    finally:
        store.close()
    RunStore(tmp_path, {"test": True}).close()

class FakeProvider:
    model = "mock"
    def __init__(self, state):
        self.state = state
        self.usage = []
    def close(self):
        pass
    def generate(self, prompt, schema, url=None, raw_path=None, video_range=None):
        self.usage.append({"prompt_token_count": 2, "candidates_token_count": 3, "total_token_count": 5})
        self.state["calls"].append((schema.__name__, str(raw_path), video_range, prompt))
        if schema == InputAssessment:
            return InputAssessment(status="ready", reason="teaching observed", observed_subject="Physics",
                                   audio_usable=True, visuals_usable=True)
        if schema == LectureEvidence:
            if self.state.get("fail_once") and video_range[0] > 0 and "fix" not in str(raw_path):
                self.state["fail_once"] = False
                raise RuntimeError("mock network failure")
            e, _ = fixture()
            length = video_range[1]-video_range[0]
            e.duration_seconds = length
            for t in e.topics:
                t.span.end_seconds = length
            for ev in e.evidence:
                ev.spans[0].end_seconds = length
                ev.statement += f" Observed at {video_range[0]}s."
            return e
        if schema == BlockPlan:
            e = LectureEvidence.model_validate_json(prompt.split("EVIDENCE:\n")[-1])
            _, p = fixture()
            b = p.blocks[0]
            b.topic_ids = [t.id for t in e.topics]
            b.evidence_ids = [x.id for x in e.evidence]
            p.diagrams = []
            b.elements = [b.elements[0]]
            b.elements[0].evidence_ids = b.evidence_ids
            b.elements[0].body_markdown = "A complete source-grounded explanation."
            b.elements[0].diagram_id = None
            return p
        from lecture_planner.relevance import RelevanceReview
        if schema == RelevanceReview:
            data = json.loads(prompt.split("LECTURE DATA:\n")[-1])
            return RelevanceReview(decisions=[{"block_id": b["block_id"], "disposition": "keep",
                                               "reason": "Relevant mock content"} for b in data["blocks"]])
        if schema == Audit:
            if self.state.get("recover") and "s1.audit" in str(raw_path):
                return Audit(issues=[AuditIssue(severity="blocking", description="A missing step", span=None, block_ids=[]),
                                     AuditIssue(severity="warning", description="Ambiguous units", span=None, block_ids=[])],
                             coverage_assessment="Some omissions")
            return Audit(issues=[], coverage_assessment="No issues in mock source")
        if schema == RecoveryAudit:
            decisions = [{"issue_id":"s1-i1","disposition":"resolved","reason":"Added step verified"},
                         {"issue_id":"s1-i2","disposition":"unresolved","reason":"Units still ambiguous"}] if "s1.reaudit" in str(raw_path) else []
            assert "MERGED SOURCE AND PLAN" in prompt
            return RecoveryAudit(decisions=decisions, audit=Audit(issues=[], coverage_assessment="Rechecked mock source"))
        raise AssertionError(schema)

def run_fake(tmp_path, monkeypatch, state, duration=120, **kwargs):
    import lecture_planner.segmented as seg
    monkeypatch.setattr(seg,"preflight_youtube",lambda _: Accessibility(status="accessible",reason="metadata",title="mock"))
    return run_segmented(URL,duration,model="mock",output=tmp_path,segment_seconds=60,overlap=15,
                         workers=2,factory=lambda:FakeProvider(state),**kwargs)

def test_parallel_failure_and_resume_reuses_completed_stages(tmp_path, monkeypatch):
    state = {"calls": [], "fail_once": True}
    with pytest.raises(SegmentFailures):
        run_fake(tmp_path,monkeypatch,state)
    run = next(tmp_path.iterdir())
    manifest = json.loads((run/"manifest.json").read_text())
    assert manifest["status"] == "failed"
    assert manifest["stages"]["s1.extract"]["status"] == "completed"
    assert manifest["stages"]["s2.extract"]["status"] == "failed"
    first = len([x for x in state["calls"] if "s1.extract" in x[1]])
    assert run_fake(tmp_path,monkeypatch,state,resume=run)==0
    assert len([x for x in state["calls"] if "s1.extract" in x[1]])==first
    result=json.loads((run/"result.json").read_text())
    manifest=json.loads((run/"manifest.json").read_text())
    assert manifest["execution_completed"]
    assert result["schema_version"]==SCHEMA_VERSION
    assert result["metrics"]["total_tokens"]==5*len(state["calls"])
    assert result["metrics"]["coverage_fraction"]==1

def test_reaudit_explicitly_resolves_or_preserves_prior_issues(tmp_path,monkeypatch):
    state={"calls":[],"recover":True}
    assert run_fake(tmp_path,monkeypatch,state)==0
    run=next(tmp_path.iterdir())
    result=json.loads((run/"result.json").read_text())
    issues=result["audit"]["issues"]
    assert not any("missing step" in i["description"] for i in issues)
    assert any("Ambiguous units" in i["description"] and "unresolved" in i["description"] for i in issues)
    assert any(e["id"].startswith("fix1_") for e in result["evidence"]["evidence"])
    assert result["status"]=="needs_review"
    assert (run/"audit.before-recovery.json").exists()

def test_short_long_same_result_contract(tmp_path,monkeypatch):
    a=tmp_path/"short"; b=tmp_path/"long"
    assert run_fake(a,monkeypatch,{"calls":[]},duration=60)==0
    assert run_fake(b,monkeypatch,{"calls":[]},duration=120)==0
    short=json.loads((next(a.iterdir())/"result.json").read_text())
    long=json.loads((next(b.iterdir())/"result.json").read_text())
    assert set(short)==set(long)
    assert short["schema_version"]==long["schema_version"]
    assert set(short["block_records"][0])==set(long["block_records"][0])

def test_prompt_edit_keeps_identity_history_layout_and_source():
    e,p=fixture()
    rec=build_block_records(p,"run-a","nb","ch")[0]
    result={"plan":p.model_dump(mode="json"),"evidence":e.model_dump(mode="json"),
            "block_records":[rec],"status":"draft_ready_for_human_review","audit":{"issues":[],"coverage_assessment":"checked"}}
    class EditClient:
        model="mock"
        def generate(self,*a,**kw):
            return EditContent(title="Simpler explanation", learning_objective=p.blocks[0].learning_objective,
                               elements=p.blocks[0].elements)
    req=EditRequest(block_id=rec["block_id"],expected_revision=1,prompt="Explain it simply")
    proposal=propose_block_edit(result,req,EditClient())
    assert rec["revision"]==1
    updated=apply_block_edit(result,proposal)
    new=updated["block_records"][0]
    assert new["revision"]==2
    assert new["revisions"][0]==rec["revisions"][0]
    assert new["block_id"]==rec["block_id"] and new["canvas_bounds"]==rec["canvas_bounds"]
    assert updated["evidence"]==result["evidence"]
    assert updated["status"]=="needs_review"
    with pytest.raises(ValueError,match="Stale revision"):
        apply_block_edit(updated,proposal)
    forged=proposal.model_copy(deep=True)
    forged.revision.content.evidence_ids=["invented"]
    with pytest.raises(ValueError):
        apply_block_edit(result,forged)

def test_45_minute_mock_pipeline_never_sends_full_video(tmp_path,monkeypatch):
    import lecture_planner.segmented as seg
    monkeypatch.setattr(seg,"preflight_youtube",lambda _: Accessibility(status="accessible",reason="metadata",title="mock"))
    state={"calls":[]}
    assert run_segmented(URL,2700,model="mock",output=tmp_path,workers=3,
                         factory=lambda:FakeProvider(state))==0
    run=next(tmp_path.iterdir())
    result=json.loads((run/"result.json").read_text())
    manifest=json.loads((run/"manifest.json").read_text())
    assert manifest["execution_completed"] and len(manifest["segments"])>=8
    assert all(r[2][1]-r[2][0]<=375 for r in state["calls"] if r[2] is not None)
    assert result["metrics"]["coverage_fraction"]==1
    assert result["metrics"]["wall_seconds"]>=0
    assert result["metrics"]["provider_requests"]==len(state["calls"])

def test_media_availability_is_not_educational_readiness(tmp_path,monkeypatch):
    import lecture_planner.segmented as seg
    monkeypatch.setattr(seg,"preflight_youtube",lambda _: Accessibility(status="accessible",reason="metadata",title="mock"))
    class NotEducational(FakeProvider):
        def generate(self,prompt,schema,*a,**kw):
            assert schema==InputAssessment, "noneducational media must not start extraction"
            self.usage.append({})
            return InputAssessment(status="not_educational",reason="music",observed_subject=None,
                                   audio_usable=True,visuals_usable=True)
    from lecture_planner.input_gate import InputRejected
    with pytest.raises(InputRejected):
        run_segmented(URL,200,model="mock",output=tmp_path,
                      factory=lambda:NotEducational({"calls":[]}))
    run=next(tmp_path.iterdir())
    m=json.loads((run/"manifest.json").read_text())
    assert m["status"]=="not_educational"
    assert not m["execution_completed"] and not (run/"result.json").exists()

def test_checkpoint_semantically_valid_tampering_is_detected(tmp_path):
    store=RunStore(tmp_path,{"test":True})
    a=Accessibility(status="accessible",reason="original",title=None)
    calls=[]
    def work(*args):
        calls.append(1)
        return a
    try:
        store.stage("availability",Accessibility,{},work)
        p=tmp_path/"checkpoints/availability.json"
        cached=json.loads(p.read_text())
        cached["result"]["reason"]="tampered"
        p.write_text(json.dumps(cached))
        assert store.stage("availability",Accessibility,{},work).reason=="original"
        assert len(calls)==2
    finally:
        store.close()

def test_provider_structured_schema_retry_and_daily_quota(monkeypatch):
    from types import SimpleNamespace
    from google.genai import types
    from lecture_planner.provider import Gemini
    import lecture_planner.provider as mod
    monkeypatch.setattr(mod.time,"sleep",lambda _:None)
    valid=Accessibility(status="accessible",reason="metadata",title=None)
    calls=[]
    def generate_content(**kwargs):
        calls.append(1)
        text='{"status": "bad"}' if len(calls)==1 else valid.model_dump_json()
        return SimpleNamespace(candidates=[SimpleNamespace(finish_reason=types.FinishReason.STOP)],
                               text=text,usage_metadata=None)
    client=Gemini.__new__(Gemini);client.model="mock";client.usage=[]
    client.client=SimpleNamespace(models=SimpleNamespace(generate_content=generate_content))
    assert client.generate("test",Accessibility)==valid
    assert client.request_count==2
    def quota(**kwargs):
        err=RuntimeError("quota");err.code=429;err.message="Requests per day exceeded"
        raise err
    client.client=SimpleNamespace(models=SimpleNamespace(generate_content=quota))
    with pytest.raises(RuntimeError):
        client.generate("test",Accessibility)
    assert client.request_count==3

def test_real_katex_when_installed(tmp_path):
    from lecture_planner.math_quality import check_math
    import shutil
    if not shutil.which("node") or not (ROOT/"math_renderer/node_modules/katex").exists():
        pytest.skip("Install locked KaTeX dependency to exercise actual renderer")
    e,p=fixture()
    assert not check_math(e,p,tmp_path)
    output=json.loads((tmp_path/"math-validation.json").read_text())
    assert all(x["status"]=="renderable" for x in output["formulas"])
    p.blocks[0].elements[0].latex=r"\href{https://example.com}{click}"
    issues=check_math(e,p,tmp_path)
    assert any("invalid" in i.description for i in issues)


def test_quota_stops_queued_segments():
    from lecture_planner.segmented import parallel_ordered
    from lecture_planner.provider import quota_delay
    from lecture_planner.sources import explain
    calls = []

    def fail(item):
        calls.append(item)
        error = RuntimeError("Gemini daily quota reached (429).")
        error.code = 429
        raise error

    with pytest.raises(RuntimeError) as caught:
        parallel_ordered([1, 2, 3], fail, 1)
    assert calls == [1]
    assert "Daily" in explain(RuntimeError("Error: " + str(caught.value)))
    assert quota_delay("Please retry in 46.5s", 1) == 47.5
    assert quota_delay('{"retryDelay":"180s"}', 1) > 120


def test_relevance_excludes_only_incidental_block():
    from lecture_planner.models import Topic, Evidence, NoteBlock, ContentElement
    from lecture_planner.relevance import RelevanceReview, apply_review, validate_review
    evidence, plan = fixture()
    evidence.topics.append(Topic(id="aside", title="Philosophy of science", span=None))
    evidence.evidence.append(Evidence(id="aside_e", topic_id="aside", kind="comparison",
        statement="Discovery comes from intuition; invention formalizes it.", modality="audio",
        spans=[], concepts=[], latex=None, symbols=[], uncertainty=None))
    plan.blocks.append(NoteBlock(id="aside_b", order=2, title="Philosophical perspectives",
        learning_objective="Compare discovery and invention", topic_ids=["aside"], evidence_ids=["aside_e"],
        prerequisite_block_ids=[], elements=[ContentElement(id="aside_el", kind="comparison",
        objective="Compare discovery and invention", key_points=["Discovery relies on intuition"],
        evidence_ids=["aside_e"], diagram_id=None)]))
    original = plan.model_dump()
    audit = Audit(issues=[], coverage_assessment="Checked source")
    review = RelevanceReview(decisions=[
        {"block_id": plan.blocks[0].id, "disposition": "exclude", "reason": "Incorrectly judged unrelated"},
        {"block_id": "aside_b", "disposition": "exclude", "reason": "Unrelated to circuit theory"}])
    filtered, checked, log = apply_review(evidence, plan, audit, review)
    assert plan.model_dump() == original
    assert log["removed_block_ids"] == ["aside_b"]
    assert plan.blocks[0].id in log["safeguards"]
    assert len(filtered.blocks) == 1
    assert filtered.excluded_evidence[-1].evidence_id == "aside_e"
    assert evidence.evidence[-1].id == "aside_e"
    validate_plan(evidence, filtered)
    assert "Relevance review excluded 1" in checked.coverage_assessment
    with pytest.raises(ValueError, match="every current block exactly once"):
        validate_review(RelevanceReview(decisions=review.decisions[:1]), plan)


def test_relevance_checkpoint_is_text_only_and_reused(tmp_path, monkeypatch):
    state = {"calls": []}
    run_fake(tmp_path, monkeypatch, state, duration=60)
    run = next(tmp_path.iterdir())
    reviews = [call for call in state["calls"] if call[0] == "RelevanceReview"]
    assert len(reviews) == 1 and reviews[0][2] is None
    assert (run/"relevance.json").exists()
    assert (run/"plan.before-relevance.json").exists()
    run_fake(tmp_path, monkeypatch, state, duration=60, resume=run)
    assert len([call for call in state["calls"] if call[0] == "RelevanceReview"]) == 1
