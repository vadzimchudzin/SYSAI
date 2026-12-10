"""Offline smoke of actual Hub ZIPs through the installed Machine Expert MCP.

The drawings and operator review records are synthetic. Native archive readback
is not vendor IDE compilation, deployment approval, or a hardware test.
"""
import io
import json
import os
import shlex
import subprocess
import sys
from hashlib import sha256
from pathlib import Path
from zipfile import ZipFile

import pytest

from app.net import hub, hub_bundles
from test_plc_implementation_plan import digest, instance, map_project
from test_plc_intake_backend import _sheet, _source, plcintake
from test_plc_mechanism_ownership import _row


# Distributor-facing test: name native endpoints up front, not from the map
# emitted by the mapper that we are testing. Use the full native 32-point
# donors: the DI16K donor has ambiguous duplicate native labels.
MODULES = ['TM3DI32K', 'TM3DQ32TK']
ENDPOINTS = [
    ('DI', 'I0'), ('DI', 'I1'), ('Module_1', 'I2'), ('Module_1', 'I3'),
    ('DI', 'I4'), ('Module_1', 'I31'), ('DI', 'I6'), ('DQ', 'Q0'),
    ('Module_2', 'Q31'),
]


def _isolated(tmp_path, kit, code, *args, env, stdin=None):
    process = subprocess.run(
        [sys.executable, '-I', '-c', code, str(kit), *map(str, args)], cwd=tmp_path,
        env=env, input=stdin, encoding='utf-8', capture_output=True, timeout=45, check=False,
    )
    assert process.returncode == 0, (process.stdout, process.stderr)
    return process.stdout


@pytest.fixture
def installed(tmp_path):
    root = tmp_path / 'installed'
    for name in ('plc-kit', 'plc-mechanisms'):
        item = hub_bundles.package(name)
        with ZipFile(io.BytesIO(item['blob'])) as archive:
            assert 'implementation-registry.json' not in archive.namelist()
            if name == 'plc-kit':
                assert item['version'] == '2.23.5'
                assert 'plcreviewedmeio.py' in archive.namelist()
            archive.extractall(root / name)
    return root / 'plc-kit'


_ENTRYPOINT = '''
from pathlib import Path
import runpy
import sys

kit = Path(sys.argv[1]).resolve()
entry = (kit / sys.argv[2]).resolve()
assert entry.is_relative_to(kit)
assert str(kit) not in sys.path
assert all('hub/seed' not in path and path != '' for path in sys.path), sys.path
sys.path.insert(0, str(kit))
sys.argv = [str(entry)]
runpy.run_path(str(entry), run_name='__main__')
'''


def _mcp(tmp_path, kit, entry, env, request, *, method='tools/call'):
    # -I drops PYTHONPATH, user-site and the ambient cwd. Insert only the
    # extracted kit, then execute the entrypoint advertised by the ZIP.
    message = dict(jsonrpc='2.0', id=1, method=method, params=request)
    stdout = _isolated(tmp_path, kit, _ENTRYPOINT, entry, env=env, stdin=json.dumps(message) + '\n')
    body = json.loads(stdout)
    assert body['id'] == 1 and 'error' not in body, body
    return body['result']


