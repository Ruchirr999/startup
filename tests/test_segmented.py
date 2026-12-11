from lecture_planner.segmented import windows,locate_segment,merge,normalize_audit
from lecture_planner.models import LectureEvidence,BlockPlan,Audit,AuditIssue
from pathlib import Path
import json
import pytest

def fixture():
    x=json.loads((Path(__file__).parents[1]/'examples/demo.json').read_text())
    return LectureEvidence.model_validate(x['evidence']),BlockPlan.model_validate(x['plan'])

def test_windows_cover_end_and_overlap():
    w=list(windows(2439))
    assert w[0][0]==0 and w[-1][1]==2439
    assert all(b[0]==a[1]-15 for a,b in zip(w,w[1:]))
    with pytest.raises(ValueError):list(windows(100,30,30))

def test_offsets_ids_and_uncertain_timestamps():
    e,_=fixture();r=locate_segment(e,300,360,1000,'s2')
    assert r.evidence[0].spans[0].start_seconds==300
    assert r.evidence[0].spans[0].end_seconds==360
    assert r.evidence[0].topic_id=='s2_t1'
    r=locate_segment(e,300,330,1000,'s2')
    assert r.evidence[0].spans==[] and r.evidence[0].uncertainty

def test_merge_namespaces_and_preserves_coverage():
    e,p=fixture();a,b=merge([(e,p)])
    assert b.blocks[0].id=='g1_b1'
    assert b.blocks[0].elements[1].diagram_id=='g1_d1'
    assert b.diagrams[0].id=='g1_d1'

def test_audit_element_reference_mapping():
    e,p=fixture();a=Audit(issues=[AuditIssue(severity='blocking',description='missing',span=None,block_ids=['c1','unknown'])],coverage_assessment='review')
    a=normalize_audit(a,p,60)
    assert a.issues[0].block_ids==['b1']
    assert 'unknown' in a.issues[0].description


def test_merge_deduplicates_overlapping_boundary_blocks():
    from lecture_planner.validation import validate_plan
    e1, p1 = fixture()
    e2, p2 = fixture()
    e1_loc = locate_segment(e1, 0, 60, 120, 's1')
    e2_loc = locate_segment(e2, 45, 105, 120, 's2')
    for p, pfx in ((p1, 's1'), (p2, 's2')):
        for b in p.blocks:
            b.topic_ids = [f'{pfx}_{t}' for t in b.topic_ids]
            b.evidence_ids = [f'{pfx}_{eid}' for eid in b.evidence_ids]
            for el in b.elements:
                el.evidence_ids = [f'{pfx}_{eid}' for eid in el.evidence_ids]
        for d in p.diagrams:
            d.evidence_ids = [f'{pfx}_{eid}' for eid in d.evidence_ids]
    ev, plan = merge([(e1_loc, p1), (e2_loc, p2)])
    assert len(plan.blocks) == 1
    assert len(plan.diagrams) == 1
    assert len(plan.excluded_evidence) == 1
    assert 'Duplicate boundary coverage' in plan.excluded_evidence[0].reason
    validate_plan(ev, plan)


def test_locate_audit_offsets_and_maps_elements():
    from lecture_planner.segmented import locate_audit
    from lecture_planner.models import Span
    a = Audit(
        issues=[AuditIssue(severity='warning', description='check', span=Span(start_seconds=10, end_seconds=20), block_ids=['c1'])],
        coverage_assessment='ok',
    )
    out = locate_audit(a, 300, 660, 1000, 'g2', {'c1': 'b1'})
    assert out.issues[0].block_ids == ['g2_b1']
    assert out.issues[0].span.start_seconds == 310
    assert out.issues[0].span.end_seconds == 320


def test_build_block_records_includes_canvas_and_notebook_metadata():
    from lecture_planner.validation import build_block_records
    _, p = fixture()
    recs = build_block_records(p, '00000000-0000-0000-0000-000000000001', notebook_id='nb1', chapter_id='ch2')
    assert len(recs) == 1
    assert recs[0]['notebook_id'] == 'nb1'
    assert recs[0]['chapter_id'] == 'ch2'
    assert recs[0]['edit_source'] == 'ai_generated'
    assert recs[0]['canvas_bounds'] == {'x': 0, 'y': 0, 'width': 640, 'height': 280}
