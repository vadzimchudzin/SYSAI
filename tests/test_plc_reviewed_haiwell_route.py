"""Exact source-reviewed Haiwell route, using synthetic operator approvals only."""
from hashlib import sha256
import json
import os
from pathlib import Path
import sys

import pytest

from test_plc_implementation_plan import digest, instance, map_project, plan_for

SEED = Path(__file__).resolve().parents[1] / 'hub/seed'
sys.path.insert(0, str(SEED / 'plc-kit'))
import plcgen
import plcmechanisms
import plcreviewedgen as reviewed
from plcreviewedhaiwell import SCRATCH_BITS_PER_INSTANCE

CONFIG = 'SYSAI_PLC_MECHANISM_HAIWELL_NATIVE_CONFIG'
IMPLEMENTATIONS = 'SYSAI_PLC_MECHANISM_IMPLEMENTATION_MAP'
TARGET = dict(environment='Haiwell Happy', language='LD')


def _pin(tmp_path, monkeypatch, name, value):
    path = tmp_path / f'{name}.json'
    raw = json.dumps(value).encode()
    path.write_bytes(raw)
    monkeypatch.setenv(name, str(path))
    monkeypatch.setenv(name + '_SHA256', sha256(raw).hexdigest())
    return path


def _fixture(tmp_path, monkeypatch, *, policy=None, feedback=False, fault_offline=False):
    fixture = instance('Drive', 'cabinet-plc-1', 'noria', 'ordinary', feedback=feedback)
    _, _, points, row, record = fixture
    if fault_offline:
        points.pop()
        row['bindings'].pop()
        record['style']['signals'].pop()
        record['ports'].pop()
        record['bindings_sha256'] = digest({b['role']: dict(binding=b, point=p)
                                            for b, p in zip(row['bindings'], points)})
    plan, targets, records = plan_for(fixture)
    row['contract']['revision'] = record['contract_pin']['revision'] = 1
    for selected in (targets[0], row['style'], record['style']):
        selected.update(TARGET)
    record['executable']['policy'].update(dict(start_delay_ms=0, warm_fault='clear') | (policy or {}))
    project = map_project(tmp_path, records)
    _pin(tmp_path, monkeypatch, IMPLEMENTATIONS, dict(schema_version=1, projects=[project]))
    declaration = dict(task='Cyclic', fb_type='ReviewedDrive', mode='DriveMode', restart='DriveRestart')
    offline_ports = dict(DriveMode='V100', DriveRestart='V101')
    if fault_offline:
        declaration['fault_status'] = 'DriveFault'
        offline_ports['DriveFault'] = 'M20'
    schedule = dict(tasks=[dict(name='Cyclic', program='DriveScan', period_ms=25, priority=10)],
                    instances={'Drive': declaration})
    # Deliberately not derived from the IEC bit offsets. Use actual CPU
    # channels and the first expansion's physical input range.
    point_map = dict(zip((p['id'] for p in plan['points'] if p['direction'] == 'input'),
                         ['X42', 'X5', 'X7', 'X6', 'X3', 'X2', 'X1', 'X0']))
    point_map.update(zip((p['id'] for p in plan['points'] if p['direction'] == 'output'), ['Y2', 'Y0']))
    config = dict(project_id=plan['project_id'], controller=targets[0]['controller'],
                  plan_sha256=digest(plan), targets_sha256=digest({t['controller']: t for t in targets}),
                  registry_sha256=project['implementation_registry']['sha256'], schedule_sha256=digest(schedule),
                  cpu='T60S0T', modules=['H16DI', 'H40DI'], physical_points=point_map, offline_ports=offline_ports,
                  scratch_bits=[f'M{i}' for i in range(100, 100 + SCRATCH_BITS_PER_INSTANCE)])
    document = dict(schema_version=1, bindings=[config])
    _pin(tmp_path, monkeypatch, CONFIG, document)
    return plan, targets, schedule, document


