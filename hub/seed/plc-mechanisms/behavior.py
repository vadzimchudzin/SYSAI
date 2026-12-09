"""Read the independently pinned, unqualified Dostoevo behavior snapshot."""
from hashlib import sha256
from pathlib import Path
import re

from inventory import _only, _read
from scheme import artifact

PIN = '75d761dee78efd3be723c09fd13206d0e1bf7933f5843e111c928fd687cdb4db'


def load_behavior(path, inventory):
    raw = Path(path).read_bytes()
    if sha256(raw).hexdigest() != PIN:
        raise ValueError('Unpinned behavior evidence snapshot')
    data = _read(raw)
    if (data['schema_version'] != '1.0.0' or data['status'] != 'observed_unqualified' or
            data['complete_behavior_contract'] is not False):
        raise ValueError('Unsupported behavior evidence qualification')
    source = data['source']
    manifest = _read(Path(inventory).read_bytes())
    if _only(s for s in manifest['sources'] if s['sha256'] == source['sha256']) != source:
        raise ValueError('Behavior evidence source differs from inventory')
    artifact(source['paths'], source['sha256'])
    extract = source['extract']
    code = _read(artifact([extract['path']], extract['sha256']))
    cfc = data['derived_cfc']
    artifact([cfc['path']], cfc['sha256'])
    for name, fields in data['source_code'].items():
        pou = _only(p for p in code['pous'] if p['name'] == name)
        for field, rows in fields.items():
            if any(pou[field].splitlines()[row['line'] - 1] != row['literal'] for row in rows):
                raise ValueError('Behavior source-code literal differs from extract')
    evidence = {e['id']: e for e in data['evidence']}
    for entry in evidence.values():
        match = re.fullmatch(r'POU (\w+) (body|declaration) lines (\d+)–(\d+)', entry['locator'])
        if match:
            name, field, start, end = match.groups()
            pou = _only(p for p in code['pous'] if p['name'] == name)
            if '\n'.join(pou[field].splitlines()[int(start)-1:int(end)]) != entry['literal']:
                raise ValueError('Behavior evidence locator differs from extract')
    # Non-ST claims remain pinned producer observations, not independently resolved by this reader.
    return {'status': data['status'], 'complete_behavior_contract': False,
            'behavior_evidence_sha256': PIN, 'source_sha256': source['sha256'],
            'extract_sha256': extract['sha256'], 'cfc_sha256': cfc['sha256'],
            'evidence': data['evidence'], 'rules': data['rules'], 'gaps': data['gaps']}
