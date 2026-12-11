import json
import subprocess
import sys
from pathlib import Path
import pytest
from lecture_planner.models import LectureEvidence, BlockPlan, Audit
from lecture_planner.validation import normalize_youtube, validate_plan, content_hash
from lecture_planner.provider import Gemini

ROOT = Path(__file__).resolve().parents[1]

def fixture():
    raw = json.loads((ROOT / 'examples/demo.json').read_text())
    return LectureEvidence.model_validate(raw['evidence']), BlockPlan.model_validate(raw['plan'])

def test_youtube_normalization():
    assert normalize_youtube('https://youtu.be/abcdefghijk?t=20')[1] == 'https://www.youtube.com/watch?v=abcdefghijk'
    for url in ['https://youtube.com.evil.test/watch?v=abcdefghijk','https://example.com/a','https://youtube.com/playlist?list=abc','https://youtube.com/watch?v=bad']:
        with pytest.raises(ValueError): normalize_youtube(url)

def test_valid_plan():
    validate_plan(*fixture())

def test_missing_evidence_is_rejected():
    e,p=fixture()
    extra=e.evidence[0].model_copy(update={'id':'e2'})
    e.evidence.append(extra)
    with pytest.raises(ValueError,match='Unaccounted'): validate_plan(e,p)

def test_unknown_reference_is_rejected():
    e,p=fixture(); p.blocks[0].evidence_ids=['unknown']
    with pytest.raises(ValueError): validate_plan(e,p)

def test_diagram_dangling_edge_is_rejected():
    e,p=fixture(); p.diagrams[0].connections[0].target_element_id='missing'
    with pytest.raises(ValueError,match='Dangling'): validate_plan(e,p)

def test_self_dependency_is_rejected():
    e,p=fixture(); p.blocks[0].prerequisite_block_ids=['b1']
    with pytest.raises(ValueError,match='Prerequisites'): validate_plan(e,p)

def test_timestamp_bounds():
    e,p=fixture(); e.evidence[0].spans[0].end_seconds=100
    with pytest.raises(ValueError,match='duration'): validate_plan(e,p)

def test_hash_canonical():
    assert content_hash({'a':1,'b':2}) == content_hash({'b':2,'a':1})

def test_demo_cli_and_resume(tmp_path):
    cmd=[sys.executable,'-m','lecture_planner','--demo','--output',str(tmp_path)]
    subprocess.run(cmd,check=True,cwd=ROOT,capture_output=True)
    run=next(tmp_path.iterdir())
    first=json.loads((run/'result.json').read_text())
    subprocess.run(cmd+['--resume',str(run)],check=True,cwd=ROOT,capture_output=True)
    assert first == json.loads((run/'result.json').read_text())
    assert first['status']=='demo'
    assert 'Ohm' in (run/'blocks.md').read_text()

def test_missing_key(monkeypatch):
    monkeypatch.delenv('GEMINI_API_KEY', raising=False)
    with pytest.raises(ValueError,match='GEMINI_API_KEY'): Gemini('test-model')

def test_provider_contract(monkeypatch):
    from types import SimpleNamespace
    from google.genai import types
    e,_=fixture()
    captured={}
    def generate_content(**kwargs):
        captured.update(kwargs)
        return SimpleNamespace(candidates=[SimpleNamespace(finish_reason=types.FinishReason.STOP)],text=e.model_dump_json(),usage_metadata=None)
    client=Gemini.__new__(Gemini)
    client.model='test-model'; client.usage=[]
    client.client=SimpleNamespace(models=SimpleNamespace(generate_content=generate_content))
    result=client.generate('test',LectureEvidence,'https://www.youtube.com/watch?v=abcdefghijk')
    assert result == e
    assert captured['contents'].parts[0].file_data.file_uri.endswith('abcdefghijk')
    assert captured['config'].response_schema is LectureEvidence

def test_provider_rejects_truncated_response():
    from types import SimpleNamespace
    from google.genai import types
    client=Gemini.__new__(Gemini)
    client.model='test-model'; client.usage=[]
    client.client=SimpleNamespace(models=SimpleNamespace(generate_content=lambda **kwargs:
        SimpleNamespace(candidates=[SimpleNamespace(finish_reason=types.FinishReason.MAX_TOKENS)],text='{}',usage_metadata=None)))
    with pytest.raises(RuntimeError,match='did not finish'):
        client.generate('test',LectureEvidence)

def test_small_timestamp_overshoot_is_trimmed():
    e,p=fixture(); e.evidence[0].spans[0].end_seconds=61
    validate_plan(e,p)
    assert e.evidence[0].spans[0].end_seconds == 60
