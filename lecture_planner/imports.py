"""Isolated local drafts. Publish a chapter only after complete validation."""
import json
import os
import hashlib
import time
import threading
from uuid import UUID,uuid4,uuid5
from pathlib import Path
from .models import LectureEvidence,BlockPlan,Audit,AuditIssue
from .validation import validate_plan,content_hash,normalize_audit
from .sources import video_length,Readings,parse,playlist,Unit,Problem,explain
from .outlines import Outline,Chapter,validate,suggest,regroup
from .runtime import RunStore,save,SCHEMA_VERSION
from .provider import Gemini
from .prompts import PLAN
from .output import finalize
from .segmented import merge

lock=threading.Lock()
active={}


def batches(units):
    batch=[]
    for u in units:
        if len(batch)>=10 or sum(len(v.text) for v in batch)+len(u.text)>18000:
            yield batch
            batch=[]
        batch.append(u)
    if batch:
        yield batch


def chapter(root,draft,book,ch,units,model,language,factory,progress):
    lookup={u.id:u for u in units}
    selected=[lookup[i] for i in ch.units]
    fingerprint=content_hash([book,ch.title,[u.model_dump() for u in selected],language,model,PLAN])
    rid=str(uuid5(UUID(draft),fingerprint))
    run=root/rid
    if (run/'result.json').is_file() and (run/'manifest.json').is_file():
        if json.loads((run/'manifest.json').read_text()).get('execution_completed'):
            return rid
    refs={u.id:u.model_dump(exclude={'text','id'}) for u in selected}
    config=dict(schema_version=SCHEMA_VERSION,pipeline_version='import-1',notebook_id=book,
        chapter_id=ch.title,url='',model=model,language=language,citations=refs,draft=draft)
    store=RunStore(run,config)
    try:
        groups=[]
        issues=[]
        work=list(batches(selected))
        for n,group in enumerate(work,1):
            progress(f'{ch.title} · section {n} of {len(work)}')
            tid=f't{n}'
            evidence=LectureEvidence(title=ch.title,language=language,duration_seconds=0,
                topics=[dict(id=tid,title=ch.title,span=None)],unexamined_or_unclear=[],
                evidence=[dict(id=u.id,topic_id=tid,kind='explanation',statement=u.text,
                    modality='imported',spans=[],concepts=[],latex=None,symbols=[],uncertainty=None) for u in group])
            prompt=PLAN+'\nWrite in '+language+'. Cover EVERY supplied unit. No exclusions. Cite each exact ID. '
            prompt+='Do not invent missing visuals, timestamps or equations. Distinguish conflicting sources.\n'+evidence.model_dump_json()
            def check(plan):
                validate_plan(evidence,plan)
                if plan.excluded_evidence:
                    raise Problem('Some approved material was left out. Retry generation.')
            def create(client,path):
                plan=client.generate(prompt,BlockPlan,raw_path=path)
                try:
                    check(plan)
                except ValueError:
                    plan=client.generate(prompt+'\nRecheck all references, include every source and use no exclusions.',
                        BlockPlan,raw_path=path.with_suffix('.retry.json'))
                return plan
            plan=store.stage(f'p{n}',BlockPlan,prompt,create,check,factory)
            audit_prompt=('Compare notes against these supplied extracts. Flag omissions, conflicts, unsupported statements, '
                          'equation errors and prerequisite gaps. Only reference existing block IDs, with null spans. '
                          'Do not claim to have verified original media. '+evidence.model_dump_json()+plan.model_dump_json())
            audit=store.stage(f'a{n}',Audit,audit_prompt,
                lambda c,path:c.generate(audit_prompt,Audit,raw_path=path),factory=factory)
            normalize_audit(audit,plan,0)
            for issue in audit.issues:
                issue.block_ids=[f'g{n}_{x}' for x in issue.block_ids]
                issues.append(issue)
            groups.append((evidence,plan))
        ev,plan=merge(groups)
        issues.append(AuditIssue(severity='warning',description='Review imported citations and extracted material against the originals.',span=None,block_ids=[]))
        finalize(run,config,ev,plan,Audit(issues=issues,coverage_assessment='Checked against imported extracts only.'),store,factory)
        return rid
    except Exception:
        store.set_status('failed',execution_completed=False)
        raise
    finally:
        store.close()


