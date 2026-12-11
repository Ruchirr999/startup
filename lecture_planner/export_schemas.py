"""Regenerate the checked-in JSON contracts: python -m lecture_planner.export_schemas."""
import json
from pathlib import Path
from .models import LectureEvidence, NoteBlock, Diagram, BlockPlan, Audit


def main():
    target = Path(__file__).resolve().parents[1] / 'schemas'
    target.mkdir(exist_ok=True)
    for model in (LectureEvidence, NoteBlock, Diagram, BlockPlan, Audit):
        (target / f'{model.__name__}.schema.json').write_text(
            json.dumps(model.model_json_schema(), indent=2) + '\n')

if __name__ == '__main__':
    main()
