"""Exercise actual registry policy resolution, ST rendering and write gates."""
from copy import deepcopy
from hashlib import sha256
import json
import shutil
import subprocess
from pathlib import Path
import sys

import pytest

from test_plc_implementation_plan import instance, persist, plan_for

sys.path.append(str(Path(__file__).resolve().parents[1] / 'hub/seed/plc-kit'))
import plcgen
import plcmechanisms
import plcreviewedgen


def test_exact_registry_policy_becomes_st_and_preserves_original_files(tmp_path, monkeypatch):
    plan, targets, records = plan_for(instance())
    pin = plan['instances'][0]['contract']
    scope = plan['controllers'][0]
    points = plan['points']
    module, _ = plcmechanisms._api()
    template = module.Catalog().call('detail', dict(family='noria', variant='ordinary', revision=1))['contract']
    contract = dict(template, **pin, roles=[dict(id=port['role'], direction=point['direction'],
        plc_type=point['plc_type'], polarity=point['polarity'], meaning=port['pin'], fail_state='off', required=True)
        for port, point in zip(records[0]['ports'], points)], features=[], dependencies=[])
    registry, digest = persist(tmp_path, records)
    catalog = module.Catalog([contract], implementation_registry=registry, implementation_registry_sha256=digest)
    schedule = dict(tasks=[dict(name='Cyclic', program='DriveScan', period_ms=25, priority=10)],
                    instances={'C1': dict(task='Cyclic', fb_type='ReviewedDrive', mode='DriveMode', restart='DriveRestart')})
    original_api = plcmechanisms._api
    monkeypatch.setattr(plcmechanisms, '_api', lambda **_: (module, catalog))
    spec = tmp_path / 'source.json'
    spec.write_text('{"source_ownership":{"unit":"PLC1"}}')
    checked = []
    request = dict(plan=plan, targets=targets)
    def source_request(project, unit, spec):
        checked.append((project, unit))
        return request
    monkeypatch.setattr(plcgen.plcspec, 'source_behavior_request', source_request)
    output = tmp_path / 'generated'
    result = plcgen.generate_reviewed(spec, output, project_dir=tmp_path, unit=scope['controller'],
                                      schedule=schedule)
    assert checked == [(tmp_path, scope['controller'])] * 2
    assert result['compiled'] is False and result['deployment_approved'] is False
    source = (output / 'PLC1/Programs/DriveScan.st').read_text()
    assert 'DelayMs := UDINT#75' in source and 'ScanMs := UDINT#25' in source
    assert 'StopAsserted := (NOT ContractInputs.' in source and 'Permitted := (ContractInputs.' in source
    generated = {p: p.read_bytes() for p in output.rglob('*') if p.is_file()}
    with pytest.raises(plcgen.GenError, match='already exists'):
        plcgen.generate_reviewed(spec, output, project_dir=tmp_path, unit=scope['controller'],
                                 schedule=schedule)
    assert {p: p.read_bytes() for p in output.rglob('*') if p.is_file()} == generated
    changed = deepcopy(plan)
    changed['points'][0]['address'] = '%IX99.0'
    request['plan'] = changed
    rejected = tmp_path / 'rejected'
    with pytest.raises(plcgen.GenError, match='binding_revision_mismatch'):
        plcgen.generate_reviewed(spec, rejected, project_dir=tmp_path, unit=scope['controller'],
                                 schedule=schedule)
    assert not rejected.exists()
    monkeypatch.setattr(plcmechanisms, '_api', original_api)
    evidence = tmp_path / 'review.txt'
    evidence.write_bytes(b'test only')
    project_map = tmp_path / 'project-map.json'
    project_map.write_text(json.dumps(dict(schema_version=1, projects=[dict(project_id=plan['project_id'],
        implementation_registry=dict(path=str(registry), sha256=digest),
        review_evidence=[dict(path=str(evidence), sha256=sha256(evidence.read_bytes()).hexdigest())])])))
    monkeypatch.setenv('SYSAI_PLC_MECHANISM_IMPLEMENTATION_MAP', str(project_map))
    monkeypatch.setenv('SYSAI_PLC_MECHANISM_IMPLEMENTATION_MAP_SHA256', sha256(project_map.read_bytes()).hexdigest())
    _, loaded = original_api(project_id=plan['project_id'], implementations=True)
    assert loaded.call('implementation_plan', dict(plan=plan, targets=targets))['status'] == 'draft_candidate'
    with pytest.raises(plcmechanisms.BindingError, match='No operator implementation configuration'):
        original_api(project_id='another-project', implementations=True)
    evidence.write_bytes(b'new unreviewed bytes')
    with pytest.raises(plcmechanisms.BindingError, match='Cannot load'):
        original_api(project_id=plan['project_id'], implementations=True)


