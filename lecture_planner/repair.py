import copy
from .models import Span

def clean_timestamps(payload):
    """Remove unusable timestamps without inventing replacements; retain content."""
    data = copy.deepcopy(payload)
    warnings = []
    duration = data.get('duration_seconds', float('inf'))
    def valid(span):
        try:
            return Span.model_validate(span).end_seconds <= duration
        except (ValueError, TypeError):
            return False
    def visit(node, path='root'):
        if isinstance(node, dict):
            if 'span' in node and node['span'] is not None and not valid(node['span']):
                warnings.append(f"Unresolved timestamp at {path}: {node['span']}")
                node['span'] = None
            if 'spans' in node and isinstance(node['spans'], list):
                original = node['spans']
                node['spans'] = [s for s in original if valid(s)]
                if len(original) != len(node['spans']):
                    message = f'Unresolved source timestamp at {path}; source timing requires review.'
                    warnings.append(message)
                    node['uncertainty'] = message
            for key, value in list(node.items()):
                visit(value, f'{path}.{key}')
        elif isinstance(node, list):
            for i, item in enumerate(node): visit(item, f'{path}[{i}]')
    visit(data)
    if warnings and 'unexamined_or_unclear' in data:
        data['unexamined_or_unclear'].append({'span': None, 'reason': '; '.join(warnings)})
    if warnings and 'issues' in data:
        data['issues'].append({'severity':'warning','description':'; '.join(warnings),'span':None,'block_ids':[]})
    return data, warnings
