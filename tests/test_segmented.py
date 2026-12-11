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
