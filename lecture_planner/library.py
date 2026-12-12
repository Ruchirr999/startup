"""Per-account sidebar index. Never delete or rewrite generated lectures."""
import json
from uuid import uuid4
from .runtime import save


def read(root):
    file=root/'library.json'
    return json.loads(file.read_text()) if file.exists() else dict(folders={},labels={},trash=[],version=0)


def view(index,runs):
    hidden={rid for group in index['trash'] for rid in group['ids']}
    tree={book:{ch:[] for ch in chapters} for book,chapters in index['folders'].items()}
    visible=[]
    for source in runs:
        rid=source['run_id']
        if rid in hidden:
            continue
        r={**source,**index['labels'].get(rid,{})}
        tree.setdefault(r['notebook_id'],{}).setdefault(r['chapter_id'],[]).append(r)
        visible.append(r)
    return dict(runs=visible,notebooks=tree,trash=index['trash'],version=index['version'])


def name(value):
    if not isinstance(value,str) or not value.strip() or len(value)>200:
        raise ValueError('Use a name of 1–200 characters.')
    return value.strip()


def update(root,runs,p):
    index=read(root)
    if p.get('version')!=index['version']:
        raise ValueError('Library changed. Refresh before trying again.')
    current=view(index,runs)
    tree=current['notebooks']
    folders=index['folders']
    labels=index['labels']
    action=p['action']
    def add(book,ch=None):
        chapters=folders.setdefault(book,[])
        if ch and ch not in chapters:
            chapters.append(ch)
    def place(r,book,ch):
        labels.setdefault(r['run_id'],{}).update(notebook_id=book,chapter_id=ch)
    if action=='restore':
        group=next(x for x in index['trash'] if x['id']==p['id'])
        index['trash'].remove(group)
        for b,chs in group['folders'].items():
            add(b)
            for c in chs:
                add(b,c)
    elif action=='create':
        b=name(p['book'])
        c=name(p['chapter']) if 'chapter' in p else None
        if b in tree and (not c or c in tree[b]):
            raise ValueError('That name already exists here.')
        add(b,c)
    else:
        kind=p['kind']
        b=p['book']
        c=p.get('chapter')
        if kind=='book':
            group={b:list(tree[b])}
            items=[r for rows in tree[b].values() for r in rows]
        elif kind=='chapter':
            items=tree[b][c]
            group={b:[c]}
        elif kind=='lecture':
            items=[next(r for r in tree[b][c] if r['run_id']==p['id'])]
            group={}
        else:
            raise ValueError('Unknown item')
        if action=='trash':
            title=items[0]['title'] if kind=='lecture' else c if kind=='chapter' else b
            index['trash'].append(dict(id=str(uuid4()),kind=kind,title=title,folders=group,
                ids=[r['run_id'] for r in items]))
        elif action in ('rename','move'):
            if kind=='lecture' and action=='rename':
                labels.setdefault(items[0]['run_id'],{})['title']=name(p['name'])
            elif kind=='book' and action=='rename':
                dest=name(p['name'])
                if dest in tree:
                    raise ValueError('Notebook already exists.')
                folders[dest]=list(tree[b])
                for r in items:
                    place(r,dest,r['chapter_id'])
            elif kind in ('lecture','chapter'):
                dest=name(p['destination']) if action=='move' else b
                ch=name(p['name'])
                if kind=='chapter' and ch in tree.get(dest,{}):
                    raise ValueError('Chapter already exists in this notebook.')
                add(dest,ch)
                for r in items:
                    place(r,dest,ch)
            else:
                raise ValueError('Invalid action')
        else:
            raise ValueError('Invalid action')
        if kind=='book':
            folders.pop(b,None)
        elif kind=='chapter':
            add(b)
            folders[b]=[x for x in folders[b] if x!=c]
        elif action!='rename':
            add(b,c)
    index['version']+=1
    save(root/'library.json',index)
    return view(index,runs)
