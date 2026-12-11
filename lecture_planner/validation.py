import hashlib
import json
import re
from urllib.parse import urlparse, parse_qs


def normalize_youtube(url):
    parsed = urlparse(url)
    if parsed.scheme not in ('https', 'http') or parsed.username or parsed.password or parsed.port:
        raise ValueError('Use a standard YouTube HTTPS link')
    host = (parsed.hostname or '').lower()
    if host == 'youtu.be':
        video_id = parsed.path.strip('/')
    elif host in ('youtube.com', 'www.youtube.com', 'm.youtube.com'):
        if parsed.path == '/watch':
            video_id = parse_qs(parsed.query).get('v', [''])[0]
        else:
            match = re.fullmatch(r'/(?:embed|shorts)/([\w-]{11})/?', parsed.path)
            video_id = match.group(1) if match else ''
    else:
        raise ValueError('Only YouTube video URLs are supported')
    if not re.fullmatch(r'[A-Za-z0-9_-]{11}', video_id):
        raise ValueError('Invalid or missing YouTube video ID; playlists alone are unsupported')
    return video_id, f'https://www.youtube.com/watch?v={video_id}'


def content_hash(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()).hexdigest()


def unique(records, label):
    ids = [r.id for r in records]
    if len(ids) != len(set(ids)):
        raise ValueError(f'Duplicate {label} IDs')
    return set(ids)


# Model-reported times can overshoot the model-reported duration by a few seconds.
END_TOLERANCE_SECONDS = 5


def fit_span(span, duration, label):
    if span is None or span.end_seconds <= duration:
        return
    if span.start_seconds < duration and span.end_seconds - duration <= END_TOLERANCE_SECONDS:
        span.end_seconds = duration
        return
    raise ValueError(f'Timestamp exceeds reported lecture duration: {label} is '
                     f'{span.start_seconds:g}s to {span.end_seconds:g}s, duration is {duration:g}s')


def validate_evidence(lecture):
    topics = unique(lecture.topics, 'topic')
    unique(lecture.evidence, 'evidence')
    for e in lecture.evidence:
        if e.topic_id not in topics:
            raise ValueError(f'Unknown topic on evidence {e.id}')
    spans = ([(f'topic {t.id}', t.span) for t in lecture.topics]
             + [(f'evidence {e.id}', s) for e in lecture.evidence for s in e.spans]
             + [('unclear region', g.span) for g in lecture.unexamined_or_unclear])
    for label, span in spans:
        fit_span(span, lecture.duration_seconds, label)


def validate_audit(lecture, plan, audit):
    blocks = {b.id for b in plan.blocks}
    for issue in audit.issues:
        if not set(issue.block_ids) <= blocks:
            raise ValueError('Audit references unknown block')
        if issue.span:
            fit_span(issue.span, lecture.duration_seconds, 'audit issue')


def uncovered_topics(lecture):
    covered = {e.topic_id for e in lecture.evidence}
    return [t for t in lecture.topics if t.id not in covered]


def normalize_audit(audit, plan, duration):
    blocks = {b.id for b in plan.blocks}
    elements = {el.id: b.id for b in plan.blocks for el in b.elements}
    for issue in audit.issues:
        unknown = [x for x in issue.block_ids if x not in blocks and x not in elements]
        issue.block_ids = list(dict.fromkeys(x if x in blocks else elements[x] for x in issue.block_ids if x in blocks or x in elements))
        if unknown:
            issue.description += ' [Unresolved model references: ' + ', '.join(unknown) + ']'
        if issue.span and issue.span.end_seconds > duration:
            issue.span = None
            issue.description += ' [Source timing unverified]'
    return audit


def build_block_records(plan, run_id, notebook_id=None, chapter_id=None):
    from uuid import UUID, uuid5
    try:
        namespace = UUID(run_id)
    except ValueError:
        namespace = uuid5(UUID(int=0), run_id)
    return [
        {
            'block_id': str(uuid5(namespace, b.id)),
            'local_id': b.id,
            'revision': 1,
            'content_hash': content_hash(b.model_dump(mode='json', exclude={'id', 'order'})),
            'search_text': ' '.join([b.title, b.learning_objective] + [p for el in b.elements for p in el.key_points]),
            'notebook_id': notebook_id,
            'chapter_id': chapter_id,
            'edit_source': 'ai_generated',
            'canvas_bounds': {'x': 0, 'y': (b.order - 1) * 320, 'width': 640, 'height': 280},
        }
        for b in sorted(plan.blocks, key=lambda x: x.order)
    ]


def validate_plan(lecture, plan):
    validate_evidence(lecture)
    evidence = {e.id for e in lecture.evidence}
    topics = {t.id for t in lecture.topics}
    blocks = unique(plan.blocks, 'block')
    diagrams = unique(plan.diagrams, 'diagram')
    orders = {b.id: b.order for b in plan.blocks}
    if sorted(orders.values()) != list(range(1, len(plan.blocks) + 1)):
        raise ValueError('Block orders must be consecutive from 1')
    covered, used_diagrams = set(), set()
    for b in plan.blocks:
        if not set(b.evidence_ids) <= evidence or not set(b.topic_ids) <= topics:
            raise ValueError(f'Unknown source reference on {b.id}')
        covered.update(b.evidence_ids)
        if any(p not in blocks or orders[p] >= b.order for p in b.prerequisite_block_ids):
            raise ValueError(f'Prerequisites must refer to earlier blocks: {b.id}')
        unique(b.elements, 'content element')
        for el in b.elements:
            if not set(el.evidence_ids) <= set(b.evidence_ids):
                raise ValueError('Element evidence must belong to its block')
            if el.kind == 'diagram' and not el.diagram_id:
                raise ValueError('Diagram element requires diagram_id')
            if el.kind != 'diagram' and el.diagram_id:
                raise ValueError('Only diagram elements may reference diagrams')
            if el.diagram_id:
                if el.diagram_id not in diagrams:
                    raise ValueError('Unknown diagram reference')
                used_diagrams.add(el.diagram_id)
        if set(b.evidence_ids) != {eid for el in b.elements for eid in el.evidence_ids}:
            raise ValueError('Every block evidence reference must support a content element')
    for d in plan.diagrams:
        if not set(d.evidence_ids) <= evidence:
            raise ValueError('Unknown diagram evidence')
        elements = unique(d.elements, 'diagram element')
        for edge in d.connections:
            if edge.source_element_id not in elements or edge.target_element_id not in elements:
                raise ValueError('Dangling diagram connection')
        for b in plan.blocks:
            for el in b.elements:
                if el.diagram_id == d.id and not set(d.evidence_ids) <= set(el.evidence_ids):
                    raise ValueError('Diagram evidence must be included on its content element')
    if used_diagrams != diagrams:
        raise ValueError('Unused diagram specification')
    excluded = [x.evidence_id for x in plan.excluded_evidence]
    if len(excluded) != len(set(excluded)) or not set(excluded) <= evidence:
        raise ValueError('Invalid exclusions')
    if covered & set(excluded):
        raise ValueError('Evidence cannot be both covered and excluded')
    if evidence != covered | set(excluded):
        raise ValueError(f'Unaccounted evidence: {sorted(evidence - covered - set(excluded))}')