def _reviewed_input(tmp_path, language, env, monkeypatch):
    """Prepare disk-only review state; the installed subprocess shares no imports."""
    from plcgen import plcspec

    def pin(name, payload):
        blob = json.dumps(payload).encode()
        path = tmp_path / (name + '.json')
        path.write_bytes(blob)
        env[name], env[name + '_SHA256'] = str(path), sha256(blob).hexdigest()

    _source(tmp_path, [
        _sheet('CABINET 1 LINE 10', 'TM241CE40T', []),
        _sheet('CABINET 1 LINE 10', 'Module 1 TM3DI32K', []),
        _sheet('CABINET 1 LINE 10', 'Module 2 TM3DQ32TK', []),
    ])
    manifest = plcintake._manifest(tmp_path)
    prepared = plcintake._digest(tmp_path, manifest)
    source, = prepared['files']
    _, _, points, mechanism, record = instance('fixture', 'PLC1', 'noria', 'ordinary')
    rows = []
    for i, (point, (device, channel)) in enumerate(zip(points, ENDPOINTS, strict=True)):
        slot = int(device.removeprefix('Module_')) if device.startswith('Module_') else 0
        row = _row(pin=channel, caption=f'Documented terminal {i}')
        row.update(device=f'A1.{slot}' if slot else 'A1', page=slot + 1,
                   group='do' if point['direction'] == 'output' else 'di', wire=f'W{i}', x=12 + i)
        rows.append(row)
    source['wiring_rows'] = rows
    source['mechanism_observations'] = [
        dict(row, sha256=source['sha256'], status='explicit_position', position='101',
             family='elevator', variant='ordinary') for row in rows
    ]
    (tmp_path / '_work/drawing/scheme.json').write_text(json.dumps(prepared), encoding='utf-8')
    view = plcintake.start(tmp_path, prepared=True)
    card, = view['units']
    unit = card['id']
    assert card['controller'] == 'TM241CE40T + TM3DI32K + TM3DQ32TK', card

    def select(selection):
        nonlocal view
        view = plcintake.clarify(tmp_path, unit, view['snapshot'], selection)

    select({'ide': 'machine_expert'})
    select({'language': language.lower()})
    for _ in range(3 * len(rows)):
        questions = view['mechanism_ownership']['questions']
        if not questions:
            break
        q = questions[0]
        choice, = [c for c in q['choices'] if c['id'] in (unit, 'other_documented')]
        select({'question': q['key'], 'answer': choice['id']})
    assert not view['mechanism_ownership']['questions']
    _, mechanisms, signals = plcintake.ownership_context(tmp_path, unit)
    reviewed, = mechanisms
    mid = reviewed['id']
    record.update(instance=mid, controller=unit, line=card['line_id'], cabinet=card['cabinet_id'],
                  contract_pin={'family': 'noria', 'variant': 'ordinary', 'revision': 1})
    record['style']['language'] = language
    # An assertion on each input port explicitly declares raw electrical
    # source semantics in the trusted reviewed implementation record.
    assert {p['role'] for p in record['ports'] if 'assertion' in p} == {
        b['role'] for b in mechanism['bindings'] if b['access'] == 'read'
    }
    signals_by_pin = {s['pin']: s for s in signals}
    pins, bindings = {}, {}
    for row, point, b in zip(rows, points, mechanism['bindings'], strict=True):
        signal = signals_by_pin[row['pin']]
        sid = signal['id']
        # The IEC source identities deliberately differ from the native
        # channel labels. Mapping by IEC address would select the wrong I/O.
        point = dict(point, id=sid, controller=unit)
        pins[sid] = {k: point[k] for k in ('address', 'plc_type', 'polarity')} | {
            'unit': unit, 'ide_channel': signal['ide_channel'],
        }
        bindings[b['role']] = {'binding': dict(b, point=sid), 'point': point}
    record['bindings_sha256'] = digest(bindings)
    project = record['project_id']
    env['SYSAI_PLC_MECHANISM_PROJECT_ID'] = project
    pin('SYSAI_PLC_PROJECT_EVIDENCE', dict(project_id=project, sources=manifest, points=pins))
    pin('SYSAI_PLC_MECHANISM_IMPLEMENTATION_MAP',
        dict(schema_version=1, projects=[map_project(tmp_path, [record])]))
    for key, value in env.items():
        if key.startswith('SYSAI_PLC_'):
            monkeypatch.setenv(key, value)
    view = plcintake.start(tmp_path, prepared=True)
    for _ in range(100):
        questions = view['mechanism_ownership']['behaviors']['questions']
        if not questions:
            break
        q = questions[0]
        if q['key'].startswith('behavior-role:'):
            role = q['key'].split(':', 2)[1]
            choice = bindings[role]['point']['id']
        else:
            choice_row, = q['choices']
            choice = choice_row['id']
        select({'question': q['key'], 'answer': choice})
    assert not view['mechanism_ownership']['behaviors']['questions']
    ownership, mechanisms, _ = plcintake.ownership_context(tmp_path, unit)
    reviewed, = mechanisms
    declaration = {k: reviewed['behavior'][k] for k in ('selection', 'bindings', 'dependencies', 'style')}
    authored = dict(id='M1', source_mechanism_id=mid, source_behavior=declaration, source_signals={})
    for kind, direction in (('in', 'input'), ('out', 'output')):
        selected = [row for row in declaration['bindings'] if row['direction'] == direction]
        authored[kind] = {row['role']: row['channel'] for row in selected}
        authored['source_signals'][kind] = {row['role']: row['signal'] for row in selected}
    spec = plcspec.path_of(tmp_path, unit)
    spec = Path(spec)
    spec.parent.mkdir(parents=True, exist_ok=True)
    spec.write_text(json.dumps(dict(source_ownership=ownership, mechanisms=[authored])), encoding='utf-8')
    schedule = dict(tasks=[dict(name='Cyclic', program='DriveScan', period_ms=25, priority=10)],
                    instances={mid: dict(task='Cyclic', fb_type='ReviewedDrive', mode='DriveMode',
                                         restart='DriveRestart')})
    expected = []
    for row, point, (device, channel) in zip(rows, points, ENDPOINTS, strict=True):
        sid = signals_by_pin[row['pin']]['id']
        # Public source symbol spelling is deterministic, independent of the
        # produced I/O map. Its digest path is used for real intake IDs.
        symbol = 'Point_' + sid.encode('ascii').hex()
        if len(symbol) > 63:
            symbol = 'Point_' + sha256(sid.encode('ascii')).hexdigest()[:56]
        gvl = 'ContractInputs' if point['direction'] == 'input' else 'ContractOutputs'
        expected.append((device, channel, f'{gvl}.{symbol}'))
    return dict(project_dir=str(tmp_path), spec_file=str(spec), unit=unit, schedule=schedule), expected