def _source_points(plan, mapping):
    return {p['id']: dict(unit=p['controller'], ide_channel=mapping[p['id']], address=p['address'],
                          plc_type=p['plc_type'], polarity=p['polarity']) for p in plan['points']}


def _decode(files):
    from test_haiwell_gpc_format import gpcprog
    return gpcprog.read(next(blob for name, blob in files.items() if name.endswith('.gpc')))


def test_pinned_exact_style_routes_to_native_ld_not_me_or_deployment(tmp_path, monkeypatch):
    plan, targets, schedule, config = _fixture(tmp_path, monkeypatch, fault_offline=True)
    module, catalog = plcmechanisms._api(project_id=plan['project_id'], implementations=True)
    calls = []

    class CatalogSpy:
        def call(self, name, payload):
            calls.append((name, payload))
            return catalog.call(name, payload)

    files, evidence = reviewed.prepare(plan, targets, schedule, api=(module, CatalogSpy()))
    namespace = evidence['artifact_controller']
    assert calls[0] == ('implementation_plan', dict(plan=plan, targets=targets))
    assert evidence['running_permits'] == []
    assert files.keys() == {f'{namespace}/{name}' for name in
                            ('DriveScan.gpc', 'draft.json', 'project.json', 'reviewed-generation.json')}
    assert evidence['source_hardware_verified'] is False
    document = _decode(files)
    assert document['complete']
    assert [(b['name'], b['kind'], b['language']) for b in document['blocks']] == [('DriveScan', 'main', 'LD')]
    assert [m['name'] for m in document['modules']] == ['T60S0T', 'H16DI', 'H40DI']
    instructions = [op for network in document['blocks'][0]['networks'] for op in network]
    assert 'LDI X6' in instructions     # active-low head stop
    assert 'LD X2' in instructions      # inactive assertion on active-low permit: two inversions
    assert any(op.endswith(' X42') for op in instructions)  # explicit expansion address, not IEC arithmetic
    assert instructions.count('OUT Y2') == 1
    assert 'OUT M20' in instructions
    assert 'LDI SM2' in instructions
    startup = json.loads(files[f'{namespace}/draft.json'])['restart_input']
    assert startup['codes'] == {'none': 0, 'warm': 1, 'cold': 2}
    assert startup['enter_run_guard'] == dict(signal='SM2', inhibits_drive_until_explicit_restart=True,
                                               requires_valid_mode_word=True, classifies_restart=False)
    metadata = json.loads(files[f'{namespace}/project.json'])
    source = _source_points(plan, config['bindings'][0]['physical_points'])
    _pin(tmp_path, monkeypatch, 'SYSAI_PLC_PROJECT_EVIDENCE', dict(project_id=plan['project_id'], points=source))
    reviewed.attach_build_handoff(files, evidence, dict(unit=targets[0]['controller'], revision='approved-rev',
                                  hardware='T60S0T + H16DI + H40DI'), targets[0])
    assert metadata == json.loads(files[f'{namespace}/project.json'])
    assert metadata['controller'] == 'T60S0T'
    assert 'reviewed_source' not in metadata
    assert json.loads(files[f'{namespace}/reviewed-generation.json']) == evidence
    assert evidence['source_hardware_verified'] is True
    assert evidence['source_revision'] == 'approved-rev'
    for item in (metadata, evidence):
        assert item['artifact_kind'] == 'haiwell_native_ld_draft'
        assert item['status'] == 'offline_reviewed_draft'
        assert item['compiled'] is item['engineering_qualified'] is item['deployment_approved'] is False
    point = {s.get('point_id'): s for s in evidence['provenance'][targets[0]['controller']]['signals'].values()}['p-Drive-0']
    assert (point['source_address'], point['native_address'], point['physical_mapping']) == (
        '%IX0.0', 'X42', 'operator_pinned_draft')
    assert evidence['native_binding_sha256'] == os.environ[CONFIG + '_SHA256']
    assert evidence['schedule_sha256'] == config['bindings'][0]['schedule_sha256']