def execute(root,p,progress,factory=None):
    action=p['action']
    model=os.getenv('GEMINI_MODEL','gemini-3-flash-preview')
    factory=factory or (lambda:Gemini(model))
    if action not in {'import','save','generate','load','split','suggest','count','reference','detach'}:
        raise Problem('Choose an available import action.')
    if action=='import':
        draft=str(uuid4())
    else:
        draft=str(UUID(p['draft']))
    folder=root/'.imports'/draft
    path=folder/'outline.json'
    def generate(*args,**kwargs):
        cache=None
        if args[1] is Readings:
            mime,data=kwargs.get('attachment',('',b''))
            key=content_hash([model,args[0],args[2:],kwargs.get('video_range'),mime,hashlib.sha256(data).hexdigest()])
            cache=root/'.imports'/'cache'/(key+'.json')
            if cache.exists() and time.time()-cache.stat().st_mtime<86400:
                try:
                    return Readings.model_validate_json(cache.read_bytes())
                except ValueError:
                    cache.unlink(missing_ok=True)
        client=factory()
        try:
            result=client.generate(*args,**kwargs)
            if cache and result.items and all(x.notes.strip() for x in result.items):
                save(cache,result.model_dump())
            return result
        finally:
            client.close()
    if action=='import':
        items=p['items']
        if not isinstance(items,list) or not 1<=len(items)<=50:
            raise Problem('Choose between one and 50 sources.')
        if any(not isinstance(item,dict) for item in items):
            raise Problem('Each source needs a type and content.')
        size=sum(len(item.get('text','').encode()) if item.get('kind')=='text' else
                 len(item.get('data',''))//4*3-len(item.get('data',''))+len(item.get('data','').rstrip('='))
                 for item in items)
        if size>12000000:
            raise Problem('Uploads exceed 12 MB total. Use smaller batches.')
        sources=[]
        for item in items:
            if item['kind']=='playlist':
                sources.extend(dict(kind='youtube',url=u) for u in playlist(item['url']))
            else:
                sources.append(item)
        if not 1<=len(sources)<=50:
            raise Problem('Use one to 50 sources per import.')
        total=0
        videos=set()
        for n,item in enumerate(sources,1):
            if item['kind']=='youtube':
                progress(f'Checking video length · source {n}')
                try:
                    url,length=video_length(item)
                except Exception as exc:
                    raise Problem(f'Source {n} · '+explain(exc)) from exc
                if url in videos:
                    raise Problem('A video appears twice. Remove the duplicate and retry.')
                videos.add(url)
                item.update(url=url,duration=int(length))
                total+=(int(length)+359)//360
        if total>120:
            raise Problem('Choose fewer videos. An import supports 120 six-minute clips.')
        units=[]
        chapters=[]
        seen=set()
        clips=0
        def extract(*args,**kwargs):
            nonlocal clips
            if 'video_range' in kwargs:
                clips+=1
                if clips>120:
                    raise Problem('Choose fewer videos. An import supports 120 six-minute clips.')
                progress(f'Reading source {i} · clip starting at minute {kwargs["video_range"][0]//60}')
            return generate(*args,**kwargs)
        for i,item in enumerate(sources,1):
            progress(f'Reading source {i} of {len(sources)}')
            try:
                parts=parse(item,extract)
            except Exception as exc:
                raise Problem(f'Source {i} · '+explain(exc)) from exc
            if parts[0].source in seen:
                raise Problem('The same source was supplied twice. Remove the duplicate and retry.')
            seen.add(parts[0].source)
            units.extend(parts)
            if len(units)>500 or sum(len(u.text) for u in units)>1500000:
                raise Problem('Use fewer sources. Each draft supports 500 topics and 1.5 million characters.')
            chapters.append(Chapter(title=f'{i}. {parts[0].label}',units=[u.id for u in parts]))
        outline=validate(units,Outline(chapters=chapters))
        doc=dict(draft=draft,version=1,units=[u.model_dump() for u in units],
                 outline=outline.model_dump(),initial=outline.model_dump())
        save(path,doc)
        if p.get('mode')=='smart':
            progress('Organising topics into chapters')
            try:
                doc['outline']=suggest(units,outline,None,'',generate).model_dump()
                save(path,doc)
            except Exception as exc:
                doc['warning']=explain(exc)+' A one-chapter-per-source outline is available.'
        return doc
    if not path.exists():
        raise Problem('Draft unavailable. Reopen the draft in the account that created it.')
    doc=json.loads(path.read_text())
    if action=='load':
        return doc
    if p.get('version')!=doc['version']:
        raise Problem('Your draft changed in another tab. Reopen the latest version.')
    units=[Unit.model_validate(u) for u in doc['units']]
    old=Outline.model_validate(doc['outline'])
    current=validate(units,Outline.model_validate(p['outline']))
    if action=='split':
        uid=p['unit']
        pos=p['offset']
        index=next((n for n,u in enumerate(units) if u.id==uid),None)
        owner=next((c for c in current.chapters if uid in c.units),None)
        if index is None or not owner or owner.locked or len(units)>=500:
            raise Problem('Choose an unlocked topic. Drafts support up to 500 topics.')
        original=units[index]
        if type(pos)!=int or not original.text[:pos].strip() or not original.text[pos:].strip() or pos<1:
            raise Problem('Place the cursor between two passages.')
        second=original.model_copy(update=dict(id=uuid4().hex,text=original.text[pos:]))
        original.text=original.text[:pos]
        units.insert(index+1,second)
        owner.units.insert(owner.units.index(uid)+1,second.id)
        initial=Outline.model_validate(doc['initial'])
        for ch in initial.chapters:
            if uid in ch.units:
                ch.units.insert(ch.units.index(uid)+1,second.id)
        doc.update(initial=validate(units,initial).model_dump(),units=[u.model_dump() for u in units])
        validate(units,current)
        action='save'
    if action=='suggest':
        proposal=suggest(units,current,p.get('count'),p.get('prompt','')[:4000],generate)
        return dict(proposal=proposal.model_dump())
    if action=='count':
        return dict(proposal=regroup(units,current,p['count']).model_dump())
    if action=='reference':
        book=p['book'].strip()
        from .server import list_runs
        anchor=next((r['run_id'] for r in list_runs(root)['runs'] if r['notebook_id']==book),None)
        if not anchor:
            raise Problem('Choose an existing notebook for references.')
        doc.update(anchor=anchor,reference=book,outline=current.model_dump(),version=doc['version']+1)
        save(path,doc)
        return doc
    if action=='detach':
        doc.pop('anchor',None)
        doc.pop('reference',None)
        action='save'
    if action=='save':
        doc.update(outline=current.model_dump(),version=doc['version']+1)
        save(path,doc)
        return doc
    if action!='generate' or current!=old or p.get('approved') is not True:
        raise Problem('Save your changes and approve the outline before generating.')
    book=p['book'].strip()
    if not 1<=len(book)<=150:
        raise Problem('Enter a notebook name of up to 150 characters.')
    language=p.get('language','English').strip() or 'English'
    if len(language)>60:
        raise Problem('Enter a short language name.')
    ids=[]
    for ch in current.chapters:
        try:
            ids.append(chapter(root,draft,book,ch,units,model,language,factory,progress))
        except Exception as exc:
            raise Problem(f'Chapter {len(ids)+1} · '+explain(exc)+
                f' {len(ids)} chapters completed. Retry this saved draft to resume.') from exc
    from .server import _notebook_write_lock
    from . import library
    with _notebook_write_lock(root):
        index=library.read(root)
        hidden={rid for group in index['trash'] for rid in group['ids']}
        folders=index['folders'].setdefault(book,[])
        for ch,rid in zip(current.chapters,ids):
            if rid not in hidden and rid not in index['labels'] and ch.title not in folders:
                folders.append(ch.title)
        index['version']+=1
        save(root/'library.json',index)
        if hidden.intersection(ids):
            raise Problem('A previously generated board is in Trash. Restore it before opening the result.')
    return dict(ids=ids)


