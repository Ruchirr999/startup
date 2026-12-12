import base64
import io
import json
import zipfile
import pytest
from lecture_planner import imports, sources, outlines
from lecture_planner.models import Audit, BlockPlan
from lecture_planner.server import list_runs, answer_query


def execute(root,action,**kw):
    return imports.execute(root,dict(action=action,**kw),lambda message:None,Fake)


class Fake:
    def close(self):
        pass

    def generate(self,prompt,schema,**kw):
        if schema is Audit:
            return Audit(issues=[],coverage_assessment='Test')
        assert schema is BlockPlan
        data=json.loads(prompt.splitlines()[-1])
        ids=[e['id'] for e in data['evidence']]
        return BlockPlan(blocks=[dict(id='b',order=1,title='Test',topic_ids=[data['topics'][0]['id']],
            evidence_ids=ids,learning_objective='Learn',prerequisite_block_ids=[],elements=[
            dict(id='e',kind='explanation',objective='Explain',key_points=['Fact'],diagram_id=None,evidence_ids=ids)])],
            diagrams=[],uncertainties=[],excluded_evidence=[])


def test_publish_and_retry(tmp_path):
    doc=execute(tmp_path,'import',items=[dict(kind='text',text='\n\n'.join(map(str,range(13))))])
    p={k:doc[k] for k in ['draft','version','outline']}
    with pytest.raises(sources.Problem,match='approve'):
        execute(tmp_path,'generate',**p)
    p.update(book='Physics',approved=True)
    result=execute(tmp_path,'generate',**p)
    run=tmp_path/result['ids'][0]
    assert len(list_runs(tmp_path)['runs'])==1
    data=json.loads((run/'result.json').read_text())
    assert data['metrics']['coverage_fraction']==1
    assert len(data['source']['citations'])==13
    assert 'Paragraph 13' in (run/'blocks.md').read_text()
    stamp=(run/'result.json').stat().st_mtime_ns
    assert execute(tmp_path,'generate',**p)==result
    assert (run/'result.json').stat().st_mtime_ns==stamp
    execute(tmp_path,'reference',**p)
    assert not list(imports.references(tmp_path,{'other'}))
    assert len(list(imports.references(tmp_path,set(result['ids']))))==13
    with pytest.raises(sources.Problem,match='another tab'):
        execute(tmp_path,'save',**p)


def test_proposal_locks_and_coverage():
    units=sources.parse(dict(kind='text',text='A\n\nB\n\nC'),None)
    o=outlines.Outline(chapters=[dict(title='T',units=[u.id for u in units])])
    two=outlines.regroup(units,o,2)
    assert len(outlines.regroup(units,two,1).chapters)==1
    two.chapters[0].locked=True
    for bad in ['rename','missing','exclude','duplicate']:
        candidate=two.model_copy(deep=True)
        if bad=='rename':
            candidate.chapters[0].title='Changed'
        elif bad=='duplicate':
            candidate.chapters[1].units.append(units[0].id)
        else:
            last=candidate.chapters[1].units.pop()
            if bad=='exclude':
                candidate.excluded.append(last)
        with pytest.raises(sources.Problem):
            outlines.validate(units,candidate,two)
    with pytest.raises(sources.Problem):
        outlines.regroup(units,two,1)
    with pytest.raises(sources.Problem,match='twice'):
        outlines.suggest(units,two,2,'',lambda *a:candidate)


def test_lecture_retry(tmp_path,monkeypatch):
    calls=[]
    def generate(self,prompt,schema,url,video_range):
        calls.append(video_range)
        if len(calls)==3:
            raise TimeoutError()
        return sources.Readings(items=[dict(location='clip',notes='Example')])
    monkeypatch.setattr(Fake,'generate',generate)
    items=[dict(kind='youtube',url='https://youtu.be/abcdefghijk',duration=25200)]
    with pytest.raises(sources.Problem,match='took too long'):
        execute(tmp_path,'import',items=items)
    doc=execute(tmp_path,'import',items=items)
    assert len(calls)==71
    assert len(doc['units'])==70
    assert doc['units'][-1]['end']==25200


@pytest.mark.parametrize('url',['http://a.com','https://127.0.0.1','https://user@example.org','https://localhost:3000'])
def test_public_only(url):
    with pytest.raises(sources.Problem):
        sources.website(url)


def upload(name,data):
    return dict(kind='file',name=name,data=base64.b64encode(data).decode())


def test_documents(tmp_path):
    raw=io.BytesIO()
    with zipfile.ZipFile(raw,'w') as z:
        z.writestr('word/document.xml','<doc><p><t>One</t></p><p><t>Two</t></p></doc>')
    doc=execute(tmp_path,'import',items=[upload('file.docx',raw.getvalue()),upload('other.md',b'Notes')])
    assert [u['text'] for u in doc['units']]==['One','Two','Notes']
    for items in [[upload('a.pdf',b'not pdf')],[upload('a.txt',b' ')],[upload('a.txt',b'X')]*2]:
        with pytest.raises(sources.Problem):
            execute(tmp_path,'import',items=items)