def test_managed_catalog_uses_exact_reviewed_style_on_unqualified_family(tmp_path, monkeypatch):
    from test_plc_implementation_plan import map_project
    plan, targets, records = plan_for(instance('mechanism:abcd', 'PLC1', 'noria', 'ordinary'))
    plan['instances'][0]['contract']['revision'] = 1
    records[0]['contract_pin']['revision'] = 1
    project_map = tmp_path / 'map.json'
    project_map.write_text(json.dumps(dict(schema_version=1, projects=[map_project(tmp_path, records)])))
    monkeypatch.setenv('SYSAI_PLC_MECHANISM_IMPLEMENTATION_MAP', str(project_map))
    monkeypatch.setenv('SYSAI_PLC_MECHANISM_IMPLEMENTATION_MAP_SHA256', sha256(project_map.read_bytes()).hexdigest())
    schedule = dict(tasks=[dict(name='Cyclic', program='DriveScan', period_ms=25, priority=10)],
                    instances={'mechanism:abcd': dict(task='Cyclic', fb_type='ReviewedDrive', mode='DriveMode', restart='DriveRestart')})
    import plcbehavior_evidence as source_evidence
    mid = 'mechanism:abcd'
    cid = 'PLC1'
    scope, inst = plan['controllers'][0], plan['instances'][0]
    pins = {point['id']: dict(unit=cid, ide_channel=f'P{i}', address=point['address'],
                             plc_type=point['plc_type'], polarity=point['polarity'])
            for i, point in enumerate(plan['points'])}
    context = dict(project_id=plan['project_id'], points=pins,
                   catalog=plcmechanisms.project_implementation_catalog(plan['project_id']))
    card = dict(id=cid, cabinet_id=scope['cabinet'], line_id=scope['line'])
    picks = dict(ide='machine_expert', language='st')
    choice, = source_evidence.styles(context, card, picks, mid, inst['contract'])
    review = dict(rows=[dict(unit=cid, source_mechanism_id=mid, selection=dict(contract=inst['contract']),
                             style=dict(record=choice['style'], dependencies=choice['dependencies']),
                             dependencies=dict(status='none_declared'),
                             bindings=[dict(b, signal=b['point'], channel=pins[b['point']]['ide_channel'])
                                       for b in inst['bindings']])])
    request = source_evidence.request(context, card, picks, review)
    # Filesystem ownership/revision is covered by the intake lifecycle tests.
    # At this seam keep the real backend request assembly and pinned catalog.
    monkeypatch.setattr(plcgen.plcspec, 'source_behavior_request', lambda *_: request)
    spec = tmp_path / 'source.json'
    spec.write_text('{"source_ownership":{"unit":"PLC1"}}')
    output = tmp_path / 'generated'
    result = plcgen.generate_reviewed(spec, output, project_dir=tmp_path, unit=cid, schedule=schedule)
    assert result['compiled'] is False
    assert (output / 'PLC1/Programs/DriveScan.st').is_file()
    monkeypatch.delenv('SYSAI_PLC_MECHANISM_HAIWELL_NATIVE_CONFIG', raising=False)
    monkeypatch.delenv('SYSAI_PLC_MECHANISM_HAIWELL_NATIVE_CONFIG_SHA256', raising=False)
    for environment, adapter, installed_error in (
        ('Machine Expert', 'plcreviewedmeld.py', 'style_target_mismatch'),
        ('Haiwell Happy', 'plcreviewedhaiwell.py', 'operator-pinned native configuration'),
    ):
        adapter_path = Path(plcmechanisms.__file__).with_name(adapter)
        error = installed_error if adapter_path.is_file() else 'LD is unsupported'
        with pytest.raises(plcreviewedgen.gen.DraftError, match=error):
            plcreviewedgen.prepare(plan, [dict(controller='PLC1', environment=environment, language='LD')], schedule)


