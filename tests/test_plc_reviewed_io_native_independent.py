"""Persisted reviewed ME I/O through the public MCP and a fresh local archive.

Synthetic terminals are test inputs, not equipment authorization. Archive
readback is not vendor compilation, runtime validation or commissioning.
"""
from dataclasses import dataclass
from hashlib import sha256
import json
import re
import shutil
from typing import Callable
from pathlib import Path

import pytest

from test_hub_seed_plc_templates import _server, _template
from test_plc_implementation_plan import digest, instance, map_project
from test_plc_intake_backend import _sheet, _source, plcintake
from test_plc_mechanism_ownership import _row
from test_plc_modules_reach_build import _env

from plcgen import plcspec
import meld
import plcproj
import plctpl


CPU_TERMINALS = [('DI', 'I0'), ('DI', 'I2'), ('DI', 'I7'), ('DI', 'I23'),
                 ('DI', 'I10'), ('DI', 'I12'), ('DI', 'I21'), ('DQ', 'Q0'), ('DQ', 'Q15')]
MODULE_TERMINALS = [('DI', 'I0'), ('Module_1', 'I0'), ('Module_1', 'I7'), ('DI', 'I23'),
                    ('DI', 'I10'), ('DI', 'I12'), ('Module_1', 'I15'), ('Module_2', 'Q7'), ('DQ', 'Q15')]


@dataclass(frozen=True)
class _Approved:
    spec: Path
    unit: str
    schedule: dict
    proof: dict
    pin: Callable[[str, dict], None]

    @property
    def points(self):
        return self.proof['points']


