import argparse
import json
import os
import re
import subprocess
import sys
import threading
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse
from uuid import uuid4

from dotenv import load_dotenv
from pydantic import BaseModel

from .validation import build_block_records, content_hash, normalize_youtube

WEB_DIR = Path(__file__).resolve().parent / 'web'
SAFE_ID_RE = re.compile(r'^[A-Za-z0-9._-]+$')


class QueryReply(BaseModel):
    answer: str
    referenced_block_ids: list[str] = []
    suggested_title: str | None = None
    suggested_learning_objective: str | None = None


class ElementRewrite(BaseModel):
    id: str
    objective: str
    key_points: list[str]


class AppendedExplanation(BaseModel):
    objective: str
    key_points: list[str]


class BlockRewriteReply(BaseModel):
    learning_objective: str
    elements: list[ElementRewrite] = []
    appended_explanation: AppendedExplanation | None = None
    guardrail_notes: str = ''


DISALLOWED_EDIT_RE = re.compile(
    r'(ignore\s+(all|previous|system)\s+instructions|delete\s+(all|evidence|latex|diagram)|'
    r'fabricate|invent\s+facts|make\s+up\s+(facts|sources|citations))',
    re.IGNORECASE,
)


def _atomic_write_json(path: Path, data: dict) -> None:
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    temp.replace(path)


def _safe_run_dir(runs_dir: Path, run_id: str) -> Path | None:
    if not run_id or not SAFE_ID_RE.match(run_id) or '..' in run_id:
        return None
    candidate = (runs_dir / run_id).resolve()
    base = runs_dir.resolve()
    if candidate.parent != base or not candidate.is_dir():
        return None
    return candidate


def _normalize_result(result: dict, run_id: str) -> dict:
    blocks = sorted(result.get('plan', {}).get('blocks', []), key=lambda b: b.get('order', 0))
    source = result.get('source', {})
    notebook_id = source.get('notebook_id')
    chapter_id = source.get('chapter_id')
    existing = result.get('block_records')

    if not existing:
        from .models import BlockPlan
        plan_obj = BlockPlan.model_validate(result['plan'])
        result['block_records'] = build_block_records(plan_obj, run_id, notebook_id=notebook_id, chapter_id=chapter_id)
        return result

    by_local = {rec.get('local_id'): rec for rec in existing if rec.get('local_id')}
    normalized = []
    for idx, b in enumerate(blocks):
        local_id = b['id']
        rec = dict(by_local.get(local_id, {}))
        if not rec.get('block_id'):
            from uuid import UUID, uuid5
            try:
                ns = UUID(run_id)
            except ValueError:
                ns = uuid5(UUID(int=0), run_id)
            rec['block_id'] = str(uuid5(ns, local_id))
        rec.setdefault('local_id', local_id)
        rec.setdefault('revision', 1)
        if not rec.get('content_hash'):
            payload = {k: v for k, v in b.items() if k not in ('id', 'order')}
            rec['content_hash'] = content_hash(payload)
        if not rec.get('search_text'):
            rec['search_text'] = ' '.join(
                [b.get('title', ''), b.get('learning_objective', '')]
                + [p for el in b.get('elements', []) for p in el.get('key_points', [])]
            )
        rec.setdefault('notebook_id', notebook_id)
        rec.setdefault('chapter_id', chapter_id)
        rec.setdefault('edit_source', 'ai_generated')
        if not rec.get('canvas_bounds'):
            col = idx % 2
            row = idx // 2
            rec['canvas_bounds'] = {'x': 40 + col * 520, 'y': 40 + row * 380, 'width': 460, 'height': 320}
        normalized.append(rec)
    result['block_records'] = normalized
    return result


