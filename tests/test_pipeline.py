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
    second=json.loads((run/'result.json').read_text())
    assert {k:v for k,v in first.items() if k!='metrics'} == {k:v for k,v in second.items() if k!='metrics'}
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
    assert captured['config'].response_json_schema == LectureEvidence.model_json_schema()

def test_provider_rejects_truncated_response():
    from types import SimpleNamespace
    from google.genai import types
    client=Gemini.__new__(Gemini)
    client.model='test-model'; client.usage=[]
    client.client=SimpleNamespace(models=SimpleNamespace(generate_content=lambda **kwargs:
        SimpleNamespace(candidates=[SimpleNamespace(finish_reason=types.FinishReason.MAX_TOKENS)],text='{}',usage_metadata=None)))
    with pytest.raises(RuntimeError,match='did not finish'):
        client.generate('test',LectureEvidence)


def test_reversed_gap_preserves_content():
    from lecture_planner.repair import clean_timestamps
    e,p=fixture()
    raw=e.model_dump()
    raw['unexamined_or_unclear']=[{'span':{'start_seconds':217,'end_seconds':137},'reason':'unclear'}]
    cleaned,warnings=clean_timestamps(raw)
    assert warnings
    assert cleaned['evidence']==raw['evidence']
    assert cleaned['unexamined_or_unclear'][0]['span'] is None
    validate_plan(LectureEvidence.model_validate(cleaned),p)

def test_bad_evidence_timing_is_flagged():
    from lecture_planner.repair import clean_timestamps
    e,p=fixture(); raw=e.model_dump()
    raw['evidence'][0]['spans']=[{'start_seconds':20,'end_seconds':10}]
    cleaned,warnings=clean_timestamps(raw)
    assert cleaned['evidence'][0]['spans']==[]
    assert cleaned['evidence'][0]['uncertainty']
    validate_plan(LectureEvidence.model_validate(cleaned),p)


def test_incomplete_plan_retries_once_and_saves_diagnostics(tmp_path):
    from types import SimpleNamespace
    from google.genai import types
    _, plan = fixture()
    calls=[]
    def generate_content(**kwargs):
        calls.append(kwargs)
        if len(calls)==1:
            return SimpleNamespace(candidates=[SimpleNamespace(finish_reason=types.FinishReason.MAX_TOKENS)],text='{"blocks": [',usage_metadata=None)
        return SimpleNamespace(candidates=[SimpleNamespace(finish_reason=types.FinishReason.STOP)],text=plan.model_dump_json(),usage_metadata=None)
    client=Gemini.__new__(Gemini)
    client.model='gemini-3-flash-preview'; client.usage=[]
    client.client=SimpleNamespace(models=SimpleNamespace(generate_content=generate_content))
    raw=tmp_path/'plan.raw.json'
    assert client.generate('Plan',BlockPlan,raw_path=raw)==plan
    assert len(calls)==2
    assert raw.read_text()=='{"blocks": ['
    assert json.loads(Path(str(raw)+'.metadata.json').read_text())['finish_reason'].endswith('MAX_TOKENS')
    assert Path(str(raw)+'.retry.json').exists()

def test_safety_finish_is_not_retried():
    from types import SimpleNamespace
    from google.genai import types
    calls=[]
    def generate_content(**kwargs):
        calls.append(kwargs)
        return SimpleNamespace(candidates=[SimpleNamespace(finish_reason=types.FinishReason.SAFETY)],text='',usage_metadata=None)
    client=Gemini.__new__(Gemini)
    client.model='test-model';client.usage=[]
    client.client=SimpleNamespace(models=SimpleNamespace(generate_content=generate_content))
    with pytest.raises(RuntimeError,match='SAFETY'): client.generate('test',BlockPlan)
    assert len(calls)==1


def test_invalid_exclusion_receives_one_validated_repair():
    from types import SimpleNamespace
    from lecture_planner.planning import validate_or_repair_plan
    from lecture_planner.models import Exclusion
    e,valid=fixture(); invalid=valid.model_copy(deep=True)
    invalid.excluded_evidence.append(Exclusion(evidence_id='137-158s',reason='end screen'))
    calls=[]
    def generate(*args,**kwargs):
        calls.append(args)
        return valid
    assert validate_or_repair_plan(e,invalid,SimpleNamespace(generate=generate)) == valid
    assert len(calls)==1
    with pytest.raises(ValueError):
        validate_or_repair_plan(e,invalid,SimpleNamespace(generate=lambda *a,**k:invalid))


def test_small_timestamp_overshoot_is_trimmed():
    e,p=fixture(); e.evidence[0].spans[0].end_seconds=61
    validate_plan(e,p)
    assert e.evidence[0].spans[0].end_seconds == 60


def test_preflight_youtube_oembed(monkeypatch):
    import io
    from urllib.error import HTTPError
    from lecture_planner import input_gate
    class Resp(io.BytesIO):
        def __enter__(self): return self
        def __exit__(self, *a): pass
    monkeypatch.setattr(input_gate, 'urlopen', lambda req, timeout=10: Resp(b'{"title":"Intro to Calculus"}'))
    ok = input_gate.preflight_youtube('https://www.youtube.com/watch?v=abcdefghijk')
    assert ok.status == 'accessible' and ok.title == 'Intro to Calculus'
    def fail(req, timeout=10):
        raise HTTPError(req.full_url, 404, 'Not Found', {}, None)
    monkeypatch.setattr(input_gate, 'urlopen', fail)
    bad = input_gate.preflight_youtube('https://www.youtube.com/watch?v=abcdefghijk')
    assert bad.status == 'inaccessible'


def test_provider_retries_transient_504(monkeypatch):
    from types import SimpleNamespace
    from google.genai import types
    import lecture_planner.provider as provider_mod
    monkeypatch.setattr(provider_mod.time, 'sleep', lambda s: None)
    e,_=fixture()
    calls=[]
    def generate_content(**kwargs):
        calls.append(kwargs)
        if len(calls) == 1:
            err = RuntimeError('Gateway Timeout')
            err.code = 504
            raise err
        return SimpleNamespace(candidates=[SimpleNamespace(finish_reason=types.FinishReason.STOP)],text=e.model_dump_json(),usage_metadata=None)
    client=Gemini.__new__(Gemini)
    client.model='test-model'; client.usage=[]; client.max_transient_attempts=3
    client.client=SimpleNamespace(models=SimpleNamespace(generate_content=generate_content))
    assert client.generate('test', LectureEvidence) == e
    assert len(calls) == 2