_READBACK = '''
import json
from pathlib import Path
import sys

kit = Path(sys.argv[1]).resolve()
assert all('hub/seed' not in path and path != '' for path in sys.path), sys.path
sys.path.insert(0, str(kit))
import meld
import meproject
import plcproj
import plcreviewedmeio
import plctpl
for module in (meld, meproject, plcproj, plcreviewedmeio, plctpl):
    assert Path(module.__file__).resolve().is_relative_to(kit)
path = sys.argv[2]
source = plcproj.load(path)
project = meproject.MEProject.open(path)
main, = [node for node in project.objects() if node.name == 'DriveScan']
app, = project.applications()
print(json.dumps(dict(container=plcproj.container(path), hardware=plctpl.describe(path),
                      bindings=[(r['device'], r['channel'], r['variable'].removeprefix(app.name + '.'))
                                for r in plcproj.io(path) if r['variable']],
                      bool_gvls=[v['scope'] + '.' + v['name'] for v in source.variables()
                                 if v['scope_kind'] == 'gvl' and v['type'] == 'BOOL'],
                      ladder=project.text(main)[2] == meld.T_LD, tasks=source.tasks)))
'''


@pytest.mark.parametrize('language', ['ST', 'LD'])
def test_reviewed_me_zips_generate_build_and_read_back(tmp_path, installed, monkeypatch, language):
    env = {k: v for k, v in os.environ.items() if not k.startswith(('SYSAI_PLC_', 'PYTHON'))}
    # Native auto-build must use only the kit assets shipped in the ZIP.
    env.pop('SYSAI_ME_TEMPLATES', None)
    env['SYSAI_HOME'] = str(tmp_path / 'isolated-app-home')
    action, expected = _reviewed_input(tmp_path, language, env, monkeypatch)
    meta, _ = hub.parse_skill_md((installed / 'TOOL.md').read_text(encoding='utf-8'))
    python, entry = shlex.split(hub.tool_spec(meta)['run'])
    assert python == 'python'
    info = _mcp(tmp_path, installed, entry, env, {'protocolVersion': '2025-06-18'}, method='initialize')
    assert (info['serverInfo']['name'], info['serverInfo']['version']) == ('plc-kit', meta['version'])

    def call(name, **arguments):
        result = _mcp(tmp_path, installed, entry, env, dict(name=name, arguments=arguments))
        assert not result.get('isError'), result
        return result['structuredContent']

    output = tmp_path / 'generated'
    draft = call('plc_generate', out_dir=str(output), **action)
    assert draft['compiled'] is draft['deployment_approved'] is False
    source, = [p.parent for p in output.rglob('project.json')]
    mapping = draft['native_io_mapping']
    assert mapping['source_point_evidence_sha256'] == env['SYSAI_PLC_PROJECT_EVIDENCE_SHA256']
    io_map = (source / 'io_map.json').read_bytes()
    assert mapping['io_map_sha256'] == sha256(io_map).hexdigest()
    assert sorted((r['device'], r['channel'], r['variable']) for r in json.loads(io_map)) == sorted(expected)
    assert mapping['modules'] == MODULES
    native = tmp_path / 'readback.project'
    built = call('plc_project_build', src_dir=str(source), out_file=str(native))
    assert not built['verify'], built
    back = json.loads(_isolated(tmp_path, installed, _READBACK, native, env=env))
    assert back['container'] == 'sealed'
    assert back['hardware']['controller'].split('/')[0] == 'TM241CE40T'
    assert back['hardware']['modules'] == MODULES
    assert back['hardware']['devices'] == ['Module_1', 'Module_2']
    assert back['ladder'] is (language == 'LD')
    assert [(row['interval'], row['pous']) for row in back['tasks']] == [('25ms', ['DriveScan'])]
    assert sorted(map(tuple, back['bindings'])) == sorted(expected)
    assert {variable for _, _, variable in expected} <= set(back['bool_gvls'])
