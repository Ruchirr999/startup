import argparse
import json
import os
import sys
from pathlib import Path
from uuid import uuid4
from dotenv import load_dotenv
from .models import LectureEvidence, BlockPlan, Audit
from .input_gate import InputAssessment, InputRejected, fetch_youtube_duration, preflight_youtube, require_ready
from .math_quality import check_math
from .diagrams import export_diagrams
from .validation import normalize_youtube, validate_evidence, validate_plan, validate_audit, normalize_audit, build_block_records
from .prompts import EXTRACT, PLAN, AUDIT
from .planning import validate_or_repair_plan


def save(path, data):
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + '\n')
    temp.replace(path)


def report(url, lecture, plan, status, audit):
    lines = [f'# {lecture.title}', '', f'Source: {url}', f'Status: {status}', '',
             'This is an AI-generated block blueprint. Completeness and timestamps require human review.', '']
    for b in sorted(plan.blocks, key=lambda x: x.order):
        lines += [f'## {b.order}. {b.title}', b.learning_objective, '']
        for el in b.elements:
            lines += [f'**{el.kind}: {el.objective}**']
            if el.latex: lines += ['', '$$', el.latex, '$$', '']
            lines += [f'- {p}' for p in el.key_points]
        ev = [e for e in lecture.evidence if e.id in b.evidence_ids]
        start = min((s.start_seconds for e in ev for s in e.spans), default=None)
        lines += ['', (f'[Source at {int(start)}s]({url}&t={int(start)})' if start is not None else 'Source timestamp unresolved — review required'), f'Evidence: {", ".join(b.evidence_ids)}', '']
    lines += ['## Diagram requirements', *[f'- {d.id}: {d.purpose}; unresolved: {d.unresolved_details}' for d in plan.diagrams], '',
              '## Coverage review', audit.coverage_assessment, *[f'- {i.severity}: {i.description}' for i in audit.issues]]
    return '\n'.join(lines) + '\n'


