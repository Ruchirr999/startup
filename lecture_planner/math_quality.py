"""Notation validation, not a proof of mathematical truth."""
import html,json,re,subprocess
from pathlib import Path
from .models import AuditIssue

PATTERN=re.compile(r'\$\$(.+?)\$\$|\$(.+?)\$|\\\[(.+?)\\\]|\\\((.+?)\\\)',re.S)

def normalize_latex(value):
    value=value.strip()
    for left,right in [('$$','$$'),('\\[','\\]'),('\\(','\\)'),('$','$')]:
        if value.startswith(left) and value.endswith(right):
            return value[len(left):-len(right)].strip()
    return value

def check_math(evidence,plan,run):
    entries=[]
    missing=[]
    for e in evidence.evidence:
        if e.latex:entries.append({'location':f'evidence:{e.id}','latex':normalize_latex(e.latex)})
    for b in plan.blocks:
        for el in b.elements:
            if el.kind=='equation' and not el.latex:
                missing.append(AuditIssue(severity='warning',description=f'Equation element {b.id}/{el.id} has no dedicated LaTeX formula; formatting requires review.',span=None,block_ids=[b.id]))
            if el.latex:entries.append({'location':f'block:{b.id}/{el.id}','latex':normalize_latex(el.latex)})
            for point in el.key_points + ([el.body_markdown] if el.body_markdown else []):
                for match in PATTERN.finditer(point):
                    entries.append({'location':f'block:{b.id}/{el.id}','latex':next(x for x in match.groups() if x is not None)})
    runner=Path(__file__).resolve().parents[1]/'math_renderer/render.cjs'
    try:
        output=subprocess.run(['node',str(runner)],input=json.dumps(entries),text=True,capture_output=True,timeout=30,check=True)
        results=json.loads(output.stdout)
    except (OSError,subprocess.SubprocessError,json.JSONDecodeError):
        results=[dict(e,status='not_checked',error='Math renderer unavailable') for e in entries]
    payload={'scope':'LaTeX syntax and safe rendering only; factual accuracy and source fidelity require review.','formulas':results,'missing_formula_fields':[x.model_dump(mode='json') for x in missing]}
    (run/'math-validation.json').write_text(json.dumps(payload,indent=2))
    body=['<!doctype html><html><meta charset="utf-8"><title>Equation review</title><body><h1>Equation review</h1><p>'+html.escape(payload['scope'])+'</p>']
    for e in results:
        body += ['<section><h2>'+html.escape(e['location'])+'</h2>',e.get('mathml','<pre>'+html.escape(e['latex'])+'</pre><p>'+html.escape(e.get('error',''))+'</p>'),'</section>']
    (run/'equations.html').write_text('\n'.join(body)+ '</body></html>')
    return missing + [AuditIssue(severity='warning',description=f"Math formatting {e['status']} at {e['location']}: {e.get('error','')}",span=None,block_ids=[]) for e in results if e['status']!='renderable']