@pytest.mark.parametrize('code',[400,401,429,503,504])
def test_safe_error(code):
    error=RuntimeError('secret')
    error.code=code
    assert str(code) not in sources.explain(error)
    assert 'secret' not in sources.explain(error)


def test_split_preserves_citation_and_order(tmp_path):
    d=execute(tmp_path,'import',items=[dict(kind='text',text='αβγ δ')])
    unit=d['units'][0]
    d=execute(tmp_path,'split',draft=d['draft'],version=1,outline=d['outline'],unit=unit['id'],offset=3)
    assert ''.join(u['text'] for u in d['units'])==unit['text']
    assert {u['location'] for u in d['units']}=={unit['location']}
    assert d['initial']==d['outline']
    rows=[dict(title=name,units=[u['id']]) for name,u in zip(['Z','A'],d['units'])]
    d=execute(tmp_path,'save',draft=d['draft'],version=2,outline=dict(chapters=rows))
    execute(tmp_path,'generate',draft=d['draft'],version=3,outline=d['outline'],book='B',approved=True)
    assert list(list_runs(tmp_path)['notebooks']['B'])==['Z','A']


def test_retry_after_partial_publish(tmp_path,monkeypatch):
    d=execute(tmp_path,'import',items=[dict(kind='text',text=t) for t in ['One','Two']])
    p=dict(draft=d['draft'],outline=d['outline'],version=1,approved=True,book='B')
    normal=Fake.generate
    def interrupted(self,prompt,schema,**kwargs):
        if 'Two' in prompt:
            raise TimeoutError()
        return normal(self,prompt,schema,**kwargs)
    monkeypatch.setattr(Fake,'generate',interrupted)
    with pytest.raises(sources.Problem,match='Chapter 2'):
        execute(tmp_path,'generate',**p)
    assert len(list_runs(tmp_path)['runs'])==1
    monkeypatch.setattr(Fake,'generate',normal)
    execute(tmp_path,'generate',**p)
    assert len(list_runs(tmp_path)['runs'])==2


def test_slides_display_order():
    raw=io.BytesIO()
    with zipfile.ZipFile(raw,'w') as z:
        z.writestr('ppt/_rels/presentation.xml.rels','<rels><r Id="a" Target="slides/slide2.xml"/><r Id="b" Target="slides/slide1.xml"/></rels>')
        z.writestr('ppt/presentation.xml','<ppt xmlns:r="rel"><sldId r:id="a"/><sldId r:id="b"/></ppt>')
        for i in [1,2]:
            z.writestr(f'ppt/slides/slide{i}.xml',f'<slide><p><t>{i}</t></p></slide>')
    assert list(sources.office(raw.getvalue(),'pptx'))==[('Slide 1','2'),('Slide 2','1')]


@pytest.mark.parametrize('name,raw,mime',[
    ('scan.pdf',b'%PDF-test','application/pdf'),('notes.jpg',b'\xff\xd8\xff','image/jpeg'),
    ('talk.mp3',b'ID3','audio/mpeg'),('talk.mp4',b'0123ftyp','video/mp4')])
def test_attachment_route(name,raw,mime):
    def stub(prompt,schema,attachment):
        assert attachment==(mime,raw)
        return schema(items=[dict(location='page 1',notes='Extract')])
    assert sources.parse(upload(name,raw),stub)[0].text=='Extract'


def test_playlist_and_smart_fallback(tmp_path,monkeypatch):
    monkeypatch.setattr(imports,'playlist',lambda url:['https://youtu.be/abcdefghijk'])
    monkeypatch.setattr(sources,'fetch_youtube_duration',lambda url:60)
    def generate(self,prompt,schema,*args,**kw):
        if schema is outlines.Outline:
            raise TimeoutError()
        return schema(items=[dict(location='0',notes='Good')])
    monkeypatch.setattr(Fake,'generate',generate)
    d=execute(tmp_path,'import',mode='smart',items=[dict(kind='playlist',url='playlist')])
    assert 'too long' in d['warning']
    assert execute(tmp_path,'load',draft=d['draft'])['outline']==d['initial']


def test_preflight_excessive_video_budget(tmp_path):
    items=[dict(kind='youtube',url='https://youtu.be/'+i,duration=25200)
           for i in ('abcdefghijk','ABCDEFGHIJK')]
    with pytest.raises(sources.Problem,match='120 six-minute clips'):
        execute(tmp_path,'import',items=items)
    assert not list(tmp_path.iterdir())


def test_reference_answer():
    block=dict(id='ref:example',order=1,title='Lecture · page 3',origin=None,
               learning_objective='Entropy',elements=[dict(key_points=['Entropy'])],evidence_ids=[])
    reply=answer_query(dict(plan=dict(blocks=[block])),'run','entropy',use_llm=False)
    assert reply['sections'][0]['refs'][0]['id']=='ref:example'