def _review(tmp_path, monkeypatch, language, *, modules=False, low_output=False):
    def pinned(name, value):
        blob = json.dumps(value).encode()
        path = tmp_path / (name + '.json')
        path.write_bytes(blob)
        monkeypatch.setenv(name, str(path))
        monkeypatch.setenv(name + '_SHA256', sha256(blob).hexdigest())

    # The PDF establishes the CPU and an optional ordered BOM. The prepared
    # synthetic wiring index stands in for extracted terminal labels.
    cabinet = 'CABINET 1 LINE 10'
    sheets = [_sheet(cabinet, 'TM241CE40T', [(100, 300, 'I0'), (220, 560, 'Q0')],
                     [(100, 250, '10SQ1'), (220, 610, '10KM1'), (500, 700, '10M1')])]
    if modules:
        # Deliberately out of page order; approval must follow physical slot.
        sheets += [_sheet(cabinet, 'Module 2 TM3DQ32TK', [(100, 300, 'Q7')],
                          [(100, 250, '11KM1'), (500, 700, '11M1')]),
                   _sheet(cabinet, 'Module 1 TM3DI32K', [(100, 300, 'I7')],
                          [(100, 250, '11SQ1'), (500, 700, '11M1')])]
    _source(tmp_path, sheets)
    source_manifest = plcintake._manifest(tmp_path)
    prepared = plcintake._digest(tmp_path, source_manifest)
    file = prepared['files'][0]
    fixture = instance('placeholder', 'PLC1', 'noria', 'ordinary')
    _, _, points, _, record = fixture
    if low_output:
        points[-2]['polarity'] = 'low'
        record['style']['signals'][-2]['polarity'] = 'low'
    terminals = CPU_TERMINALS if not modules else MODULE_TERMINALS
    rows, observations = [], []
    for i, ((device, pin), point) in enumerate(zip(terminals, points, strict=True)):
        parent = 'A1' if not device.startswith('Module_') else 'A1.' + device[-1]
        row = dict(_row(pin=pin, caption=f'Documented terminal {i}'), device=parent,
                   group='do' if point['direction'] == 'output' else 'di', wire=f'W{i}', x=12+i)
        rows.append(row)
        observations.append(dict(row, sha256=file['sha256'], status='explicit_position',
                                 position='101', family='elevator', variant='ordinary'))
    file['wiring_rows'] = rows
    file['mechanism_observations'] = observations
    (tmp_path / '_work/drawing/scheme.json').write_text(json.dumps(prepared))
    view = plcintake.start(tmp_path, prepared=True)
    unit = view['units'][0]['id']
    for selection in ({'ide': 'machine_expert'}, {'language': language}):
        view = plcintake.clarify(tmp_path, unit, view['snapshot'], selection)

    def answer(view, q, value):
        return plcintake.clarify(tmp_path, unit, view['snapshot'], {'question': q['key'], 'answer': value})

    for _ in range(100):
        questions = view['mechanism_ownership']['questions']
        if not questions:
            break
        q = questions[0]
        valid = [c for c in q['choices'] if c['id'] in (unit, 'other_documented')]
        assert len(valid) == 1, q
        view = answer(view, q, valid[0]['id'])
    _, mechanisms, signals = plcintake.ownership_context(tmp_path, unit)
    by_wire = {signal['wire']: signal for signal in signals}
    mechanism, = mechanisms
    mid = mechanism['id']
    card = view['units'][0]
    _, _, points, inst, record = fixture
    record.update(instance=mid, controller=unit, line=card['line_id'], cabinet=card['cabinet_id'],
                  contract_pin={'family': 'noria', 'variant': 'ordinary', 'revision': 1})
    record['style']['language'] = language.upper()
    pins, bindings = {}, {}
    for row, point, b, (device, pin) in zip(rows, points, inst['bindings'], terminals, strict=True):
        signal = by_wire[row['wire']]
        sid = signal['id']
        expected_channel = f'{device}.{pin}'
        assert signal['ide_channel'] == expected_channel, signal
        pins[sid] = {k: point[k] for k in ('address', 'plc_type', 'polarity')} | {'unit': unit, 'ide_channel': expected_channel}
        bindings[b['role']] = {'binding': {**b, 'point': sid}, 'point': {**point, 'id': sid, 'controller': unit}}
    record['bindings_sha256'] = digest(bindings)
    project = record['project_id']
    monkeypatch.setenv('SYSAI_PLC_MECHANISM_PROJECT_ID', project)
    source_proof = {'project_id': project, 'sources': source_manifest, 'points': pins}
    pinned('SYSAI_PLC_PROJECT_EVIDENCE', source_proof)
    pinned('SYSAI_PLC_MECHANISM_IMPLEMENTATION_MAP', {'schema_version': 1, 'projects': [map_project(tmp_path, [record])]})
    view = plcintake.start(tmp_path, prepared=True)
    for _ in range(100):
        questions = view['mechanism_ownership']['behaviors']['questions']
        if not questions:
            break
        q = questions[0]
        key = q['key'].split(':')
        if key[0] == 'behavior-role':
            assert ':'.join(key[2:]) == mid
            choice = bindings[key[1]]['point']['id']
        else:
            assert len(q['choices']) == 1, q
            choice = q['choices'][0]['id']
        view = answer(view, q, choice)
    assert view == plcintake.read(tmp_path)
    assert view['units'][0]['status'] == 'ready', view['questions']
    binding, mechanisms, _ = plcintake.ownership_context(tmp_path, unit)
    authored_rows = []
    for idx, mechanism in enumerate(mechanisms):
        declaration = {k: mechanism['behavior'][k] for k in ('selection', 'bindings', 'dependencies', 'style')}
        authored = {'id': f'M{idx}', 'source_mechanism_id': mechanism['id'], 'source_behavior': declaration, 'source_signals': {}}
        for direction in ('in', 'out'):
            roles = [r for r in declaration['bindings'] if r['direction'] == {'in': 'input', 'out': 'output'}[direction]]
            authored[direction] = {r['role']: r['channel'] for r in roles}
            authored['source_signals'][direction] = {r['role']: r['signal'] for r in roles}
        authored_rows.append(authored)
    spec = {'source_ownership': binding, 'mechanisms': authored_rows}
    spec_file = Path(plcspec.path_of(tmp_path, unit))
    spec_file.parent.mkdir(parents=True, exist_ok=True)
    spec_file.write_text(json.dumps(spec))
    schedule = dict(tasks=[dict(name='Cyclic', program='DriveScan', period_ms=25, priority=10)],
                    instances={mid: dict(task='Cyclic', fb_type='ReviewedDrive', mode='DriveMode', restart='DriveRestart')})
    return _Approved(spec_file, unit, schedule, source_proof, pinned)


def _generate(root, fixture, destination):
    result, = _server([('plc_generate', dict(spec_file=str(fixture.spec), project_dir=str(root),
                                            unit=fixture.unit, schedule=fixture.schedule,
                                            out_dir=str(destination)))], _env(root))
    return result