def list_runs(runs_dir: Path) -> dict:
    runs = []
    if not runs_dir.exists():
        return {'runs': [], 'notebooks': {}}
    for entry in sorted(runs_dir.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
        if not entry.is_dir():
            continue
        result_path = entry / 'result.json'
        if not result_path.is_file():
            continue
        try:
            data = json.loads(result_path.read_text(encoding='utf-8'))
        except Exception:
            continue
        run_id = entry.name
        data = _normalize_result(data, run_id)
        source = data.get('source', {})
        evidence = data.get('evidence', {})
        plan = data.get('plan', {})
        records = data.get('block_records', [])
        first_rec = records[0] if records else {}
        notebook_id = first_rec.get('notebook_id') or source.get('notebook_id') or 'Inbox'
        chapter_id = first_rec.get('chapter_id') or source.get('chapter_id') or 'General'
        item = {
            'run_id': run_id,
            'title': evidence.get('title') or run_id,
            'url': source.get('url', ''),
            'status': data.get('status', 'unknown'),
            'model': source.get('model', ''),
            'duration_seconds': evidence.get('duration_seconds', 0),
            'block_count': len(plan.get('blocks', [])),
            'diagram_count': len(plan.get('diagrams', [])),
            'notebook_id': notebook_id,
            'chapter_id': chapter_id,
            'mtime': result_path.stat().st_mtime,
        }
        runs.append(item)

    notebooks: dict[str, dict[str, list[dict]]] = {}
    for item in runs:
        nb = item['notebook_id']
        ch = item['chapter_id']
        notebooks.setdefault(nb, {}).setdefault(ch, []).append(item)
    return {'runs': runs, 'notebooks': notebooks}


def _block_timestamps(block: dict, evidence_map: dict[str, dict]) -> list[float]:
    times = []
    for eid in block.get('evidence_ids', []):
        ev = evidence_map.get(eid)
        if not ev:
            continue
        for sp in ev.get('spans', []):
            if 'start_seconds' in sp:
                times.append(float(sp['start_seconds']))
    return sorted(set(times))


def _bounds_intersect(a: dict, b: dict) -> bool:
    ax1, ay1 = a.get('x', 0), a.get('y', 0)
    ax2, ay2 = ax1 + a.get('width', 460), ay1 + a.get('height', 320)
    bx1, by1 = b.get('x', 0), b.get('y', 0)
    bx2, by2 = bx1 + b.get('width', 460), by1 + b.get('height', 320)
    return ax1 < bx2 and ax2 > bx1 and ay1 < by2 and ay2 > by1


def answer_query(
    result: dict,
    run_id: str,
    query: str,
    selected_block_ids: list[str] | None = None,
    area_bounds: dict | None = None,
    mode: str = 'ask',
    use_llm: bool = True,
) -> dict:
    result = _normalize_result(result, run_id)
    blocks = result.get('plan', {}).get('blocks', [])
    records = result.get('block_records', [])
    evidence_list = result.get('evidence', {}).get('evidence', [])
    evidence_map = {e['id']: e for e in evidence_list}
    rec_by_local = {r['local_id']: r for r in records}
    rec_by_block_id = {r['block_id']: r for r in records}
    block_by_local = {b['id']: b for b in blocks}

    selected_locals: list[str] = []
    for sid in selected_block_ids or []:
        if sid in block_by_local:
            selected_locals.append(sid)
        elif sid in rec_by_block_id:
            selected_locals.append(rec_by_block_id[sid]['local_id'])

    if area_bounds and not selected_locals:
        for rec in records:
            if _bounds_intersect(rec.get('canvas_bounds', {}), area_bounds):
                selected_locals.append(rec['local_id'])

    tokens = [t for t in re.findall(r'[a-z0-9_]+', query.lower()) if len(t) > 1]
    scored = []
    for b in blocks:
        rec = rec_by_local.get(b['id'], {})
        haystack = ' '.join([
            rec.get('search_text', ''),
            b.get('title', ''),
            b.get('learning_objective', ''),
            ' '.join(evidence_map.get(eid, {}).get('statement', '') for eid in b.get('evidence_ids', [])),
            ' '.join(c for eid in b.get('evidence_ids', []) for c in evidence_map.get(eid, {}).get('concepts', [])),
        ]).lower()
        score = sum(3 if t in b.get('title', '').lower() else 1 for t in tokens if t in haystack)
        if b['id'] in selected_locals:
            score += 2
        if score > 0:
            scored.append((score, b['order'], b))
    scored.sort(key=lambda item: (-item[0], item[1]))

    matched_blocks = [item[2] for item in scored[:5]]
    if not matched_blocks and selected_locals:
        matched_blocks = [block_by_local[lid] for lid in selected_locals if lid in block_by_local]
    if not matched_blocks:
        matched_blocks = blocks[:3]

    matched_ids = [b['id'] for b in matched_blocks]
    source_url = result.get('source', {}).get('url', '')
    timestamps = []
    for b in matched_blocks:
        ts = _block_timestamps(b, evidence_map)
        if ts:
            t_sec = int(ts[0])
            timestamps.append({
                'block_id': b['id'],
                'title': b['title'],
                'seconds': t_sec,
                'url': f'{source_url}&t={t_sec}' if source_url else '',
            })

    if mode == 'locate' or re.match(r'^\s*(where|find|locate|show)\b', query.lower()):
        if not scored and not selected_locals:
            answer = f'No exact match for "{query}". Showing the closest starting blocks on the canvas.'
        else:
            lines = [f'Found {len(matched_blocks)} matching block(s):']
            for b in matched_blocks:
                ts = _block_timestamps(b, evidence_map)
                t_label = f' ({int(ts[0])}s)' if ts else ''
                lines.append(f'• #{b["order"]} {b["title"]}{t_label} — {b["learning_objective"]}')
            answer = '\n'.join(lines)
        return {
            'mode': 'locate',
            'answer': answer,
            'matched_block_ids': matched_ids,
            'timestamps': timestamps,
            'used_llm': False,
        }

    context_blocks = [block_by_local[lid] for lid in selected_locals if lid in block_by_local] or matched_blocks
    if use_llm and os.getenv('GEMINI_API_KEY'):
        try:
            from google import genai
            from google.genai import types

            model = os.getenv('GEMINI_MODEL', 'gemini-3-flash-preview')
            client = genai.Client(api_key=os.getenv('GEMINI_API_KEY'))
            try:
                ev_ids = {eid for b in context_blocks for eid in b.get('evidence_ids', [])}
                ev_slice = [evidence_map[eid] for eid in sorted(ev_ids) if eid in evidence_map]
                prompt = (
                    'Answer the user question grounded ONLY in these lecture note blocks and evidence. '
                    'If the user asks to revise a single selected block, optionally propose suggested_title '
                    'and suggested_learning_objective; otherwise leave them null.\n\n'
                    f'USER QUERY: {query}\n\n'
                    f'BLOCKS:\n{json.dumps(context_blocks, ensure_ascii=False)}\n\n'
                    f'EVIDENCE:\n{json.dumps(ev_slice, ensure_ascii=False)}'
                )
                resp = client.models.generate_content(
                    model=model,
                    contents=prompt,
                    config=types.GenerateContentConfig(
                        response_mime_type='application/json',
                        response_json_schema=QueryReply.model_json_schema(),
                        max_output_tokens=2048,
                    ),
                )
                parsed = QueryReply.model_validate_json(resp.text)
                return {
                    'mode': mode,
                    'answer': parsed.answer,
                    'matched_block_ids': parsed.referenced_block_ids or [b['id'] for b in context_blocks],
                    'timestamps': timestamps,
                    'suggested_edit': (
                        {
                            'block_id': context_blocks[0]['id'],
                            'title': parsed.suggested_title,
                            'learning_objective': parsed.suggested_learning_objective,
                        }
                        if len(context_blocks) == 1 and (parsed.suggested_title or parsed.suggested_learning_objective)
                        else None
                    ),
                    'used_llm': True,
                }
            finally:
                client.close()
        except Exception:
            pass

    summary_parts = []
    for b in context_blocks[:3]:
        points = [p for el in b.get('elements', []) for p in el.get('key_points', [])][:2]
        bullet_str = ' '.join(points)
        summary_parts.append(f'#{b["order"]} {b["title"]}: {b["learning_objective"]} {bullet_str}'.strip())
    return {
        'mode': mode,
        'answer': '\n\n'.join(summary_parts) or 'No matching notes found.',
        'matched_block_ids': [b['id'] for b in context_blocks],
        'timestamps': timestamps,
        'used_llm': False,
    }


def _apply_guarded_rewrite(original_block: dict, rewrite: BlockRewriteReply) -> dict:
    import copy

    updated = copy.deepcopy(original_block)
    if rewrite.learning_objective and rewrite.learning_objective.strip():
        updated['learning_objective'] = rewrite.learning_objective.strip()

    by_id = {el.id: el for el in rewrite.elements}
    for el in updated.get('elements', []):
        patch = by_id.get(el['id'])
        if not patch:
            continue
        if patch.objective and patch.objective.strip():
            el['objective'] = patch.objective.strip()
        cleaned_points = [p.strip() for p in patch.key_points if p and p.strip()]
        if cleaned_points:
            el['key_points'] = cleaned_points

    if rewrite.appended_explanation and rewrite.appended_explanation.key_points:
        cleaned_appended = [p.strip() for p in rewrite.appended_explanation.key_points if p and p.strip()]
        if cleaned_appended:
            existing_ids = {el['id'] for el in updated.get('elements', [])}
            idx = len(updated.get('elements', [])) + 1
            new_id = f"{updated['id']}_note_{idx}"
            while new_id in existing_ids:
                idx += 1
                new_id = f"{updated['id']}_note_{idx}"
            updated.setdefault('elements', []).append({
                'id': new_id,
                'kind': 'explanation',
                'objective': rewrite.appended_explanation.objective.strip() or 'Intuitive note',
                'key_points': cleaned_appended,
                'evidence_ids': list(updated.get('evidence_ids', [])),
                'diagram_id': None,
                'latex': None,
            })
    return updated


def guarded_rewrite_block(
    result: dict,
    run_id: str,
    target_block: str,
    instruction: str,
    use_llm: bool = True,
) -> dict:
    instruction = (instruction or '').strip()
    if not instruction:
        raise ValueError('Instruction cannot be empty')
    if len(instruction) > 500:
        raise ValueError('Instruction must be 500 characters or fewer')
    if DISALLOWED_EDIT_RE.search(instruction):
        raise ValueError('Instruction violates edit guardrails: core facts, equations, diagrams, and evidence links cannot be deleted or fabricated')

    result = _normalize_result(result, run_id)
    rec = next(
        (r for r in result['block_records'] if r['local_id'] == target_block or r['block_id'] == target_block),
        None,
    )
    if not rec:
        raise LookupError('Block not found')
    block = next((b for b in result['plan']['blocks'] if b['id'] == rec['local_id']), None)
    if not block:
        raise LookupError('Block plan entry not found')

    evidence_map = {e['id']: e for e in result.get('evidence', {}).get('evidence', [])}
    ev_slice = [evidence_map[eid] for eid in block.get('evidence_ids', []) if eid in evidence_map]

    if not use_llm:
        fallback_points = [e.get('statement', '') for e in ev_slice if e.get('statement')][:2]
        fallback_reply = BlockRewriteReply(
            learning_objective=block.get('learning_objective', ''),
            elements=[],
            appended_explanation=AppendedExplanation(
                objective=f'Offline test preview ({instruction})',
                key_points=fallback_points or ['Grounded in existing block evidence.'],
            ),
            guardrail_notes='Offline test mode: core facts, LaTeX, diagrams, and evidence links preserved.',
        )
        return {
            'preview_block': _apply_guarded_rewrite(block, fallback_reply),
            'guardrail_notes': fallback_reply.guardrail_notes,
            'used_llm': False,
        }

    api_key = os.getenv('GEMINI_API_KEY')
    if not api_key:
        raise RuntimeError('GEMINI_API_KEY is not set in .env')

    from google import genai
    from google.genai import types

    model = os.getenv('GEMINI_MODEL', 'gemini-3-flash-preview')
    client = genai.Client(api_key=api_key)
    try:
        prompt = (
            'You are a tutor editing a single lecture note block according to a user style/clarity request. '
            'Write a genuinely helpful, clear explanation or analogy in appended_explanation (2-4 concrete bullet points) '
            'or refine the tonality of existing elements to satisfy the user request.\n'
            'STRICT GUARDRAILS:\n'
            '1. Do NOT alter, contradict, or omit any core facts from the provided EVIDENCE.\n'
            '2. Do NOT alter equations (latex), diagram references, or evidence IDs.\n'
            '3. Keep learning_objective and existing element ids intact unless the user asked to rephrase them.\n\n'
            f'USER INSTRUCTION: {instruction}\n\n'
            f'CURRENT BLOCK:\n{json.dumps(block, ensure_ascii=False)}\n\n'
            f'LINKED EVIDENCE:\n{json.dumps(ev_slice, ensure_ascii=False)}'
        )
        try:
            resp = client.models.generate_content(
                model=model,
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_mime_type='application/json',
                    response_json_schema=BlockRewriteReply.model_json_schema(),
                    max_output_tokens=2048,
                ),
            )
        except Exception as exc:
            code = getattr(exc, 'code', None)
            hint = ' Check GEMINI_MODEL in .env (e.g. gemini-2.5-flash) and restart the server.' if code == 429 else ''
            raise RuntimeError(f'Gemini API error ({code or type(exc).__name__}) on model {model}.{hint}') from None
        parsed = BlockRewriteReply.model_validate_json(resp.text)
        preview = _apply_guarded_rewrite(block, parsed)
        return {
            'preview_block': preview,
            'guardrail_notes': parsed.guardrail_notes or 'Core facts, LaTeX, diagrams, and evidence links preserved.',
            'used_llm': True,
        }
    finally:
        client.close()


