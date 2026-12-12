"""Model proposes element-level operations. Only the server changes notebook state."""
import json
from typing import Literal
from uuid import uuid4
from pydantic import Field
from .models import Record, ContentElement, BlockPlan, LectureEvidence
from .block_records import BlockRevision, block_hash, search_text
from .validation import validate_plan


class Change(Record):
    action: Literal['remove','replace','append']
    target: str | None
    element: ContentElement | None


class Changes(Record):
    changes: list[Change] = Field(min_length=1, max_length=32)


def propose(data, record, prompt, client):
    block = next(b for b in data['plan']['blocks'] if b['id']==record['local_id'])
    evidence = [e for e in data['evidence']['evidence'] if e['id'] in block['evidence_ids']]
    request = ('Edit only the requested elements of this block. Return minimal operations. '
               'For removal give target element ID and null element. Replace uses the existing ID. '
               'For append give null target. Avoid duplicate explanations. Write complete student-facing '
               'body_markdown and key points. Use only existing source references. Label supplementary '
               'examples as supplementary. Preserve unaffected equations and diagrams. '
               'Do not invent citations. Input: '+json.dumps([prompt,block,evidence],ensure_ascii=False))
    return patch(data,record,client.generate(request,Changes).changes)


def patch(data,record,changes):
    plan = BlockPlan.model_validate(data['plan'])
    block = next(b for b in plan.blocks if b.id==record['local_id'])
    source = set(block.evidence_ids)
    touched = set()
    for change in changes:
        target, el = change.target, change.element
        if change.action != 'append':
            ids = [e.id for e in block.elements]
            if target not in ids or target in touched:
                raise ValueError('Invalid or repeated target')
            touched.add(target)
            i = ids.index(target)
            if change.action=='remove':
                block.elements.pop(i)
                continue
        if el is None or not set(el.evidence_ids)<=source:
            raise ValueError('Invalid source')
        if el.kind=='equation' and not el.latex:
            raise ValueError('Missing formula')
        if change.action=='append':
            if el.diagram_id:
                raise ValueError('New diagram requires an asset')
            el.id='added_'+uuid4().hex
            block.elements.append(el)
        else:
            if el.diagram_id and el.diagram_id!=block.elements[i].diagram_id:
                raise ValueError('Unknown diagram')
            el.id=target
            block.elements[i]=el
    if not block.elements:
        raise ValueError('Keep at least one element')
    return block


def commit_revision(data,rec,block,prompt,model):
    from .models import Exclusion
    plan = BlockPlan.model_validate(data['plan'])
    block.evidence_ids=list(dict.fromkeys(i for e in block.elements for i in e.evidence_ids))
    plan.blocks=[block if b.id==block.id else b for b in plan.blocks]
    covered={i for b in plan.blocks for i in b.evidence_ids}
    evidence=LectureEvidence.model_validate(data['evidence'])
    exclusions={x.evidence_id:x for x in plan.excluded_evidence}
    plan.excluded_evidence=[exclusions.get(e.id) or Exclusion(evidence_id=e.id,reason='Hidden by notebook edit')
                            for e in evidence.evidence if e.id not in covered]
    used={e.diagram_id for b in plan.blocks for e in b.elements}
    # Keep original specs separately in the generated snapshot for undo.
    plan.diagrams=[d for d in plan.diagrams if d.id in used]
    validate_plan(evidence,plan)
    rev=BlockRevision(revision=rec['revision']+1,parent_revision=rec['revision'],
        edit_source='user_prompt' if prompt else 'manual',prompt=prompt,model=model,
        content_hash=block_hash(block),content=block)
    rec['revisions'].append(rev.model_dump(mode='json'))
    rec.update(revision=rev.revision,content_hash=rev.content_hash,edit_source=rev.edit_source,search_text=search_text(block))
    data['plan']=plan.model_dump(mode='json')
    data['status']='needs_review'
    data.setdefault('metrics',{})['stale_after_edit']=True
    data['edited_block_ids']=list(dict.fromkeys(data.get('edited_block_ids',[])+[rec['block_id']]))
    data['audit']['issues'].append(dict(severity='warning',description='Notebook edit requires review',span=None,block_ids=[block.id]))