_ME_LD_REQUIRED = pytest.mark.skipif(
    not Path(plcmechanisms.__file__).with_name('plcreviewedmeld.py').is_file(),
    reason='requires integrated Machine Expert LD adapter',
)


@pytest.mark.parametrize(('language', 'with_running_permit', 'low_output'), [
    ('st', False, False), ('st', True, False),
    pytest.param('ld', False, False, marks=_ME_LD_REQUIRED),
    pytest.param('ld', False, True, marks=_ME_LD_REQUIRED),
    pytest.param('ld', True, False, marks=_ME_LD_REQUIRED),
])
def test_persisted_review_generates_and_rejects_stale_spec(tmp_path, monkeypatch, language,
                                                        with_running_permit, low_output, tmp_path_factory):
    from test_plc_intake_backend import plcintake, _mixed, _source
    from test_plc_mechanism_ownership import _row
    from plcgen import plcspec
    import hashlib
    from test_plc_implementation_plan import instance, map_project, digest, running_permit

    def pinned(name, value):
        blob = json.dumps(value).encode()
        path = tmp_path / (name + '.json')
        path.write_bytes(blob)
        monkeypatch.setenv(name, str(path))
        monkeypatch.setenv(name + '_SHA256', hashlib.sha256(blob).hexdigest())

    pages = _mixed()
    if language == 'ld' and not with_running_permit:
        # Use the exact connector variant present in the archived hardware kit.
        # Intake must approve that same SKU rather than substituting at build time.
        pages = [[(x, y, text.replace('Module 1 TM3DI16', 'Module 1 TM3DI16K'))
                  for x, y, text in page] for page in pages]
    _source(tmp_path, pages)
    source_manifest = plcintake._manifest(tmp_path)
    prepared = plcintake._digest(tmp_path, source_manifest)
    file = prepared['files'][0]
    fixtures = [instance('placeholder', 'PLC1', 'noria', 'ordinary')]
    if low_output:
        _, _, points, _, record = fixtures[0]
        next(p for p in points if p['direction'] == 'output')['polarity'] = 'low'
        next(p for p in record['style']['signals'] if p['direction'] == 'output')['polarity'] = 'low'
    if with_running_permit:
        fixtures.append(instance('producer', 'PLC1', 'noria', 'ordinary', offset=20, feedback=True))
    rows, observations = [], []
    channels = {'input': 0, 'output': 0}
    for position, (_, _, points, _, _) in enumerate(fixtures, 101):
        for point in points:
            direction = point['direction']
            output = direction == 'output'
            channel = f'{"Q" if output else "I"}{channels[direction]}'
            channels[direction] += 1
            j = len(rows)
            row = {**_row(pin=channel, caption=f'Documented terminal {j}'),
                   'group': 'do' if output else 'di', 'wire': f'W{j}', 'x': 12 + j}
            rows.append(row)
            observations.append({**row, 'sha256': file['sha256'], 'status': 'explicit_position',
                                 'position': str(position), 'family': 'elevator', 'variant': 'ordinary'})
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
    by_channel = {signal['pin']: signal for signal in signals}
    ids = {m['position']: m['id'] for m in mechanisms}
    card = view['units'][0]
    pins, hashed, records = {}, {}, []
    cursor = 0
    for position, (_, _, points, inst, record) in enumerate(fixtures, 101):
        mid = ids[str(position)]
        record.update(instance=mid, controller=unit, line=card['line_id'], cabinet=card['cabinet_id'],
                      contract_pin={'family': 'noria', 'variant': 'ordinary', 'revision': 1})
        record['style']['language'] = language.upper()
        bindings = {}
        for row, point, b in zip(rows[cursor:], points, inst['bindings']):
            signal = by_channel[row['channel']]
            sid = signal['id']
            pins[sid] = {k: point[k] for k in ('address', 'plc_type', 'polarity')} | {'unit': unit, 'ide_channel': signal['ide_channel']}
            bindings[b['role']] = {'binding': {**b, 'point': sid}, 'point': {**point, 'id': sid, 'controller': unit}}
        cursor += len(points)
        hashed[mid] = bindings
        record['bindings_sha256'] = digest(bindings)
        records.append(record)
    if with_running_permit:
        records[0]['dependencies'] = [running_permit(records[1])]
    project = records[0]['project_id']
    monkeypatch.setenv('SYSAI_PLC_MECHANISM_PROJECT_ID', project)
    pinned('SYSAI_PLC_PROJECT_EVIDENCE', {'project_id': project, 'sources': source_manifest, 'points': pins})
    pinned('SYSAI_PLC_MECHANISM_IMPLEMENTATION_MAP', {'schema_version': 1, 'projects': [map_project(tmp_path, records)]})
    view = plcintake.start(tmp_path, prepared=True)
    for _ in range(100):
        questions = view['mechanism_ownership']['behaviors']['questions']
        if not questions:
            break
        q = questions[0]
        key = q['key'].split(':')
        if key[0] == 'behavior-role':
            role, mid = key[1], ':'.join(key[2:])
            choice = hashed[mid][role]['point']['id']
        else:
            assert len(q['choices']) == 1, q
            choice = q['choices'][0]['id']
        view = answer(view, q, choice)
    assert view == plcintake.read(tmp_path)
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
                    instances={mid: dict(task='Cyclic', fb_type=f'ReviewedDrive{idx}', mode='DriveMode', restart='DriveRestart')
                               for idx, mid in enumerate(ids.values())})
    output = tmp_path / 'generated'
    action = dict(project_dir=tmp_path, unit=unit, schedule=schedule)
    if language == 'ld' or not with_running_permit:
        kit = Path(plcmechanisms.__file__).resolve().parent
        installed = tmp_path / 'installed'
        for bundle in (kit, kit.parent / 'plc-mechanisms'):
            shutil.copytree(bundle, installed / bundle.name, ignore=shutil.ignore_patterns('__pycache__', 'me_kit'))

        if language == 'st':
            (installed / kit.name / 'plcreviewedmeld.py').unlink(missing_ok=True)

        def mcp_call(tool, **arguments):
            payload = dict(jsonrpc='2.0', id=1, method='tools/call', params=dict(name=tool, arguments=arguments))
            response = subprocess.run([sys.executable, str(installed / kit.name / 'server.py')],
                                      input=json.dumps(payload) + '\n', text=True, encoding='utf-8',
                                      capture_output=True, check=True, cwd=installed, timeout=30)
            body = json.loads(response.stdout)
            assert 'error' not in body, body
            return body['result']

        def mcp_generate(destination):
            return mcp_call('plc_generate', spec_file=str(spec_file), out_dir=str(destination),
                            project_dir=str(tmp_path), unit=unit, schedule=schedule)

        response = mcp_generate(output)
        if low_output:
            assert response.get('isError'), response
            assert 'requires a reviewed active-high point' in response['content'][0]['text']
            assert not output.exists()
            return
        assert not response.get('isError'), response
        result = response['structuredContent']
        evidence_file = tmp_path / 'synthetic-evidence.txt'
        previous = evidence_file.read_bytes()
        try:
            evidence_file.write_bytes(previous + b'changed')
            rejected = tmp_path / 'changed-evidence-output'
            assert mcp_generate(rejected).get('isError')
            assert not rejected.exists()
        finally:
            evidence_file.write_bytes(previous)
    else:
        result = plcgen.generate_reviewed(spec_file, output, **action)
    assert result['compiled'] is False and result['deployment_approved'] is False
    foreign = tmp_path / 'other-managed-project'
    foreign_state = foreign / plcintake.STATE
    foreign_state.parent.mkdir(parents=True)
    foreign_state.write_bytes((tmp_path / plcintake.STATE).read_bytes())
    alias = tmp_path / 'alias-to-other-project'
    alias.symlink_to(foreign, target_is_directory=True)
    for parent in (foreign, alias):
        with pytest.raises(plcgen.GenError, match='different managed project'):
            plcgen.generate_reviewed(spec_file, parent / 'foreign-output', **action)
    assert not (foreign / 'foreign-output').exists()
    assert foreign_state.read_bytes() == (tmp_path / plcintake.STATE).read_bytes()
    files = [p for p in output.rglob('DriveScan.st')]
    program, = files
    original = program.read_text()
    if with_running_permit:
        edge, = result['running_permits']
        producer = plcreviewedgen.translation._artifact_id(ids['102'], 'Mechanism')
        consumer = plcreviewedgen.translation._artifact_id(ids['101'], 'Mechanism')
        assert (edge['consumer'], edge['producer']) == (ids['101'], ids['102'])
        if language == 'ld':
            import meldtyped

            sample, producer_net, consumer_net = meldtyped.loads(original.split('{LD}', 1)[1].split('{/LD}', 1)[0])
            producer_call, consumer_call = producer_net['call'][1], consumer_net['call'][1]
            assert [producer_call['instance'], consumer_call['instance']] == [producer, consumer]
            assert sample['coils'][0]['var'] == f'RunFb_{producer}'
            assert producer_call['inputs'][producer_call['pins'].index('Feedback')] == ('var', f'RunFb_{producer}')
            permit = consumer_call['inputs'][consumer_call['pins'].index('Permitted')]
            assert f'{producer}.DriveCommand' in repr(permit) and f'RunFb_{producer}' in repr(permit)
        else:
            assert original.index(producer + '(') < original.index(consumer + '(')
            assert f'{producer}.DriveCommand AND RunFb_{producer}' in original
    if language == 'ld':
        assert '{LD}\n' in original and '{/LD}' in original
        assert 'UDINT#75' in original and 'UDINT#25' in original
        assert json.loads(next(output.rglob('draft.json')).read_text())['language'] == 'LD'
        if not with_running_permit:
            import hwcat
            import mekit
            import plcproj

            src = program.parents[1]
            meta = json.loads((src / 'project.json').read_text())
            assert meta['reviewed_source']['unit'] == unit
            assert meta['controller'] == card['controller']
            hardware = hwcat.find_controller(card['controller'])
            cpu = hardware['cpu']['model']
            modules = [mod['model'] for mod in hardware['modules']]
            template = tmp_path / 'matching.project'
            mekit.compose(cpu, modules, str(template))
            native = installed / (src.name + '.project')
            built = mcp_call('plc_project_build', src_dir=str(src), out_file=str(native),
                             template_file=str(template), io='clear')
            assert not built.get('isError') and native.is_file(), built
            report = built['structuredContent']
            assert not report['verify'] and 'DriveScan' in report['created'], report
            archive = plcproj.open_project(str(native))
            application = archive.application().name
            bound = {(row['device'], row['channel']): row['variable']
                     for row in archive.io_channels() if row['variable']}
            expected = {(row['device'], row['channel']): f'{application}.{row["variable"]}'
                        for row in json.loads((src / 'io_map.json').read_text())}
            assert len(expected) == len(pins)
            assert bound == expected

            detached = shutil.copytree(src, tmp_path_factory.mktemp('detached-reviewed-ld') / src.name)
            detached_native = installed / 'detached.project'
            detached_result = mcp_call('plc_project_build', src_dir=str(detached), out_file=str(detached_native),
                                       template_file=str(template), io='clear')
            assert detached_result.get('isError') and not detached_native.exists(), detached_result
            assert 'отдельная копия черновика не собирается' in detached_result['content'][0]['text'], detached_result

            wrong = tmp_path / 'wrong.project'
            mekit.compose(cpu, [*modules, 'TM3DI32K'], str(wrong))
            refused = installed / 'wrong-native.project'
            built = mcp_call('plc_project_build', src_dir=str(src), out_file=str(refused),
                             template_file=str(wrong), io='clear')
            assert built.get('isError') and 'Состав шаблона не совпадает' in built['content'][0]['text'], built
            assert not refused.exists()

    else:
        assert 'DelayMs := UDINT#75' in original
        assert 'ScanMs := UDINT#25' in original
    assert plcintake.read(tmp_path) == view
    program.write_text(original + '\n(* manual edit *)\n')
    edited_files = {p: p.read_bytes() for p in output.rglob('*') if p.is_file()}
    with pytest.raises(plcgen.GenError, match='already exists'):
        plcgen.generate_reviewed(spec_file, output, **action)
    assert edited_files == {p: p.read_bytes() for p in output.rglob('*') if p.is_file()}

    q = next(r for r in view['mechanism_ownership']['behaviors']['reviews'] if r['key'].startswith('behavior-style:'))
    answer(view, q, None)
    rejected = tmp_path / 'stale-output'
    if language == 'ld':
        assert mcp_generate(rejected).get('isError')
        assert not rejected.exists()
        if not with_running_permit:
            stale_native = installed / 'stale-native.project'
            built = mcp_call('plc_project_build', src_dir=str(src), out_file=str(stale_native),
                             template_file=str(template), io='clear')
            assert built.get('isError') and not stale_native.exists(), built
    with pytest.raises(plcspec.SpecError, match='ревизии'):
        plcgen.generate_reviewed(spec_file, rejected, **action)
    assert not rejected.exists()
    with pytest.raises(plcspec.SpecError, match='ревизии'):
        plcgen.generate_reviewed(spec_file, output, **action)
    assert edited_files == {p: p.read_bytes() for p in output.rglob('*') if p.is_file()}


