from lecture_planner.input_gate import InputAssessment,require_ready,InputRejected
from lecture_planner.math_quality import normalize_latex,check_math
from lecture_planner.models import LectureEvidence,BlockPlan
from pathlib import Path
import json
import pytest

@pytest.mark.parametrize('status',['inaccessible','not_educational','insufficient_content','unsupported'])
def test_input_rejection(status):
    with pytest.raises(InputRejected):require_ready(InputAssessment(status=status,reason='Unavailable',observed_subject=None,audio_usable=False,visuals_usable=False))

def test_empty_ready_rejected():
    with pytest.raises(InputRejected):require_ready(InputAssessment(status='ready',reason='No data',observed_subject=None,audio_usable=False,visuals_usable=False))

def test_visual_teaching_allowed():
    require_ready(InputAssessment(status='ready',reason='Explained diagram',observed_subject='Physics',audio_usable=False,visuals_usable=True))

def test_math_renders_and_rejects(tmp_path):
    x=json.loads((Path(__file__).parents[1]/'examples/demo.json').read_text())
    e=LectureEvidence.model_validate(x['evidence']);p=BlockPlan.model_validate(x['plan'])
    e.evidence[0].latex=r'\begin{bmatrix}V_1\\V_2\end{bmatrix}=\begin{bmatrix}Z_{11}&Z_{12}\\Z_{21}&Z_{22}\end{bmatrix}\begin{bmatrix}I_1\\I_2\end{bmatrix}'
    p.blocks[0].elements[0].latex=e.evidence[0].latex
    assert check_math(e,p,tmp_path)==[]
    p.blocks[0].elements[0].latex=r'\frac{1}{'
    assert check_math(e,p,tmp_path)
    p.blocks[0].elements[0].latex=r'\href{https://example.com}{x}'
    assert check_math(e,p,tmp_path)
    assert normalize_latex('$$V=IR$$')=='V=IR'
