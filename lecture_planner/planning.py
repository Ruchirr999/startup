from .models import BlockPlan
from .validation import validate_plan


def validate_or_repair_plan(evidence, plan, client, raw_path=None):
    try:
        validate_plan(evidence, plan)
        return plan
    except ValueError as exc:
        problem = str(exc)
    if client is None:
        raise ValueError(problem)
    print(f'Repairing plan references (one attempt): {problem}', flush=True)
    repaired = client.generate(
        'Correct this block plan to satisfy the validation error. Preserve all learning content. '
        'Use ONLY evidence IDs present in the evidence data. Exclusions may only reference existing '
        'evidence IDs; source gaps or non-instructional time ranges belong in uncertainties, not exclusions. '
        'Every evidence ID must be covered or explicitly excluded, never both. Keep diagram and element '
        'references consistent. Return the complete corrected plan.\nERROR: ' + problem +
        '\nEVIDENCE:\n' + evidence.model_dump_json() + '\nPLAN:\n' + plan.model_dump_json(),
        BlockPlan, raw_path=raw_path)
    validate_plan(evidence, repaired)
    return repaired