def test_running_permit_emits_current_scan_feedback_gate_and_orders_calls():
    from test_hub_seed_plc_contract_gen import _instance, _controller
    gen = plcreviewedgen.gen
    upstream, downstream = _instance('Lift', True), _instance('Belt')
    upstream['inputs']['Feedback'] = dict(symbol='LiftFeedback', invert=True)
    project = dict(controllers=[_controller('PLC1', downstream, upstream)])
    files = gen.render(project, reviewed_running_permits=[('Belt', 'Lift', 'enable')])
    program = files['PLC1/Programs/Main.st'].decode()
    assert program.index('Lift(') < program.index('Belt(')
    assert 'RunFb_Lift := NOT ContractInputs.LiftFeedback;' in program
    assert program.index('RunFb_Lift :=') < program.index('Lift(')
    assert 'Feedback := RunFb_Lift' in program
    assert 'Permitted := ((ContractInputs.BeltEnable AND (Lift.DriveCommand AND RunFb_Lift)))' in program
    assert json.loads(files['PLC1/draft.json'])['reviewed_running_permits'] == [['Belt', 'Lift', 'enable']]
    with pytest.raises(gen.DraftError, match='physical feedback'):
        gen.render(project, reviewed_running_permits=[('Lift', 'Belt', 'enable')])
    with pytest.raises(gen.DraftError, match='distinct endpoints'):
        gen.render(project, reviewed_running_permits=[('Belt', 'Belt', 'enable')])
    with pytest.raises(gen.DraftError, match='distinct endpoints'):
        gen.render(project, reviewed_running_permits=[('Belt', 'DifferentPLC', 'enable')])
    both_feedback = dict(controllers=[_controller('PLC1', _instance('A', True), _instance('B', True))])
    with pytest.raises(gen.DraftError, match='cycle'):
        gen.render(both_feedback, reviewed_running_permits=[('A', 'B', 'enable'), ('B', 'A', 'enable')])
    separate = dict(controllers=[_controller('PLC1', downstream), _controller('PLC2', upstream)])
    with pytest.raises(gen.DraftError, match='one PLC'):
        gen.render(separate, reviewed_running_permits=[('Belt', 'Lift', 'enable')])