@pytest.mark.parametrize('policy,feedback', [({'start_delay_ms': 1}, False), ({'warm_fault': 'retain'}, False),
                                            ({'cold_fault': 'retain'}, False), ({}, True)])
def test_registry_rejects_policies_outside_native_proof(tmp_path, monkeypatch, policy, feedback):
    plan, targets, schedule, _ = _fixture(tmp_path, monkeypatch, policy=policy, feedback=feedback)
    with pytest.raises(plcmechanisms.BindingError, match='operator-provisioned evidence') as error:
        reviewed.prepare(plan, targets, schedule)
    assert 'Reviewed Haiwell LD' in str(error.value.__cause__)


@pytest.mark.parametrize('part', ['dependencies', 'links', 'resources'])
def test_haiwell_never_requests_execution_of_linked_mechanisms(tmp_path, monkeypatch, part):
    plan, targets, schedule, _ = _fixture(tmp_path, monkeypatch)
    plan[part] = [{'not_evaluated': True}]
    monkeypatch.setattr(plcmechanisms, '_api', lambda **_: pytest.fail('Should reject before requesting catalog execution'))
    with pytest.raises(reviewed.gen.DraftError, match='does not execute dependencies'):
        reviewed.prepare(plan, targets, schedule)


@pytest.mark.parametrize('mismatch', ['project_id', 'controller', 'plan_sha256', 'targets_sha256',
                                     'registry_sha256', 'schedule_sha256'])
def test_config_is_scoped_to_exact_approvals(tmp_path, monkeypatch, mismatch):
    plan, targets, schedule, config = _fixture(tmp_path, monkeypatch)
    config['bindings'][0][mismatch] = 'b' * 64
    _pin(tmp_path, monkeypatch, CONFIG, config)
    with pytest.raises(reviewed.gen.DraftError, match='exact project and controller|does not match reviewed ' + mismatch):
        reviewed.prepare(plan, targets, schedule)


@pytest.mark.parametrize('edit,message', [
    (lambda row: row['physical_points'].pop('p-Drive-0'), 'exact bound source point IDs'),
    (lambda row: row['physical_points'].update(extra='X0'), 'exact bound source point IDs'),
    (lambda row: row['physical_points'].update({'p-Drive-0': 'M10'}), 'expected a canonical Haiwell physical X bit'),
    (lambda row: row['physical_points'].update({'p-Drive-0': 'X042'}), 'expected a canonical Haiwell physical X bit'),
    (lambda row: row['physical_points'].update({'p-Drive-0': 'X36'}), 'not a configured physical channel'),
    (lambda row: row['physical_points'].update({'p-Drive-0': 'X5'}), 'overlapping Haiwell allocation'),
    (lambda row: row['offline_ports'].update(DriveMode='X8'), 'expected a canonical Haiwell logical V address'),
    (lambda row: row['offline_ports'].update(DriveMode='V101'), 'overlapping Haiwell allocation'),
    (lambda row: row['offline_ports'].update(DriveMode='V65535'), 'V65535 footprint exceeds V'),
    (lambda row: row['scratch_bits'].__setitem__(0, 'M101'), 'overlapping Haiwell allocation'),
    (lambda row: row['scratch_bits'].pop(), f'requires {SCRATCH_BITS_PER_INSTANCE} M bits per instance'),
    (lambda row: row.update(qualification=True), 'Expected exactly these fields'),
])
def test_native_address_and_schema_errors_are_not_waived(tmp_path, monkeypatch, edit, message):
    plan, targets, schedule, config = _fixture(tmp_path, monkeypatch)
    edit(config['bindings'][0])
    _pin(tmp_path, monkeypatch, CONFIG, config)
    with pytest.raises(reviewed.gen.DraftError, match=message):
        reviewed.prepare(plan, targets, schedule)