def main():
    load_dotenv(Path(__file__).resolve().parents[1] / '.env')
    parser = argparse.ArgumentParser(description='YouTube lecture → evidence → note block blueprint')
    parser.add_argument('url', nargs='?')
    parser.add_argument('--model', default=os.getenv('GEMINI_MODEL', 'gemini-3-flash-preview'))
    parser.add_argument('--language', default='English')
    parser.add_argument('--output', type=Path, default=Path('runs'))
    parser.add_argument('--resume', type=Path, help='Resume a failed run using its persisted checkpoints')
    parser.add_argument('--notebook-id', default=None, help='Optional notebook ID for block_records')
    parser.add_argument('--chapter-id', default=None, help='Optional chapter ID for block_records')
    parser.add_argument('--workers', type=int, default=int(os.getenv('LECTURE_SEGMENT_WORKERS', '1')), help='Concurrent segment workers for long lectures')
    parser.add_argument('--demo', action='store_true', help='Offline synthetic example; never calls Gemini')
    args = parser.parse_args()
    client = None
    run = None
    try:
        url_input = args.url or ('https://www.youtube.com/watch?v=DEMO0000000' if args.demo else '')
        video_id, url = normalize_youtube(url_input)
        if args.resume:
            manifest = json.loads((args.resume / 'manifest.json').read_text())
            if manifest.get('config', {}).get('pipeline_version') == 'segmented-1':
                from .segmented import run_segmented
                return run_segmented(url, manifest['config']['duration_seconds'], model=args.model,
                                     language=args.language, output=args.output, resume=args.resume,
                                     notebook_id=args.notebook_id, chapter_id=args.chapter_id, workers=args.workers)
        elif not args.demo:
            actual_duration = fetch_youtube_duration(url)
            if actual_duration and actual_duration > 360:
                print(f'Lecture duration {int(actual_duration)}s > 360s; routing to segmented pipeline', flush=True)
                from .segmented import run_segmented
                return run_segmented(url, actual_duration, model=args.model, language=args.language,
                                     output=args.output, notebook_id=args.notebook_id, chapter_id=args.chapter_id, workers=args.workers)
        config = {'schema_version': '1.0', 'pipeline_version': '1.0', 'video_id': video_id,
                  'url': url, 'model': args.model, 'language': args.language, 'demo': args.demo}
        if not args.demo:
            from .provider import Gemini
            client = Gemini(args.model)
        if args.resume:
            if manifest['config'] != config:
                raise ValueError('Resume configuration differs; supply the original URL, model, language and demo setting')
            run = args.resume
        else:
            run = args.output / str(uuid4())
            run.mkdir(parents=True)
            manifest = {'run_id': run.name, 'config': config, 'status': 'created', 'completed_calls': []}
        save(run / 'manifest.json', manifest)
        fixture = json.loads((Path(__file__).resolve().parents[1] / 'examples/demo.json').read_text()) if args.demo else None

        def stage(name, schema, prompt, check=None, video=False):
            manifest['status'] = name
            save(run / 'manifest.json', manifest)
            path = run / f'{name}.json'
            if path.exists():
                print(f'Reusing {name}', flush=True)
                result = schema.model_validate_json(path.read_text())
                if check:
                    try:
                        check(result)
                    except ValueError as exc:
                        raise ValueError(f'{exc}. Delete {path} and resume to regenerate it') from None
                return result
            print(f'Running {name}', flush=True)
            usage_start = len(client.usage) if client else 0
            result = schema.model_validate(fixture[name]) if fixture else client.generate(prompt, schema, url if video else None, raw_path=run / f"{name}.raw.json")
            if check:
                try:
                    check(result)
                except ValueError:
                    save(run / f'{name}.rejected.json', result.model_dump(mode='json'))
                    raise
            save(path, result.model_dump(mode='json'))
            if client:
                manifest['completed_calls'].append({'stage': name, 'usage': client.usage[usage_start:]})
            save(run / 'manifest.json', manifest)
            return result

        if not args.demo:
            manifest['status'] = 'input-assessment'
            save(run / 'manifest.json', manifest)
            assessment_path = run / 'input-assessment.json'
            if assessment_path.exists():
                print('Reusing input-assessment', flush=True)
                assessment = InputAssessment.model_validate_json(assessment_path.read_text())
            else:
                print('Running input-assessment (oEmbed preflight)', flush=True)
                assessment = preflight_youtube(url)
                save(assessment_path, assessment.model_dump(mode='json'))
            require_ready(assessment)
        evidence = stage('evidence', LectureEvidence, EXTRACT + '\nOutput language: ' + args.language, check=validate_evidence, video=True)
        plan = stage('plan', BlockPlan, PLAN + '\nOutput language: ' + args.language + '\nSOURCE DATA:\n' + evidence.model_dump_json())
        usage_start = len(client.usage) if client else 0
        validated_plan = validate_or_repair_plan(evidence, plan, client, run / 'plan.validation-repair.raw.json')
        if validated_plan is not plan:
            save(run / 'plan.before-validation-repair.json', plan.model_dump(mode='json'))
            plan = validated_plan
            save(run / 'plan.json', plan.model_dump(mode='json'))
            manifest['completed_calls'].append({'stage':'plan_validation_repair', 'usage':client.usage[usage_start:]})
            save(run / 'manifest.json', manifest)
        def check_audit(a):
            normalize_audit(a, plan, evidence.duration_seconds)
            validate_audit(evidence, plan, a)
        audit = stage('audit', Audit, AUDIT + '\nEVIDENCE:\n' + evidence.model_dump_json() + '\nPLAN:\n' + plan.model_dump_json(),
                      check=check_audit, video=True)
        audit.issues.extend(check_math(evidence, plan, run))
        needs_review = (bool(audit.issues)
                        or bool(evidence.unexamined_or_unclear) or bool(plan.uncertainties)
                        or any(e.uncertainty for e in evidence.evidence)
                        or any(d.unresolved_details for d in plan.diagrams)
                        or bool(plan.excluded_evidence))
        status = 'demo' if args.demo else ('needs_review' if needs_review else 'draft_ready_for_human_review')
        result = {'schema_version': '1.0', 'status': status, 'source': config,
                  'evidence': evidence.model_dump(mode='json'), 'plan': plan.model_dump(mode='json'),
                  'audit': audit.model_dump(mode='json'),
                  'block_records': build_block_records(plan, manifest['run_id'], args.notebook_id, args.chapter_id)}
        result['diagram_assets'] = export_diagrams(plan, evidence, url, run, client)
        if not args.demo and result['diagram_assets']:
            status='needs_review'
            result['status']=status
        save(run / 'result.json', result)
        (run / 'blocks.md').write_text(report(url, evidence, plan, status, audit) + '\n[Open generated diagrams](diagrams/index.html)\n')
        manifest['status'] = status
        save(run / 'manifest.json', manifest)
        print(f'\n{len(plan.blocks)} blocks; {len(plan.diagrams)} diagrams; status: {status}')
        for b in sorted(plan.blocks, key=lambda b: b.order):
            print(f'{b.order}. {b.title} — {b.learning_objective}')
        print(f'\nSaved to {run.resolve()}')
        return 0
    except (Exception, KeyboardInterrupt) as exc:
        if run and (run / 'manifest.json').exists():
            # Read the current manifest to preserve completed stage metadata.
            current = json.loads((run / 'manifest.json').read_text())
            current['status'] = exc.status if isinstance(exc, InputRejected) else 'failed'
            save(run / 'manifest.json', current)
        print(f'Error: {exc if not isinstance(exc, KeyboardInterrupt) else "Interrupted"}', file=sys.stderr)
        return 1
    finally:
        if client:
            client.close()

if __name__ == '__main__':
    raise SystemExit(main())