def test_running_permit_reference_trace_stop_feedback_loss_reset_restart():
    from test_hub_seed_plc_contract_gen import _instance
    from test_plc_implementation_plan import run_trace

    def scans(start=False, stop=False, restart='none', reset=False, trip=False, feedback=None, enable=True):
        return dict(duration_ms=10, restart=restart, mode='manual', manual_start=start, auto_start=False, reset=reset,
                    stops=dict(local=stop, remote=False), permits=dict(enable=enable), faults=dict(trip=trip),
                    feedback=feedback)

    steps = [  # Lift inputs, Belt start; expected Lift command, Belt command.
        (scans(restart='cold', feedback=False), False, False, False),
        (scans(start=True, feedback=False), True, False, False),
        (scans(feedback=False), True, True, False),  # command != proven running
        (scans(feedback=True), True, True, False),  # held request cannot start on permit return
        (scans(feedback=True), False, True, False),
        (scans(feedback=True), True, True, False),
        (scans(feedback=True), False, True, True),
        (scans(feedback=False), False, True, False),  # first missing-feedback scan
        (scans(feedback=False), True, False, False),  # timeout latches producer
        (scans(feedback=True, reset=True, trip=True), True, False, False),
        (scans(feedback=True), True, False, False),
        (scans(feedback=True, reset=True), True, False, False),
        (scans(feedback=True), True, False, False),
        (scans(start=True, feedback=True), True, False, False),
        (scans(feedback=True), True, True, False),
        (scans(feedback=True), False, True, False),
        (scans(feedback=True), True, True, False),
        (scans(feedback=True), False, True, True),
        (scans(feedback=True, stop=True), True, False, False),  # no one-scan lag
        (scans(feedback=True), True, False, False),
        (scans(start=True, feedback=True), True, False, False),
        (scans(feedback=True), True, True, False),
        (scans(feedback=True), False, True, False),
        (scans(feedback=True), True, True, False),
        (scans(feedback=True), False, True, True),
        (scans(feedback=True, restart='warm'), True, False, False),
        (scans(feedback=True), True, False, False),
    ]
    up_contract = _instance('Lift', True)['contract']
    down_contract = _instance('Belt')['contract']
    up_trace = run_trace(up_contract, [up for up, *_ in steps])
    assert not up_trace['scan_errors']
    actual_up = [f['outputs']['drive_command'] for f in up_trace['frames']]
    assert actual_up == [expected for _, _, expected, _ in steps]
    down_trace = run_trace(down_contract, [scans(start=start, restart=up['restart'], enable=command and up['feedback'])
                                          for (up, start, _, _), command in zip(steps, actual_up)])
    assert not down_trace['scan_errors']
    assert [f['outputs']['drive_command'] for f in down_trace['frames']] == [last for *_, last in steps]
    assert [f['outputs']['fault_latched'] for f in up_trace['frames'][8:12]] == [True, True, True, False]


