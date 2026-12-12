"""User-owned additions and annotations, separate from lecture evidence."""
from copy import deepcopy
from uuid import uuid4
from typing import Literal
from pydantic import Field
from .models import Record
from .block_records import CanvasBounds


class Stroke(Record):
    id: str = Field(pattern=r'^[a-zA-Z0-9-]{1,64}$')
    color: str = Field(pattern=r'^#[0-9a-fA-F]{6}$')
    width: float = Field(gt=0,le=50)
    tool: Literal['pen','marker']
    points: list[tuple[float,float]] = Field(min_length=1,max_length=6000)


def visible(data):
    board=data.get('board',{})
    hidden=set(board.get('hidden',[]))
    rows=[]
    for b in data['plan']['blocks']+board.get('cards',[]):
        if b['id'] in hidden:
            continue
        b=deepcopy(b)
        rows.append(b)
    return rows


def snapshot(data):
    return {k:v for k,v in data.items() if k not in ('history','board_version','evidence','diagram_assets')}


def remember(data,old):
    history=data.setdefault('history',{})
    history['undo']=(history.get('undo',[])+[old])[-30:]
    history['redo']=[]
    data['board_version']=data.get('board_version',0)+1


def change(data,p):
    action=p['action']
    if action in ('undo','redo'):
        history=data['history']
        previous=history[action].pop()
        history.setdefault('undo' if action=='redo' else 'redo',[]).append(snapshot(data))
        for k in snapshot(data):
            del data[k]
        data.update(previous)
        data['board_version']+=1
        return
    board=data.setdefault('board',{})
    cards=board.setdefault('cards',[])
    rows=visible(data)
    target=p.get('id')
    by_id={b['id']:b for b in rows}
    if action=='ink':
        stroke=Stroke.model_validate(p['stroke'])
        board.setdefault('ink',[]).append(stroke.model_dump(mode='json'))
    elif action=='erase':
        board['ink']=[s for s in board.get('ink',[]) if s['id']!=target]
    elif action=='clear':
        board['ink']=[]
    elif action=='delete':
        board.setdefault('hidden',[]).append(by_id[target]['id'])
    elif action in ('add','copy'):
        body=p.get('body','')
        if not isinstance(body,str): raise ValueError()
        card=deepcopy(by_id[target]) if action=='copy' else dict(
            title='Note',learning_objective='',evidence_ids=[],elements=[
                dict(id='body',kind='note',objective='',body_markdown=body,key_points=[],evidence_ids=[])])
        card.update(id=str(uuid4()),order=1+max(b['order'] for b in data['plan']['blocks']+cards))
        card['title']=card['title']+' (copy)' if action=='copy' else p['title'].strip() or 'Note'
        card['bounds']=CanvasBounds.model_validate(p['bounds']).model_dump()
        cards.append(card)
    elif action=='write':
        b=by_id[target]
        values=p['values']
        if set(values)!={e['id'] for e in b['elements']} or any(not isinstance(v,str) for v in values.values()):
            raise ValueError()
        if target in {c['id'] for c in cards}:
            card=next(c for c in cards if c['id']==target)
            card['title']=p['title'].strip() or 'Note'
            for el in card['elements']:
                el.update(body_markdown=values[el['id']],key_points=[values[el['id']]],latex=None)
        else:
            from .assistant import commit_revision
            from .models import NoteBlock
            rec=next(r for r in data['block_records'] if r['local_id']==target)
            for el in b['elements']:
                text=values[el['id']]
                latex=el.get('latex')
                if latex and text.endswith('$$'+latex+'$$'):
                    text=text[:-(len(latex)+4)].rstrip()
                elif latex:
                    el['latex']=None
                el.update(body_markdown=text,key_points=[text])
            commit_revision(data,rec,NoteBlock.model_validate(b),None,None)
    elif action in ('layout','grid'):
        for i,b in enumerate(rows):
            if action=='layout' and b['id']!=target: continue
            bounds=CanvasBounds.model_validate(p['bounds'] if action=='layout' else
                dict(x=40+i%2*510,y=40+i//2*440,width=460,height=340)).model_dump()
            if 'bounds' in b:
                next(c for c in cards if c['id']==b['id'])['bounds']=bounds
            else:
                next(r for r in data['block_records'] if r['local_id']==b['id'])['canvas_bounds']=bounds
    else:
        raise ValueError()