def test_swapping_caller_ports_or_setting_a_flag_cannot_qualify(tmp_path, monkeypatch):
    plan, targets, schedule, config = _fixture(tmp_path, monkeypatch)
    declaration = schedule['instances']['Drive']
    declaration['mode'], declaration['restart'] = declaration['restart'], declaration['mode']
    with pytest.raises(reviewed.gen.DraftError, match='schedule_sha256'):
        reviewed.prepare(plan, targets, schedule)
    schedule.update(native_config=config, deployment_approved=True)
    with pytest.raises(reviewed.gen.DraftError, match='Expected exactly these fields: tasks, instances'):
        reviewed.prepare(plan, targets, schedule)


def test_operator_config_is_not_a_substitute_for_exact_style_and_point_approval(tmp_path, monkeypatch):
    plan, targets, schedule, config = _fixture(tmp_path, monkeypatch)
    plan['points'][0]['address'] = '%IX88.0'
    config['bindings'][0]['plan_sha256'] = digest(plan)
    _pin(tmp_path, monkeypatch, CONFIG, config)
    with pytest.raises(reviewed.gen.DraftError, match='binding_revision_mismatch'):
        reviewed.prepare(plan, targets, schedule)
    plan['instances'][0]['style']['revision'] += 1
    config['bindings'][0]['plan_sha256'] = digest(plan)
    _pin(tmp_path, monkeypatch, CONFIG, config)
    with pytest.raises(reviewed.gen.DraftError, match='implementation_unresolved'):
        reviewed.prepare(plan, targets, schedule)


def test_pinned_bytes_and_duplicate_config_rejected(tmp_path, monkeypatch):
    plan, targets, schedule, document = _fixture(tmp_path, monkeypatch)
    path = Path(os.environ[CONFIG])
    path.write_bytes(path.read_bytes() + b'\n')
    with pytest.raises(reviewed.gen.DraftError, match='SHA-256 mismatch'):
        reviewed.prepare(plan, targets, schedule)
    document['bindings'] *= 2
    path = _pin(tmp_path, monkeypatch, CONFIG, document)
    with pytest.raises(reviewed.gen.DraftError, match='duplicate Haiwell native configuration scope'):
        reviewed.prepare(plan, targets, schedule)
    raw = b'{"schema_version":1,"schema_version":1,"bindings":[]}'
    path.write_bytes(raw)
    monkeypatch.setenv(CONFIG + '_SHA256', sha256(raw).hexdigest())
    with pytest.raises(reviewed.gen.DraftError, match='Duplicate Haiwell native configuration key'):
        reviewed.prepare(plan, targets, schedule)


@pytest.mark.parametrize('hardware', ['', 'T60S0T', 'T60S0T + H40DI + H16DI', 'AT16S0T + H16DI + H40DI'])
def test_source_hardware_mismatch_refuses_public_write(tmp_path, monkeypatch, hardware):
    plan, targets, schedule, _ = _fixture(tmp_path, monkeypatch)
    unit = targets[0]['controller']
    revision = 'approved-rev'
    spec = tmp_path / 'spec.json'
    spec.write_text(json.dumps({'source_ownership': dict(unit=unit, revision=revision)}))
    # Isolate the write boundary. Exact style registry, draft generation,
    # and path validation below are real; managed intake supplies these reads.
    monkeypatch.setattr(plcgen.plcspec, 'source_behavior_request', lambda *_: dict(plan=plan, targets=targets))
    monkeypatch.setattr(plcgen.plcspec, 'reviewed_build_handoff', lambda *_: dict(unit=unit, revision=revision, hardware=hardware))
    output = tmp_path / 'reviewed-output'
    with pytest.raises(plcgen.GenError, match='CPU or ordered modules disagree'):
        plcgen.generate_reviewed(spec, output, project_dir=tmp_path, unit=unit, schedule=schedule)
    assert not output.exists()


