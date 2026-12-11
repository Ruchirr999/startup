import json
from pathlib import Path
from xml.etree import ElementTree as ET
import pytest
from lecture_planner.models import BlockPlan,LectureEvidence
from lecture_planner.diagram_scene import DiagramScene
from lecture_planner.diagrams import render_scene,export_diagrams

def fixture():
    x=json.loads((Path(__file__).parents[1]/'examples/demo.json').read_text())
    return LectureEvidence.model_validate(x['evidence']),BlockPlan.model_validate(x['plan'])

def scene():
    return DiagramScene(diagram_id='d1',width=700,height=500,notes=[],primitives=[
        {'id':'shape1','kind':'ellipse','x':241,'y':183,'width':150,'height':90,'element_id':'r'},
        {'id':'label1','kind':'text','x':241,'y':183,'text':'<script>test</script>'}])

class Client:
    model='mock-model'
    def __init__(self):self.calls=[];self.usage=[]
    def generate(self,*args,**kwargs):
        self.calls.append((args,kwargs));return scene()

def test_model_geometry_rendered_and_labels_escaped():
    svg=render_scene(scene().model_dump());ET.fromstring(svg)
    assert 'cx="241.0"' in svg and 'cy="183.0"' in svg
    assert '<script>' not in svg and '&lt;script&gt;' in svg

def test_generation_uses_evidence_and_caches(tmp_path):
    e,p=fixture();c=Client();a=export_diagrams(p,e,'',tmp_path,c)[0]
    assert a['block_ids']==['b1'] and a['status']=='generated_needs_review'
    assert e.evidence[0].statement in c.calls[0][0][0]
    assert 'template' not in a
    svg=(tmp_path/'diagrams'/a['svg']).read_text();assert '241.0' in svg
    export_diagrams(p,e,'',tmp_path,c);assert len(c.calls)==1
    p.diagrams[0].purpose='New purpose'
    export_diagrams(p,e,'',tmp_path,c);assert len(c.calls)==2

def test_no_model_never_falls_back_to_template(tmp_path):
    e,p=fixture();p.diagrams[0].purpose='T-network physical implementation'
    a=export_diagrams(p,e,'',tmp_path)[0]
    assert a['status']=='pending_generation' and a['svg'] is None
    assert not list(tmp_path.rglob('*.svg'))

def test_quota_failure_keeps_pending_state(tmp_path):
    class QuotaClient(Client):
        def generate(self,*a,**kw):
            error=RuntimeError('quota');error.code=429;raise error
    e,p=fixture();a=export_diagrams(p,e,'',tmp_path,QuotaClient())[0]
    assert a['error_code']==429 and a['svg'] is None

def test_unknown_primitive_and_external_fill_rejected():
    x=scene().model_dump();x['primitives'][0]['kind']='script'
    with pytest.raises(ValueError):render_scene(x)
    x=scene().model_dump();x['primitives'][0]['fill']='url(https://example.com)'
    with pytest.raises(ValueError):render_scene(x)

def test_wrong_model_diagram_id_is_not_published(tmp_path):
    class Wrong(Client):
        def generate(self,*a,**kw):return scene().model_copy(update={'diagram_id':'wrong'})
    e,p=fixture();a=export_diagrams(p,e,'',tmp_path,Wrong())[0]
    assert a['status']=='pending_generation' and not list(tmp_path.rglob('*.svg'))