@pytest.mark.parametrize('language,modules', [('st', False), ('ld', False), ('st', True), ('ld', True)])
def test_reviewed_io_reaches_fresh_archive(tmp_path, monkeypatch, language, modules):
    fixture = _review(tmp_path, monkeypatch, language, modules=modules)
    generated = tmp_path / 'generated'
    result = _generate(tmp_path, fixture, generated)
    assert not result.get('isError'), result
    assert result['structuredContent']['compiled'] is False
    assert result['structuredContent']['deployment_approved'] is False
    project, = generated.glob('*/project.json')
    archive = tmp_path / 'fresh.project'
    assert not archive.exists()
    build, = _server([('plc_project_build', dict(src_dir=str(project.parent), out_file=str(archive)))], _env(tmp_path))
    assert build['structuredContent']['written'], build
    assert not build['structuredContent']['io_bind']['failed'], build
    assert archive.is_file()
    hardware = plctpl.describe(str(archive))
    assert plctpl.model(hardware['controller']) == 'TM241CE40T'
    assert hardware['order_known']
    assert hardware['modules'] == (['TM3DI32K', 'TM3DQ32TK'] if modules else [])

    # Independent oracle: source IDs plus documented terminals, not io_map or
    # renderer provenance. The symbol's stable ID encoding is not address based.
    expected = {}
    terminals = MODULE_TERMINALS if modules else CPU_TERMINALS
    for (device, channel), sid in zip(terminals, fixture.points, strict=True):
        gvl = 'ContractInputs' if channel.startswith('I') else 'ContractOutputs'
        symbol = 'Point_' + sha256(sid.lower().encode('ascii')).hexdigest()[:56]
        expected[device, channel] = f'{gvl}.{symbol}'
    devices = ('DI', 'DQ', 'Module_1', 'Module_2') if modules else ('DI', 'DQ')
    all_rows = _server([('plc_io', dict(path=str(archive), device=device, limit=100)) for device in devices], _env(tmp_path))
    observed = {}
    for response in all_rows:
        assert not response.get('isError'), response
        for row in json.loads(response['content'][0]['text'])['channels']:
            if not row['variable']:
                continue
            key = row['device'], row['channel']
            assert key not in observed
            assert row['type'] == 'BOOL' and row['new_variable'] is False
            assert row['direction'] == ('input' if row['channel'].startswith('I') else 'output')
            root = hardware['controller_name']
            branch = 'IO_Bus/' if row['device'].startswith('Module_') else ''
            assert row['path'] == f"{root}/{branch}{row['device']}"
            observed[key] = row['variable']
    assert observed == {key: f'Application.{variable}' for key, variable in expected.items()}
    pins = fixture.points
    metadata = json.loads((project.parent / 'reviewed-generation.json').read_text())['native_io_mapping']
    assert metadata['cpu'] == 'TM241CE40T'
    assert metadata['modules'] == hardware['modules']
    assert metadata['io_map_sha256'] == sha256((project.parent / 'io_map.json').read_bytes()).hexdigest()
    assert metadata['source_point_evidence_sha256'] == sha256(
        (tmp_path / 'SYSAI_PLC_PROJECT_EVIDENCE.json').read_bytes()).hexdigest()
    assert metadata['points'].keys() == pins.keys()
    for (device, channel), sid in zip(terminals, pins, strict=True):
        slot = int(device[-1]) if device.startswith('Module_') else 0
        assert metadata['points'][sid] == dict(
            device=device, channel=channel, variable=expected[device, channel], slot=slot,
            model=hardware['modules'][slot-1] if slot else 'TM241CE40T',
            source_address=pins[sid]['address'], polarity=pins[sid]['polarity'], plc_type='BOOL',
            direction='input' if channel.startswith('I') else 'output')
    native = plcproj.load(str(archive))
    declarations = {g['name']: g['declaration'] for g in native.gvls}
    for qualified in observed.values():
        app, gvl, symbol = qualified.split('.', 2)
        assert app == 'Application'
        assert f'{symbol} : BOOL' in declarations[gvl]
    assert 'DriveMode : USINT' in declarations['ContractInputs']
    assert 'DriveRestart : USINT' in declarations['ContractInputs']
    program, = [p for p in native.pous if p['name'] == 'DriveScan']
    stop, healthy, drive, fault = (expected[terminals[i]] for i in (3, 5, 7, 8))
    if language == 'st':
        assert program['language'] == 'st'
        program = program['body']
        assert f'StopAsserted := (NOT {stop} OR ' in program
        assert f'Permitted := ({healthy})' in program
        assert re.search(rf'{re.escape(drive)} := \w+\.DriveCommand;', program)
        assert re.search(rf'{re.escape(fault)} := \w+\.FaultLatched;', program)
    else:
        assert program['graphic'] == 'ld'
        reopened = plcproj.open_project(str(archive))
        node, = [n for n in reopened.objects() if n.kind == 'pou' and n.name == 'DriveScan']
        call, = meld.read(reopened.object(node)['Implementation'])
        box = call['call'][1]
        inputs = dict(zip(box['pins'], box['inputs'], strict=True))
        outputs = dict(zip(box['out_pins'], box['outputs'], strict=True))
        assert inputs['Mode'] == ('value', 'ContractInputs.DriveMode', 'USINT')
        assert inputs['Restart'] == ('value', 'ContractInputs.DriveRestart', 'USINT')
        assert inputs['StopAsserted'] == ('or', [('not', stop), ('var', expected[terminals[4]])])
        assert inputs['Permitted'] == ('var', healthy)
        assert outputs['DriveCommand'] == drive and outputs['FaultLatched'] == fault


