"""Trusted operator evidence for a canonical, source-bound PLC binding graph."""
import hashlib
import json
import os
from pathlib import Path

import plcmechanisms


class EvidenceError(ValueError):
    pass


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise EvidenceError('Duplicate operator evidence key')
        result[key] = value
    return result


def _pinned(name):
    path, pin = os.environ.get(name), os.environ.get(name + '_SHA256')
    if not path and not pin:
        return None, None
    if not path or not pin or not Path(path).is_absolute():
        raise EvidenceError('Operator evidence requires an absolute path and raw-byte SHA-256')
    try:
        content = Path(path).read_bytes()
        if hashlib.sha256(content).hexdigest() != pin:
            raise EvidenceError('Operator evidence SHA-256 mismatch')
        return json.loads(content, object_pairs_hook=_unique), pin
    except (OSError, json.JSONDecodeError) as exc:
        raise EvidenceError('Cannot read the pinned operator evidence') from exc


def context(manifest):
    """Exact source manifest match is the project identity; paths are never identity."""
    record, pin = _pinned('SYSAI_PLC_PROJECT_EVIDENCE')
    if record is None:
        return None
    if not isinstance(record, dict) or set(record) != {'project_id', 'sources', 'points'}:
        raise EvidenceError('Expected project_id, sources and points in pinned project evidence')
    project_id = record['project_id']
    if (project_id != os.environ.get('SYSAI_PLC_MECHANISM_PROJECT_ID') or
            not isinstance(project_id, str) or not isinstance(record['points'], dict)):
        raise EvidenceError('Pinned project evidence does not match the configured project identity')
    if not manifest or record['sources'] != manifest or not all(manifest.values()):
        raise EvidenceError('Pinned project evidence does not match the current uploaded sources')
    _, map_pin = _pinned('SYSAI_PLC_MECHANISM_IMPLEMENTATION_MAP')
    if not map_pin:
        raise EvidenceError('No pinned project implementation map')
    try:
        catalog = plcmechanisms.project_implementation_catalog(project_id)
    except (AttributeError, OSError, ValueError, ImportError) as exc:
        raise EvidenceError('Cannot open the managed project implementation catalog') from exc
    if catalog is None:
        raise EvidenceError('Project has no managed implementation catalog')
    return {**record, 'sha256': pin, 'implementation_map_sha256': map_pin, 'catalog': catalog}


def target(unit, picks):
    ide = {'machine_expert': 'Machine Expert', 'haiwell_happy': 'Haiwell Happy'}.get(picks.get('ide'))
    language = picks.get('language', '').upper()
    if not ide or language not in ('ST', 'LD') or (ide, language) == ('Haiwell Happy', 'ST'):
        return None
    return {'controller': unit, 'environment': ide, 'language': language}


def scope(card, pick):
    mapping = pick.get('ownership') or card
    return {'line': mapping.get('line_id', ''), 'cabinet': mapping.get('cabinet_id', ''), 'controller': card['id']}


def styles(context, card, pick, mid, pin):
    if not context or not (selected := target(card['id'], pick)):
        return []
    exact = {'project_id': context['project_id'], 'instance': mid, **scope(card, pick),
             'contract_pin': pin, 'environment': selected['environment'], 'language': selected['language']}
    try:
        return context['catalog'].call('implementation_choices', exact).get('choices', [])
    except (KeyError, ValueError):
        return []


def verified_point(context, uid, bound, role):
    """Check the same exact point identity for display and canonical planning."""
    pid = bound['signal']
    proof = context['points'].get(pid)
    if not isinstance(proof, dict) or set(proof) != {'unit', 'ide_channel', 'address', 'plc_type', 'polarity'}:
        raise EvidenceError('No verified address and polarity for source signal ' + pid)
    if (proof['unit'], proof['ide_channel'], proof['plc_type'], proof['polarity']) != (
            uid, bound['channel'], role['plc_type'], role['polarity']):
        raise EvidenceError('Verified point does not match the current source terminal/device/type/polarity')
    address = proof['address']
    parsed = plcmechanisms._address(address) if isinstance(address, str) else None
    size = {'BOOL': 1, 'INT': 16, 'UINT': 16, 'DINT': 32, 'UDINT': 32, 'REAL': 32, 'TIME': 32}.get(role['plc_type'])
    if not parsed or parsed[0] != ('I' if role['direction'] == 'input' else 'Q') or len(parsed[1]) != size:
        raise EvidenceError('Invalid verified address for source signal ' + pid)
    return proof, parsed


def request(context, card, pick, projection, unit=None):
    """Return a canonical graph or fail closed on unsourced addresses or roles."""
    uid = unit or card['id']
    chosen = target(uid, pick)
    controller = scope(card, pick)
    if not context or not chosen or not controller['line'] or not controller['cabinet']:
        raise EvidenceError('No exact project evidence, controller scope or target')
    rows = [r for r in projection['rows'] if r['unit'] == uid]
    if not rows or any(not r['selection'] or not r['style'] or not r['dependencies'] for r in rows):
        raise EvidenceError('Review all local mechanisms, styles and dependencies first')
    instances, points, edges = [], {}, []
    occupied = set()
    by_id = {r['source_mechanism_id']: r for r in rows}
    for row in rows:
        style = row['style']['record']
        bindings = []
        reviewed = {r['role']: r for r in row['bindings']}
        if reviewed.keys() != {s['id'] for s in style['signals']}:
            raise EvidenceError('Review every typed role in the selected style')
        for role in style['signals']:
            bound = reviewed[role['id']]
            pid = bound['signal']
            proof, parsed = verified_point(context, uid, bound, role)
            address = proof['address']
            bits = {(parsed[0], bit) for bit in parsed[1]}
            if bits & occupied or pid in points:
                raise EvidenceError('Overlapping or reused source points')
            occupied.update(bits)
            points[pid] = {**role, 'id': pid, 'controller': uid, 'address': address}
            bindings.append({'role': role['id'], 'point': pid,
                             'access': 'read' if role['direction'] == 'input' else 'write'})
        instances.append({'id': row['source_mechanism_id'], 'controller': uid, 'contract': row['selection']['contract'],
                          'style': style, 'bindings': bindings})
        approved = {d['id']: d for d in row['style']['dependencies']}
        chosen_edges = row['dependencies'].get('edges', [])
        if set(approved) != {edge['requirement'] for edge in chosen_edges}:
            raise EvidenceError('Reviewed dependencies do not match the pinned implementation')
        for edge in chosen_edges:
            dep, other = approved[edge['requirement']], by_id.get(edge['target'])
            if (not other or edge['target'] != dep['target_instance'] or
                    edge['relationship'] != dep['relationship'] or
                    other['selection']['contract'] != dep['target_contract']):
                raise EvidenceError('Dependency target does not match the approved local endpoint')
            edges.append({'source': row['source_mechanism_id'], 'requirement': dep['id'],
                          'target': edge['target'], 'kind': dep['kind'], 'relationship': dep['relationship']})
    return {'plan': {'schema_version': 1, 'project_id': context['project_id'], 'controllers': [controller],
                     'points': list(points.values()), 'instances': instances, 'dependencies': edges, 'links': [], 'resources': []},
            'targets': [chosen]}