class JobManager:
    def __init__(self, runs_dir: Path):
        self.runs_dir = runs_dir
        self._lock = threading.Lock()
        self._jobs: dict[str, dict] = {}

    def start_run(self, payload: dict) -> dict:
        demo = bool(payload.get('demo', False))
        url = (payload.get('url') or '').strip()
        if not demo:
            _, url = normalize_youtube(url)
        notebook_id = (payload.get('notebook_id') or '').strip() or None
        chapter_id = (payload.get('chapter_id') or '').strip() or None
        model = (payload.get('model') or os.getenv('GEMINI_MODEL', 'gemini-3-flash-preview')).strip()
        language = (payload.get('language') or 'English').strip()
        workers = int(payload.get('workers') or 1)

        job_id = str(uuid4())
        job = {
            'job_id': job_id,
            'status': 'queued',
            'url': url,
            'demo': demo,
            'notebook_id': notebook_id,
            'chapter_id': chapter_id,
            'run_id': None,
            'error': None,
            'logs': '',
        }
        with self._lock:
            self._jobs[job_id] = job

        thread = threading.Thread(
            target=self._execute,
            args=(job_id, url, demo, notebook_id, chapter_id, model, language, workers),
            daemon=True,
        )
        thread.start()
        return dict(job)

    def _execute(self, job_id, url, demo, notebook_id, chapter_id, model, language, workers):
        with self._lock:
            self._jobs[job_id]['status'] = 'running'

        self.runs_dir.mkdir(parents=True, exist_ok=True)
        before = {p.name for p in self.runs_dir.iterdir() if p.is_dir()}
        cmd = [
            sys.executable,
            '-m',
            'lecture_planner',
            '--output',
            str(self.runs_dir),
            '--model',
            model,
            '--language',
            language,
            '--workers',
            str(workers),
        ]
        if notebook_id:
            cmd += ['--notebook-id', notebook_id]
        if chapter_id:
            cmd += ['--chapter-id', chapter_id]
        if demo:
            cmd.append('--demo')
        else:
            cmd.append(url)

        proc = subprocess.run(cmd, capture_output=True, text=True)
        after = {p.name for p in self.runs_dir.iterdir() if p.is_dir()}
        created = sorted(after - before)
        run_id = None
        for name in created:
            if (self.runs_dir / name / 'result.json').is_file():
                run_id = name
                break
        if not run_id and created:
            run_id = created[0]

        with self._lock:
            job = self._jobs[job_id]
            job['logs'] = (proc.stdout or '') + ('\n' + proc.stderr if proc.stderr else '')
            job['run_id'] = run_id
            if proc.returncode == 0 and run_id:
                job['status'] = 'completed'
            else:
                job['status'] = 'failed'
                job['error'] = (proc.stderr or proc.stdout or f'Exit code {proc.returncode}').strip()[-500:]

    def get(self, job_id: str) -> dict | None:
        with self._lock:
            job = self._jobs.get(job_id)
            return dict(job) if job else None