@pytest.mark.parametrize('defect', ['duplicate', 'foreign_plc', 'wrong_direction', 'wrong_type',
                                    'out_of_range', 'missing_point', 'missing_proof', 'stale_proof'])
def test_changed_point_evidence_blocks_output(tmp_path, monkeypatch, defect):
    fixture = _review(tmp_path, monkeypatch, 'st')
    proof, pins = fixture.proof, fixture.points
    variable = 'SYSAI_PLC_PROJECT_EVIDENCE'
    first, second, *_ = pins
    if defect == 'missing_proof':
        monkeypatch.delenv(variable)
        monkeypatch.delenv(variable + '_SHA256')
    elif defect == 'stale_proof':
        (tmp_path / (variable + '.json')).write_text(json.dumps(proof) + '\n')
    else:
        if defect == 'duplicate':
            pins[first]['ide_channel'] = pins[second]['ide_channel']
        elif defect == 'foreign_plc':
            pins[first]['unit'] = 'PLC2'
        elif defect == 'wrong_direction':
            pins[first]['ide_channel'] = 'DQ.Q3'
        elif defect == 'out_of_range':
            pins[first]['ide_channel'] = 'DI.I24'
        elif defect == 'wrong_type':
            pins[first]['plc_type'] = 'WORD'
        else:
            del pins[first]
        fixture.pin(variable, proof)
    rejected = tmp_path / 'rejected'
    response = _generate(tmp_path, fixture, rejected)
    assert response.get('isError'), response
    assert not rejected.exists()


@pytest.mark.parametrize('language', ['st', 'ld'])
def test_active_low_physical_output_is_not_silently_mapped(tmp_path, monkeypatch, language):
    fixture = _review(tmp_path, monkeypatch, language, low_output=True)
    rejected = tmp_path / 'rejected'
    response = _generate(tmp_path, fixture, rejected)
    assert response.get('isError'), response
    assert 'active-high' in response['content'][0]['text']
    assert not rejected.exists()


def test_revoked_style_cannot_generate_or_build(tmp_path, monkeypatch):
    fixture = _review(tmp_path, monkeypatch, 'st')
    source = tmp_path / 'approved'
    approved = _generate(tmp_path, fixture, source)
    assert not approved.get('isError'), approved
    project, = source.glob('*/project.json')
    before = {p: p.read_bytes() for p in source.rglob('*') if p.is_file()}
    view = plcintake.read(tmp_path)
    style, = [q for q in view['mechanism_ownership']['behaviors']['reviews'] if q['key'].startswith('behavior-style:')]
    plcintake.clarify(tmp_path, fixture.unit, view['snapshot'], {'question': style['key'], 'answer': None})
    rejected = tmp_path / 'rejected'
    outcome = _generate(tmp_path, fixture, rejected)
    assert outcome.get('isError'), outcome
    assert not rejected.exists()
    native = tmp_path / 'stale.project'
    built, = _server([('plc_project_build', dict(src_dir=str(project.parent), out_file=str(native)))], _env(tmp_path))
    assert built.get('isError'), built
    assert not native.exists()
    assert {p: p.read_bytes() for p in source.rglob('*') if p.is_file()} == before


def test_template_with_wrong_slot_order_cannot_build(tmp_path, monkeypatch):
    fixture = _review(tmp_path, monkeypatch, 'ld', modules=True)
    source = tmp_path / 'approved'
    approved = _generate(tmp_path, fixture, source)
    assert not approved.get('isError'), approved
    project, = source.glob('*/project.json')
    template = _template(tmp_path / 'wrong-order.project', 'TM241CE40T/U', ['TM3DQ32TK', 'TM3DI32K'])
    native = tmp_path / 'rejected.project'
    built, = _server([('plc_project_build', dict(src_dir=str(project.parent), out_file=str(native),
                                            template_file=str(template)))], _env(tmp_path))
    assert built.get('isError'), built
    assert not native.exists()