def test_managed_two_cabinet_intake_generates_only_reviewed_haiwell_slice(tmp_path, monkeypatch):
    from test_plc_intake_backend import plcintake, _mixed, _source
    from test_plc_mechanism_ownership import _row

    _source(tmp_path, _mixed())
    manifest = plcintake._manifest(tmp_path)
    prepared = plcintake._digest(tmp_path, manifest)
    file, = prepared['files']
    _, _, points, inst, record = instance('placeholder', 'Placeholder', 'noria', 'ordinary')
    record['executable']['policy'].update(start_delay_ms=0, warm_fault='clear')
    record['style'].update(TARGET)
    channels, rows = {'input': 0, 'output': 0}, []
    for index, point in enumerate(points):
        direction = point['direction']
        prefix = 'X' if direction == 'input' else 'Y'
        channel = f'{prefix}{channels[direction]}'
        channels[direction] += 1
        row = {**_row(pin=channel, caption=f'Documented terminal {index}'), 'page': 2,
               'group': 'di' if direction == 'input' else 'do', 'wire': f'W{index}', 'x': 12 + index}
        rows.append(row)
    file['wiring_rows'] = rows
    file['mechanism_observations'] = [dict(row, sha256=file['sha256'], status='explicit_position',
                                          position='101', family='elevator', variant='ordinary') for row in rows]
    (tmp_path / '_work/drawing/scheme.json').write_text(json.dumps(prepared))
    view = plcintake.start(tmp_path, prepared=True)
    me, hh = view['units']
    unit = hh['id']
    assert me['controller'] == 'TM241CE40T + TM3DI16 + TM3DQ16TK'
    assert hh['controller'] == 'T60S0T + H16DI'
    for uid, selection in ((me['id'], {'ide': 'machine_expert'}), (me['id'], {'language': 'st'}),
                           (unit, {'ide': 'haiwell_happy'}), (unit, {'language': 'ld'})):
        view = plcintake.clarify(tmp_path, uid, view['snapshot'], selection)

    def answer(question, choice):
        return plcintake.clarify(tmp_path, question['unit'], view['snapshot'], {'question': question['key'], 'answer': choice})

    for _ in range(100):
        questions = view['mechanism_ownership']['questions']
        if not questions:
            break
        q = questions[0]
        choices = [c['id'] for c in q['choices'] if c['id'] in (unit, 'other_documented')]
        assert len(choices) == 1, q
        view = answer(q, choices[0])
    _, mechanisms, signals = plcintake.ownership_context(tmp_path, unit)
    mechanism, = mechanisms
    mid = mechanism['id']
    by_channel = {signal['pin']: signal for signal in signals}
    record.update(instance=mid, controller=unit, line=hh['line_id'], cabinet=hh['cabinet_id'],
                  contract_pin={'family': 'noria', 'variant': 'ordinary', 'revision': 1})
    pins, hashed = {}, {}
    for row, point, binding in zip(rows, points, inst['bindings'], strict=True):
        signal = by_channel[row['channel']]
        sid = signal['id']
        pins[sid] = {k: point[k] for k in ('address', 'plc_type', 'polarity')} | {
            'unit': unit, 'ide_channel': signal['ide_channel']}
        hashed[binding['role']] = dict(binding=dict(binding, point=sid), point=dict(point, id=sid, controller=unit))
    record['bindings_sha256'] = digest(hashed)
    project_id = record['project_id']
    monkeypatch.setenv('SYSAI_PLC_MECHANISM_PROJECT_ID', project_id)
    source_file = _pin(tmp_path, monkeypatch, 'SYSAI_PLC_PROJECT_EVIDENCE',
                       dict(project_id=project_id, sources=manifest, points=pins))
    project = map_project(tmp_path, [record])
    _pin(tmp_path, monkeypatch, IMPLEMENTATIONS, dict(schema_version=1, projects=[project]))
    view = plcintake.start(tmp_path, prepared=True)
    for _ in range(100):
        questions = view['mechanism_ownership']['behaviors']['questions']
        if not questions:
            break
        q = questions[0]
        kind, _, role = q['key'].partition(':')
        if kind == 'behavior-role':
            chosen = hashed[role.partition(':')[0]]['point']['id']
        else:
            assert len(q['choices']) == 1, q
            chosen = q['choices'][0]['id']
        view = answer(q, chosen)
    assert plcintake.read(tmp_path) == view
    binding, mechanisms, _ = plcintake.ownership_context(tmp_path, unit)
    behavior = mechanisms[0]['behavior']
    declaration = {k: behavior[k] for k in ('selection', 'bindings', 'dependencies', 'style')}
    authored = dict(id='M1', source_mechanism_id=mid, source_behavior=declaration, source_signals={})
    for key, direction in (('in', 'input'), ('out', 'output')):
        roles = [r for r in declaration['bindings'] if r['direction'] == direction]
        authored[key] = {r['role']: r['channel'] for r in roles}
        authored['source_signals'][key] = {r['role']: r['signal'] for r in roles}
    spec = dict(source_ownership=binding, mechanisms=[authored])
    spec_file = Path(plcgen.plcspec.path_of(tmp_path, unit))
    spec_file.parent.mkdir(parents=True, exist_ok=True)
    spec_file.write_text(json.dumps(spec))
    request = plcgen.plcspec.source_behavior_request(tmp_path, unit, spec)
    schedule = dict(tasks=[dict(name='Cyclic', program='DriveScan', period_ms=25, priority=10)],
                    instances={mid: dict(task='Cyclic', fb_type='ReviewedDrive', mode='DriveMode', restart='DriveRestart')})
    physical = {pid: p['ide_channel'] for pid, p in pins.items()}
    config = dict(project_id=project_id, controller=unit, plan_sha256=digest(request['plan']),
                  targets_sha256=digest({unit: request['targets'][0]}), registry_sha256=project['implementation_registry']['sha256'],
                  schedule_sha256=digest(schedule), cpu='T60S0T', modules=['H16DI'], physical_points=physical,
                  offline_ports=dict(DriveMode='V100', DriveRestart='V101'),
                  scratch_bits=[f'M{i}' for i in range(100, 100 + SCRATCH_BITS_PER_INSTANCE)])
    exact = dict(schema_version=1, bindings=[config])
    args = dict(project_dir=tmp_path, unit=unit, schedule=schedule)

    first_x = next(pid for pid, address in physical.items() if address == 'X0')
    wrong = dict(schema_version=1, bindings=[dict(config, physical_points=physical | {first_x: 'X8'})])
    _pin(tmp_path, monkeypatch, CONFIG, wrong)
    output = tmp_path / 'reviewed-output'
    with pytest.raises(plcgen.GenError, match='channel disagrees with the approved source point'):
        plcgen.generate_reviewed(spec_file, output, **args)
    assert not output.exists()

    _pin(tmp_path, monkeypatch, CONFIG, exact)
    with monkeypatch.context() as missing:
        missing.setattr(plcgen.plcspec, 'reviewed_build_handoff', lambda *_: None)
        with pytest.raises(plcgen.GenError, match='requires the approved source hardware handoff'):
            plcgen.generate_reviewed(spec_file, output, **args)
    assert not output.exists()
    result = plcgen.generate_reviewed(spec_file, output, **args)
    assert result['controller'] == unit
    assert result['source_hardware_verified'] is True
    assert result['source_point_evidence_sha256'] == sha256(source_file.read_bytes()).hexdigest()
    assert result['compiled'] is result['engineering_qualified'] is result['deployment_approved'] is False
    files = {str(path.relative_to(output)): path.read_bytes() for path in output.rglob('*') if path.is_file()}
    assert {Path(name).parts[0] for name in files} == {result['artifact_controller']}
    assert [m['name'] for m in _decode(files)['modules']] == ['T60S0T', 'H16DI']
    assert plcintake.read(tmp_path) == view
