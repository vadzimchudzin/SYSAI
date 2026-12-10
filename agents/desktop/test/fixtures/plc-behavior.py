"""Build the same synthetic reviewed drawing and pinned evidence as the backend integration test.
Only fixture setup uses Python directly; the renderer test reads and changes it through native IPC.
"""
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import sys

sys.path.insert(0, sys.argv[1])
sys.path.insert(0, str(Path(sys.argv[1]).parent))
from test_plc_intake_backend import plcintake
from test_plc_mechanism_ownership import _row
from test_plc_implementation_plan import instance, map_project, digest


def prepare(tmp_path, operator_dir):
    def pinned(name, value):
        blob = json.dumps(value).encode()
        path = operator_dir / (name + '.json')
        path.write_bytes(blob)
        os.environ[name] = str(path)
        os.environ[name + '_SHA256'] = hashlib.sha256(blob).hexdigest()

    source_manifest = plcintake._manifest(tmp_path)
    prepared = plcintake._digest(tmp_path, source_manifest)
    file = prepared['files'][0]
    _, _, points, inst, record = instance('placeholder', 'PLC1', 'noria', 'ordinary')
    rows = []
    for j, point in enumerate(points):
        output = point['direction'] == 'output'
        channel = f'{"Q" if output else "I"}{j - 7 if output else j}'
        rows.append({**_row(pin=channel, caption=f'Documented terminal {j}'),
                     'group': 'do' if output else 'di', 'wire': f'W{j}', 'x': 12 + j})
    file['wiring_rows'] = rows
    file['mechanism_observations'] = [{**row, 'sha256': file['sha256'], 'status': 'explicit_position',
                                      'position': '101', 'family': 'elevator', 'variant': 'ordinary'} for row in rows]
    (tmp_path / '_work/drawing/scheme.json').write_text(json.dumps(prepared))
    view = plcintake.start(tmp_path, prepared=True)
    unit = view['units'][0]['id']
    for selection in ({'ide': 'machine_expert'}, {'language': 'st'}):
        view = plcintake.clarify(tmp_path, unit, view['snapshot'], selection)

    def answer(view, q, value):
        return plcintake.clarify(tmp_path, unit, view['snapshot'], {'question': q['key'], 'answer': value})

    for _ in range(50):
        questions = view['mechanism_ownership']['questions']
        if not questions:
            break
        q = questions[0]
        valid = [c for c in q['choices'] if c['id'] in (unit, 'other_documented')]
        assert len(valid) == 1, q
        view = answer(view, q, valid[0]['id'])
    binding, (mechanism,), signals = plcintake.ownership_context(tmp_path, unit)
    by_channel = {signal['pin']: signal for signal in signals}
    mid = mechanism['id']
    card = view['units'][0]
    record.update(instance=mid, controller=unit, line=card['line_id'], cabinet=card['cabinet_id'],
                  contract_pin={'family': 'noria', 'variant': 'ordinary', 'revision': 1})
    pins, hashed_bindings = {}, {}
    for row, point, b in zip(rows, points, inst['bindings']):
        signal = by_channel[row['channel']]
        sid = signal['id']
        pins[sid] = {k: point[k] for k in ('address', 'plc_type', 'polarity')} | {'unit': unit, 'ide_channel': signal['ide_channel']}
        hashed_bindings[b['role']] = {'binding': {**b, 'point': sid}, 'point': {**point, 'id': sid, 'controller': unit}}
    record['bindings_sha256'] = digest(hashed_bindings)
    os.environ['SYSAI_PLC_MECHANISM_PROJECT_ID'] = record['project_id']
    pinned('SYSAI_PLC_PROJECT_EVIDENCE', {'project_id': record['project_id'], 'sources': source_manifest, 'points': pins})
    revised = deepcopy(record)
    revised['style']['revision'] = 4
    revised['review_reference'] = 'synthetic-test-revision-four'
    revised['executable']['policy']['start_delay_ms'] = 100
    pinned('SYSAI_PLC_MECHANISM_IMPLEMENTATION_MAP', {'schema_version': 1, 'projects': [map_project(operator_dir, [record, revised])]})
    plcintake.start(tmp_path, prepared=True)
    keys = ('SYSAI_PLC_MECHANISM_PROJECT_ID', 'SYSAI_PLC_PROJECT_EVIDENCE',
            'SYSAI_PLC_PROJECT_EVIDENCE_SHA256', 'SYSAI_PLC_MECHANISM_IMPLEMENTATION_MAP',
            'SYSAI_PLC_MECHANISM_IMPLEMENTATION_MAP_SHA256')
    return {'environment': {key: os.environ[key] for key in keys}, 'unit': unit, 'mechanism': mid,
            'signals': {key: binding['point']['id'] for key, binding in hashed_bindings.items()},
            'polarities': {key: binding['point']['polarity'] for key, binding in hashed_bindings.items()}}


def prepare_dependency(tmp_path):
    from pytest import MonkeyPatch
    from test_plc_source_behavior import prepare_reviewed_drive_fixture

    with MonkeyPatch.context() as env:
        unit, mids, view, *_ = prepare_reviewed_drive_fixture(tmp_path, env, dependency='trusted')
        review, = (q for q in view['mechanism_ownership']['behaviors']['reviews']
                   if q['subject'] == mids['101'] and q['key'].startswith('behavior-dependency:'))
        plcintake.clarify(tmp_path, unit, view['snapshot'], {'question': review['key'], 'answer': None})
        keys = ('SYSAI_PLC_MECHANISM_PROJECT_ID', 'SYSAI_PLC_PROJECT_EVIDENCE',
                'SYSAI_PLC_PROJECT_EVIDENCE_SHA256', 'SYSAI_PLC_MECHANISM_IMPLEMENTATION_MAP',
                'SYSAI_PLC_MECHANISM_IMPLEMENTATION_MAP_SHA256')
        return {'environment': {key: os.environ[key] for key in keys}, 'unit': unit, 'mids': mids,
                'key': review['key']}


if __name__ == '__main__':
    print(json.dumps(prepare_dependency(Path(sys.argv[2])) if sys.argv[3] == 'dependency'
                     else prepare(Path(sys.argv[2]), Path(sys.argv[3]))))