@pytest.mark.parametrize('defect', ['missing_map', 'rehash_retarget', 'wrong_gvl_type',
                                    'changed_pinned_bytes', 'detached', 'channel_less_template'])
def test_reviewed_build_rejects_broken_trace_without_leaving_archive(tmp_path, monkeypatch, defect):
    fixture = _review(tmp_path, monkeypatch, 'st')
    source = tmp_path / 'approved'
    approved = _generate(tmp_path, fixture, source)
    assert not approved.get('isError'), approved
    project, = source.glob('*/project.json')
    src = project.parent
    io_map = src / 'io_map.json'
    build_options = {}
    if defect == 'missing_map':
        io_map.unlink()
    elif defect == 'rehash_retarget':
        # Move one I23 input to a real, vacant, same-direction BOOL terminal.
        # A checksum of a self-authored table cannot authorize this change.
        mappings = json.loads(io_map.read_text())
        row, = [r for r in mappings if (r['device'], r['channel']) == ('DI', 'I23')]
        row['channel'] = 'I22'
        io_map.write_text(json.dumps(mappings, indent=2, sort_keys=True) + '\n')
        metadata = src / 'reviewed-generation.json'
        evidence = json.loads(metadata.read_text())
        native = evidence['native_io_mapping']
        claims, = [r for r in native['points'].values() if r['variable'] == row['variable']]
        claims['channel'] = 'I22'
        native['io_map_sha256'] = sha256(io_map.read_bytes()).hexdigest()
        metadata.write_text(json.dumps(evidence))
    elif defect == 'wrong_gvl_type':
        gvl = src / 'IO' / 'ContractInputs.st'
        previous = gvl.read_text()
        assert ' : BOOL' in previous
        gvl.write_text(previous.replace(' : BOOL', ' : WORD', 1))
    elif defect == 'changed_pinned_bytes':
        proof = tmp_path / 'SYSAI_PLC_PROJECT_EVIDENCE.json'
        proof.write_bytes(proof.read_bytes() + b'\n')
    elif defect == 'detached':
        # Artifact copied without the project-relative intake/source materials.
        src = shutil.copytree(src, tmp_path.parent / (tmp_path.name + '-detached'))
    else:
        # Catalog model matches, but these template devices do not have the expected native channels.
        build_options['template_file'] = str(_template(tmp_path / 'channel-less.project', 'TM241CE40T/U', []))
    archive = tmp_path / 'rejected.project'
    response, = _server([('plc_project_build', dict(src_dir=str(src), out_file=str(archive), **build_options))],
                         _env(tmp_path))
    assert response.get('isError'), response
    assert not archive.exists()


def test_extra_template_mapping_preserves_previous_archive_and_clear_recovers(tmp_path, monkeypatch):
    fixture = _review(tmp_path, monkeypatch, 'st')
    source = tmp_path / 'approved'
    approved = _generate(tmp_path, fixture, source)
    assert not approved.get('isError'), approved
    project, = source.glob('*/project.json')
    native = tmp_path / 'existing.project'
    donor = tmp_path / 'occupied.project'
    build_args = dict(src_dir=str(project.parent), out_file=str(native))
    built, = _server([('plc_project_build', build_args)], _env(tmp_path))
    assert built['structuredContent']['written'], built
    original = native.read_bytes()
    # The donor maps a second, unreviewed channel to a genuine declared BOOL.
    rows = plcproj.io(str(native))
    i0, = [r for r in rows if (r['device'], r['channel']) == ('DI', 'I0')]
    assert i0['variable']
    mapped, = _server([('plc_io_map', dict(path=str(native), out_file=str(donor), changes=[
        dict(device='DI', channel='I22', variable=i0['variable'])]))], _env(tmp_path))
    assert not mapped.get('isError'), mapped
    donor_before = donor.read_bytes()
    options = dict(build_args, template_file=str(donor), overwrite=True)
    refused, = _server([('plc_project_build', dict(options, io='keep'))], _env(tmp_path))
    assert refused.get('isError'), refused
    assert native.read_bytes() == original
    assert donor.read_bytes() == donor_before
    assert not list(tmp_path.glob('.reviewed-*'))
    recovered, = _server([('plc_project_build', dict(options, io='clear'))], _env(tmp_path))
    assert recovered['structuredContent']['written'], recovered
    assert {(r['device'], r['channel'], r['variable']) for r in plcproj.io(str(native)) if r['variable']} == {
        (r['device'], r['channel'], r['variable']) for r in rows if r['variable']}
    assert donor.read_bytes() == donor_before