def test_project_catalog_running_permit_lowers_to_st(tmp_path, monkeypatch):
    from test_plc_implementation_plan import dependency, map_project, running_permit
    plan, targets, records = plan_for(instance('Consumer', 'PLC1', 'noria', 'ordinary'),
                                       instance('Producer', 'PLC1', 'noria', 'ordinary', offset=16, feedback=True))
    for inst, record in zip(plan['instances'], records):
        inst['contract']['revision'] = record['contract_pin']['revision'] = 1
    records[0]['dependencies'] = [running_permit(records[1])]
    plan['dependencies'] = [dependency('Consumer', 'Producer')]
    path = tmp_path / 'project-map.json'
    path.write_text(json.dumps(dict(schema_version=1, projects=[map_project(tmp_path, records)])))
    monkeypatch.setenv('SYSAI_PLC_MECHANISM_IMPLEMENTATION_MAP', str(path))
    monkeypatch.setenv('SYSAI_PLC_MECHANISM_IMPLEMENTATION_MAP_SHA256', sha256(path.read_bytes()).hexdigest())
    schedule = dict(tasks=[dict(name='Cyclic', program='DriveScan', period_ms=25, priority=10)],
                    instances={name: dict(task='Cyclic', fb_type='FB_' + name, mode='DriveMode', restart='DriveRestart')
                               for name in ['Consumer', 'Producer']})
    files, evidence = plcreviewedgen.prepare(plan, targets, schedule)
    st = files['PLC1/Programs/DriveScan.st'].decode()
    assert st.index('Producer(') < st.index('Consumer(')
    assert 'Producer.DriveCommand AND RunFb_Producer' in st
    assert evidence['running_permits'][0]['consumer_pin'] == 'permits.healthy'
    result = dict(status='draft_candidate', dependency_graph=None)
    with pytest.raises(plcreviewedgen.gen.DraftError, match='explicitly approve'):
        plcreviewedgen._running_permits(plan, result, 'PLC1')
    schedule['tasks'].append(dict(name='Other', program='OtherScan', period_ms=25, priority=10))
    schedule['instances']['Producer']['task'] = 'Other'
    with pytest.raises(plcreviewedgen.gen.DraftError, match='one cyclic task'):
        plcreviewedgen.prepare(plan, targets, schedule)