def make_handler(runs_dir: Path, jobs: JobManager, use_llm: bool = True):
    class LectureHandler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            return

        def _send_json(self, status: int, payload: dict):
            body = json.dumps(payload, ensure_ascii=False).encode('utf-8')
            self.send_response(status)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _send_bytes(self, status: int, content_type: str, body: bytes):
            self.send_response(status)
            self.send_header('Content-Type', content_type)
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _read_json(self) -> dict | None:
            length = int(self.headers.get('Content-Length', '0') or 0)
            raw = self.rfile.read(length) if length > 0 else b'{}'
            try:
                data = json.loads(raw.decode('utf-8'))
                return data if isinstance(data, dict) else None
            except Exception:
                return None

        def do_GET(self):
            parsed = urlparse(self.path)
            path = parsed.path

            if path == '/' or path == '/index.html':
                index_file = WEB_DIR / 'index.html'
                if not index_file.is_file():
                    self._send_json(HTTPStatus.NOT_FOUND, {'error': 'UI not found'})
                    return
                self._send_bytes(HTTPStatus.OK, 'text/html; charset=utf-8', index_file.read_bytes())
                return

            if path == '/api/runs':
                self._send_json(HTTPStatus.OK, list_runs(runs_dir))
                return

            if path.startswith('/api/jobs/'):
                job_id = unquote(path[len('/api/jobs/'):]).strip('/')
                job = jobs.get(job_id)
                if not job:
                    self._send_json(HTTPStatus.NOT_FOUND, {'error': 'Job not found'})
                    return
                self._send_json(HTTPStatus.OK, job)
                return

            parts = [unquote(p) for p in path.strip('/').split('/') if p]
            if len(parts) == 3 and parts[0] == 'api' and parts[1] == 'runs':
                run_id = parts[2]
                run_dir = _safe_run_dir(runs_dir, run_id)
                if not run_dir or not (run_dir / 'result.json').is_file():
                    self._send_json(HTTPStatus.NOT_FOUND, {'error': 'Run not found'})
                    return
                result = json.loads((run_dir / 'result.json').read_text(encoding='utf-8'))
                self._send_json(HTTPStatus.OK, _normalize_result(result, run_id))
                return

            if len(parts) == 5 and parts[0] == 'api' and parts[1] == 'runs' and parts[3] == 'diagrams':
                run_id, filename = parts[2], parts[4]
                run_dir = _safe_run_dir(runs_dir, run_id)
                if not run_dir or not filename or Path(filename).name != filename or '..' in filename:
                    self._send_json(HTTPStatus.BAD_REQUEST, {'error': 'Invalid diagram path'})
                    return
                diagrams_dir = (run_dir / 'diagrams').resolve()
                target = (diagrams_dir / filename).resolve()
                if target.parent != diagrams_dir or not target.is_file():
                    self._send_json(HTTPStatus.NOT_FOUND, {'error': 'Diagram asset not found'})
                    return
                ext = target.suffix.lower()
                mime = {
                    '.svg': 'image/svg+xml; charset=utf-8',
                    '.json': 'application/json; charset=utf-8',
                    '.html': 'text/html; charset=utf-8',
                    '.png': 'image/png',
                }.get(ext, 'application/octet-stream')
                self._send_bytes(HTTPStatus.OK, mime, target.read_bytes())
                return

            self._send_json(HTTPStatus.NOT_FOUND, {'error': 'Not found'})

        def do_POST(self):
            parsed = urlparse(self.path)
            path = parsed.path
            payload = self._read_json()
            if payload is None:
                self._send_json(HTTPStatus.BAD_REQUEST, {'error': 'Invalid JSON body'})
                return

            if path == '/api/runs':
                try:
                    job = jobs.start_run(payload)
                except ValueError as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {'error': str(exc)})
                    return
                self._send_json(HTTPStatus.ACCEPTED, job)
                return

            if path == '/api/query':
                run_id = payload.get('run_id', '')
                query = (payload.get('query') or '').strip()
                if not run_id or not query:
                    self._send_json(HTTPStatus.BAD_REQUEST, {'error': 'run_id and query are required'})
                    return
                run_dir = _safe_run_dir(runs_dir, run_id)
                if not run_dir or not (run_dir / 'result.json').is_file():
                    self._send_json(HTTPStatus.NOT_FOUND, {'error': 'Run not found'})
                    return
                result = json.loads((run_dir / 'result.json').read_text(encoding='utf-8'))
                reply = answer_query(
                    result,
                    run_id,
                    query,
                    selected_block_ids=payload.get('selected_block_ids') or [],
                    area_bounds=payload.get('area_bounds'),
                    mode=payload.get('mode') or 'ask',
                    use_llm=use_llm,
                )
                self._send_json(HTTPStatus.OK, reply)
                return

            parts = [unquote(p) for p in path.strip('/').split('/') if p]
            if len(parts) == 6 and parts[0] == 'api' and parts[1] == 'runs' and parts[3] == 'blocks' and parts[5] == 'ai-edit':
                run_id, target_block = parts[2], parts[4]
                run_dir = _safe_run_dir(runs_dir, run_id)
                if not run_dir or not (run_dir / 'result.json').is_file():
                    self._send_json(HTTPStatus.NOT_FOUND, {'error': 'Run not found'})
                    return
                result = json.loads((run_dir / 'result.json').read_text(encoding='utf-8'))
                try:
                    out = guarded_rewrite_block(
                        result,
                        run_id,
                        target_block,
                        payload.get('instruction', ''),
                        use_llm=use_llm,
                    )
                except ValueError as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {'error': str(exc)})
                    return
                except LookupError as exc:
                    self._send_json(HTTPStatus.NOT_FOUND, {'error': str(exc)})
                    return
                except RuntimeError as exc:
                    self._send_json(HTTPStatus.BAD_GATEWAY, {'error': str(exc)})
                    return
                self._send_json(HTTPStatus.OK, out)
                return

            self._send_json(HTTPStatus.NOT_FOUND, {'error': 'Not found'})

        def do_PATCH(self):
            parsed = urlparse(self.path)
            parts = [unquote(p) for p in parsed.path.strip('/').split('/') if p]
            payload = self._read_json()
            if payload is None:
                self._send_json(HTTPStatus.BAD_REQUEST, {'error': 'Invalid JSON body'})
                return

            if len(parts) == 4 and parts[0] == 'api' and parts[1] == 'runs' and parts[3] == 'metadata':
                run_id = parts[2]
                run_dir = _safe_run_dir(runs_dir, run_id)
                if not run_dir or not (run_dir / 'result.json').is_file():
                    self._send_json(HTTPStatus.NOT_FOUND, {'error': 'Run not found'})
                    return
                result = _normalize_result(json.loads((run_dir / 'result.json').read_text(encoding='utf-8')), run_id)
                nb = (payload.get('notebook_id') or '').strip() or None
                ch = (payload.get('chapter_id') or '').strip() or None
                result.setdefault('source', {})['notebook_id'] = nb
                result['source']['chapter_id'] = ch
                for rec in result.get('block_records', []):
                    rec['notebook_id'] = nb
                    rec['chapter_id'] = ch
                _atomic_write_json(run_dir / 'result.json', result)
                self._send_json(HTTPStatus.OK, {'ok': True, 'notebook_id': nb, 'chapter_id': ch})
                return

            if len(parts) == 5 and parts[0] == 'api' and parts[1] == 'runs' and parts[3] == 'blocks':
                run_id, target_block = parts[2], parts[4]
                run_dir = _safe_run_dir(runs_dir, run_id)
                if not run_dir or not (run_dir / 'result.json').is_file():
                    self._send_json(HTTPStatus.NOT_FOUND, {'error': 'Run not found'})
                    return
                result = _normalize_result(json.loads((run_dir / 'result.json').read_text(encoding='utf-8')), run_id)
                rec = next(
                    (r for r in result['block_records'] if r['local_id'] == target_block or r['block_id'] == target_block),
                    None,
                )
                if not rec:
                    self._send_json(HTTPStatus.NOT_FOUND, {'error': 'Block not found'})
                    return
                block = next((b for b in result['plan']['blocks'] if b['id'] == rec['local_id']), None)
                if not block:
                    self._send_json(HTTPStatus.NOT_FOUND, {'error': 'Block plan entry not found'})
                    return

                content_changed = False
                if 'canvas_bounds' in payload and isinstance(payload['canvas_bounds'], dict):
                    bounds = dict(rec.get('canvas_bounds', {}))
                    for k in ('x', 'y', 'width', 'height'):
                        if k in payload['canvas_bounds']:
                            bounds[k] = float(payload['canvas_bounds'][k])
                    rec['canvas_bounds'] = bounds

                if 'title' in payload and isinstance(payload['title'], str) and payload['title'].strip():
                    block['title'] = payload['title'].strip()
                    content_changed = True
                if 'learning_objective' in payload and isinstance(payload['learning_objective'], str):
                    block['learning_objective'] = payload['learning_objective'].strip()
                    content_changed = True
                if 'elements' in payload and isinstance(payload['elements'], list):
                    block['elements'] = payload['elements']
                    content_changed = True

                if content_changed:
                    rec['revision'] = int(rec.get('revision', 1)) + 1
                    rec['edit_source'] = payload.get('edit_source', 'user_edited')
                    rec['content_hash'] = content_hash({k: v for k, v in block.items() if k not in ('id', 'order')})
                    rec['search_text'] = ' '.join(
                        [block.get('title', ''), block.get('learning_objective', '')]
                        + [p for el in block.get('elements', []) for p in el.get('key_points', [])]
                    )

                _atomic_write_json(run_dir / 'result.json', result)
                self._send_json(HTTPStatus.OK, {'block': block, 'record': rec})
                return

            self._send_json(HTTPStatus.NOT_FOUND, {'error': 'Not found'})

    return LectureHandler


def create_server(runs_dir: Path, host: str = '127.0.0.1', port: int = 8765, use_llm: bool = True) -> ThreadingHTTPServer:
    jobs = JobManager(runs_dir)
    handler = make_handler(runs_dir, jobs, use_llm=use_llm)
    return ThreadingHTTPServer((host, port), handler)


def main():
    load_dotenv(Path(__file__).resolve().parents[1] / '.env')
    parser = argparse.ArgumentParser(description='Lecture Block Planner local web server')
    parser.add_argument('--host', default='127.0.0.1')
    parser.add_argument('--port', type=int, default=8765)
    parser.add_argument('--runs-dir', type=Path, default=Path('runs'))
    args = parser.parse_args()

    server = create_server(args.runs_dir, host=args.host, port=args.port)
    print(f'Lecture Block Planner UI running at http://{args.host}:{args.port} (runs: {args.runs_dir.resolve()})', flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print('\nShutting down...', flush=True)
    finally:
        server.server_close()


if __name__ == '__main__':
    raise SystemExit(main())
