"""Department-local memory for explicit invoice catalog selections."""
from hashlib import sha256
import json

from .invoice_catalog import _candidate, _features, _label_key, _UNREADABLE


def source_key(draft, row):
    name = row.get('name')
    if not isinstance(name, str) or not _label_key(name) or _UNREADABLE.search(name):
        return None
    # Preserve printed identifiers, specifications, and units. Never use an
    # approximate text match to recall a past choice for a different line.
    fields = (draft.get('supplier_tax_id') or draft.get('supplier'),
              name, row.get('code'), row.get('unit'), row.get('country'),
              row.get('packaging'), row.get('additional_requisites'))
    normalized = [_label_key(str(value)) if value is not None else '' for value in fields]
    return sha256(json.dumps(normalized, ensure_ascii=False).encode()).hexdigest()


def memory_path(root, key):
    return root / '.catalog-memory' / key[:32] / key[32:]


def _verified_candidate(catalog, row, code):
    if not isinstance(code, str) or not code or catalog.code_status.get(code) == 'conflicting_code':
        return None
    for i in catalog._exact.get(_label_key(code), ()):
        entry = catalog._entries[i]
        if entry.record.code != code:
            continue
        _, _, dims = _features(row['name'])
        if not dims <= entry.dimensions:
            # If the invoice prints a size we cannot verify in the catalog,
            # keep the explicit choice in its own draft but don't reuse it.
            return None
        return i, catalog._record_versions[i]
    return None


def recalled_match(catalog, row, memory, doc_id):
    if not isinstance(memory, dict) or memory.get('document_id') == doc_id:
        return None
    match = _verified_candidate(catalog, row, memory.get('code'))
    if match is None or match[1] != memory.get('fingerprint'):
        return None
    candidate = _candidate(catalog, match[0], ['previously_confirmed_selection'])
    return {'status': 'remembered', 'candidates': [candidate]}


def confirmed_choices(catalog, old, new, doc_id, revision):
    previous = old['items']
    known = {(source_key(old, row), row.get('material_id')) for row in previous
             if row.get('material_status') == 'confirmed'}
    choices = {}
    conflicts = set()
    for index, row in enumerate(new['items']):
        code = row.get('material_id')
        if row.get('material_status') != 'confirmed' or not code:
            continue
        key = source_key(new, row)
        if key is not None:
            if key in choices and choices[key][0] != code:
                conflicts.add(key)
            choices.setdefault(key, (code, row, index))
    result = {}
    for key, (code, row, index) in choices.items():
        if key in conflicts or (key, code) in known:
            continue
        if index < len(previous) and previous[index].get('material_id') == code:
            # Editing row fields on a previously confirmed row is not the
            # same as confirming that choice for a different source identity.
            continue
        match = _verified_candidate(catalog, row, code)
        if match is not None:
            result[key] = {'code': code, 'fingerprint': match[1], 'document_id': doc_id, 'revision': revision}
    return result