def dispatch(root,p,account=None):
    root=Path(root)
    def jobfile(job):
        return root/'.imports'/'jobs'/(str(UUID(job))+'.json')
    if p.get('action')=='poll':
        path=jobfile(p['job'])
        if not path.exists():
            raise Problem('Job unavailable. Reopen your saved draft.')
        reply=json.loads(path.read_text())
        if reply['status']=='running' and active.get(root)!=p['job']:
            raise Problem('Processing was interrupted. Reopen the draft or retry the import.')
        return reply
    if p.get('action')=='list':
        drafts=[]
        for path in (root/'.imports').glob('*/outline.json'):
            doc=json.loads(path.read_text())
            drafts.append({'id':doc['draft'],'title':doc['outline']['chapters'][0]['title'],'time':path.stat().st_mtime})
        return {'drafts':sorted(drafts,key=lambda d:-d['time']),'active':active.get(root)}
    job=str(uuid4())
    file=jobfile(job)
    with lock:
        if root in active:
            raise Problem('Another import is running. Wait for it to finish before retrying.')
        active[root]=job
    def progress(message):
        save(file,dict(status='running',message=message))
    def work():
        try:
            result=execute(root,p,progress)
            if account:
                for rid in result.get('ids',[]):
                    folder=root/rid
                    if not (folder/'cloud-version.json').exists():
                        from .server import _notebook_write_lock,_read_result
                        with _notebook_write_lock(folder):
                            try:
                                account.persist(folder,_read_result(folder))
                            except Exception as exc:
                                raise Problem('Boards saved locally. Sign in again and retry this draft to sync them.') from exc
            reply=dict(status='done',result=result)
        except Exception as exc:
            reply=dict(status='failed',message=explain(exc))
        with lock:
            try:
                save(file,reply)
            finally:
                active.pop(root,None)
    try:
        for old in (root/'.imports'/'cache').glob('*.json'):
            if time.time()-old.stat().st_mtime>86400:
                old.unlink(missing_ok=True)
        for old in file.parent.glob('*.json'):
            if time.time()-old.stat().st_mtime>86400:
                old.unlink(missing_ok=True)
        progress('Preparing your sources')
        threading.Thread(target=work,daemon=True).start()
    except Exception:
        with lock:
            active.pop(root,None)
        raise
    return {'job':job}


def references(root,run_ids):
    """Tie references to a live board so notebook renames cannot leak them by name."""
    for path in (root/'.imports').glob('*/outline.json'):
        doc=json.loads(path.read_text())
        if doc.get('anchor') not in run_ids:
            continue
        excluded=set(doc['outline']['excluded'])
        for n,u in enumerate(doc['units'],1):
            if u['id'] not in excluded:
                yield dict(id='ref:'+doc['draft']+':'+u['id'],order=n,origin=None,
                    title=u['label']+' · '+u['location'],learning_objective=u['text'][:400],
                    elements=[dict(kind='explanation',key_points=[u['text']],evidence_ids=[])],evidence_ids=[])
