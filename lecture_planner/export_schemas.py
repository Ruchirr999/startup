"""Regenerate checked-in contracts: python -m lecture_planner.export_schemas."""
import json
from pathlib import Path
from .models import LectureEvidence, NoteBlock, Diagram, BlockPlan, Audit
from .block_records import BlockRecord, BlockRevision, EditRequest, EditProposal
from .output import RunResult
from .input_gate import Accessibility, InputAssessment

def main():
    target = Path(__file__).resolve().parents[1] / "schemas"
    target.mkdir(exist_ok=True)
    for model in (LectureEvidence, NoteBlock, Diagram, BlockPlan, Audit, BlockRecord, BlockRevision,
                  EditRequest, EditProposal, RunResult, Accessibility, InputAssessment):
        (target/f"{model.__name__}.schema.json").write_text(json.dumps(model.model_json_schema(), indent=2)+"\n")
if __name__ == "__main__":
    main()
