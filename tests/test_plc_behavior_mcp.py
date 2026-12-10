"""Review source-bound behavior from a ruled PDF in fresh MCP processes."""
import pytest

from test_plc_intake_mcp import call
from test_plc_ownership_mcp import _drawing, _ok


def test_behavior_review_keeps_unit_snapshot_and_source_identity(tmp_path):
    pytest.importorskip('pypdfium2')
    project = tmp_path / 'behavior'
    source = _drawing(project, caption='Bucket elevator local stop')

    def plc(name, **args):
        return call('plc-kit', 'plc_intake_' + name, project_dir=str(project), **args)

    def respond(state, question, answer, unit=None):
        return plc('clarify', unit=unit or question['unit'], snapshot=state['snapshot'],
                   answers={'question': question['key'], 'answer': answer})

    assert not call('drawing-kit', 'draw_project', project_dir=str(project)).get('isError')
    before = _ok(plc('start'))
    graph = before['mechanism_ownership']['behaviors']
    first, other = sorted(graph['questions'], key=lambda q: q['unit'])
    assert first['key'].startswith('behavior-contract:') and first['subject'] != other['subject']
    choice = 'noria:ordinary:1'
    assert choice in {row['id'] for row in first['choices']}
    assert respond(before, first, choice, other['unit']).get('isError')
    assert respond(before, first, 'noria:invented:1').get('isError')
    assert respond(before, first, 1).get('isError')
    assert _ok(plc('read')) == before

    saved = _ok(respond(before, first, choice))
    assert _ok(plc('read')) == saved
    assert respond(before, first, choice).get('isError')
    after_graph = saved['mechanism_ownership']['behaviors']
    selection, = [row for row in after_graph['rows'] if row['unit'] == first['unit']]
    assert selection['selection']['choice'] == choice and not selection['generation_allowed']
    assert other in after_graph['questions']
    withdrawn = _ok(respond(saved, first, None))
    assert first in withdrawn['mechanism_ownership']['behaviors']['questions']
    source.write_bytes(source.read_bytes() + b'\n% updated diagram\n')
    assert _ok(plc('read'))['status'] == 'stale'
    assert respond(withdrawn, first, choice).get('isError')


def _installed_plc(tmp_path, project):
    import json
    import subprocess
    import sys

    from app.net import hub, hub_bundles

    # Extract both Hub release bundle payloads into their sibling layout;
    # subprocesses must not resolve either module from the source checkout.
    tools_dir = tmp_path / 'installed' / 'tools'
    for bundle in ('plc-kit', 'plc-mechanisms'):
        files = hub.read_zip(hub_bundles.package(bundle)['blob'])
        if bundle == 'plc-kit':
            assert {'plcbehavior_evidence.py', 'plcreviewedgen.py', 'plcbehavior.py'} <= files.keys()
        else:
            assert {'implementation_plan.py', 'executable_contracts.py'} <= files.keys()
        for name, data in files.items():
            target = tools_dir / bundle / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
    kit = tools_dir / 'plc-kit'

    def rpc(method, params):
        payload = dict(jsonrpc='2.0', id=1, method=method, params=params)
        proc = subprocess.run([sys.executable, '-E', '-S', 'server.py'], cwd=kit,
                              input=json.dumps(payload) + '\n', capture_output=True,
                              text=True, check=True, timeout=30)
        reply = json.loads(proc.stdout)
        assert reply['id'] == 1 and 'error' not in reply, (reply, proc.stderr)
        return reply['result']

    assert 'plc_generate' in {row['name'] for row in rpc('tools/list', {})['tools']}

    def tool(name, **args):
        return rpc('tools/call', {'name': name, 'arguments': {'project_dir': str(project), **args}})

    return tool


@pytest.mark.parametrize('with_running_permit', [False, True])
def test_prepared_review_generates_offline_st_in_fresh_mcp(tmp_path, monkeypatch, with_running_permit):
    import hashlib
    import json
    from pathlib import Path

    from test_plc_intake_backend import plcintake, _mixed, _source
    from test_plc_mechanism_ownership import _row
    from test_plc_implementation_plan import instance, map_project, digest, running_permit

    def pinned(name, value):
        blob = json.dumps(value).encode()
        path = tmp_path / (name + '.json')
        path.write_bytes(blob)
        monkeypatch.setenv(name, str(path))
        monkeypatch.setenv(name + '_SHA256', hashlib.sha256(blob).hexdigest())

    tool = _installed_plc(tmp_path, tmp_path)

    # Synthetic parser output, not persisted reviews or a fake resolver. The
    # source manifest, opaque IDs, review state and specs use production code.
    _source(tmp_path, _mixed())
    source_manifest = plcintake._manifest(tmp_path)
    prepared = plcintake._digest(tmp_path, source_manifest)
    file = prepared['files'][0]
    fixtures = [instance('placeholder', 'PLC1', 'noria', 'ordinary')]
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
    view = _ok(tool('plc_intake_start'))
    unit = view['units'][0]['id']
    for selection in ({'ide': 'machine_expert'}, {'language': 'st'}):
        view = _ok(tool('plc_intake_clarify', unit=unit, snapshot=view['snapshot'], answers=selection))

    def answer(view, q, value):
        return _ok(tool('plc_intake_clarify', unit=unit, snapshot=view['snapshot'],
                        answers={'question': q['key'], 'answer': value}))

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
    view = _ok(tool('plc_intake_start'))
    def confirm_behavior(view):
        for _ in range(100):
            questions = view['mechanism_ownership']['behaviors']['questions']
            if not questions:
                break
            q = questions[0]
            key = q['key'].split(':')
            if key[0] == 'behavior-role':
                choice = hashed[':'.join(key[2:])][key[1]]['point']['id']
            else:
                assert len(q['choices']) == 1, q
                choice = q['choices'][0]['id']
            view = answer(view, q, choice)
        assert not view['mechanism_ownership']['behaviors']['questions']
        return view

    view = confirm_behavior(view)
    assert view == _ok(tool('plc_intake_read'))

    def author(overwrite=False):
        path = Path(_ok(tool('plc_spec_new', unit=unit, overwrite=overwrite))['file'])
        spec = json.loads(path.read_bytes())
        _, mechanisms, _ = plcintake.ownership_context(tmp_path, unit)
        authored_rows = []
        for idx, mechanism in enumerate(mechanisms):
            declaration = {k: mechanism['behavior'][k] for k in ('selection', 'bindings', 'dependencies', 'style')}
            authored = {'id': f'M{idx}', 'source_mechanism_id': mechanism['id'], 'source_behavior': declaration, 'source_signals': {}}
            for direction in ('in', 'out'):
                roles = [r for r in declaration['bindings'] if r['direction'] == {'in': 'input', 'out': 'output'}[direction]]
                authored[direction] = {r['role']: r['channel'] for r in roles}
                authored['source_signals'][direction] = {r['role']: r['signal'] for r in roles}
            authored_rows.append(authored)
        spec['mechanisms'] = authored_rows
        path.write_text(json.dumps(spec), encoding='utf-8')
        return path

    path = author()
    schedule = dict(tasks=[dict(name='Cyclic', program='DriveScan', period_ms=25, priority=10)],
                    instances={mid: dict(task='Cyclic', fb_type=f'ReviewedDrive{idx}', mode='DriveMode', restart='DriveRestart')
                               for idx, mid in enumerate(ids.values())})
    output = tmp_path / 'generated'
    def generate(**args):
        return tool('plc_generate', unit=unit, schedule=schedule, out_dir=str(output), **args)

    original = path.read_bytes()
    if with_running_permit:
        forged = json.loads(original)
        consumer_row = next(row for row in forged['mechanisms'] if row['source_mechanism_id'] == ids['101'])
        edge, = consumer_row['source_behavior']['dependencies']['edges']
        edge['target'] = 'mechanism:' + 'f' * 24
        path.write_text(json.dumps(forged), encoding='utf-8')
        blocked = generate()
        assert blocked.get('isError') and 'source_behavior' in blocked['content'][0]['text'], blocked
        assert not output.exists()
        path.write_bytes(original)
        # Two explicitly scheduled tasks are valid in isolation, but a reviewed
        # running edge cannot cross tasks: both must observe the same scan.
        separated = json.loads(json.dumps(schedule))
        separated['tasks'].append(dict(name='Separate', program='SeparateScan', period_ms=25, priority=11))
        separated['instances'][ids['102']]['task'] = 'Separate'
        denied = tool('plc_generate', unit=unit, schedule=separated, out_dir=str(output))
        assert denied.get('isError') and 'task' in denied['content'][0]['text'].lower(), denied
        assert not output.exists() and path.read_bytes() == original
    missing_schedule = tool('plc_generate', unit=unit, out_dir=str(output))
    assert missing_schedule.get('isError') and 'schedule' in missing_schedule['content'][0]['text']
    assert not output.exists() and path.read_bytes() == original
    result = _ok(generate())
    assert result['status'] == 'offline_reviewed_draft'
    assert result['compiled'] is False and result['deployment_approved'] is False
    program = next(output.rglob('DriveScan.st'))
    rendered = program.read_text()
    assert 'DelayMs := UDINT#75' in rendered
    if with_running_permit:
        from plccontractplan import _artifact_id
        edge, = result['running_permits']
        producer = _artifact_id(ids['102'], 'Mechanism')
        consumer = _artifact_id(ids['101'], 'Mechanism')
        assert (edge['consumer'], edge['producer']) == (ids['101'], ids['102'])
        assert rendered.index(producer + '(') < rendered.index(consumer + '(')
        assert f'{producer}.DriveCommand AND RunFb_{producer}' in rendered
        from plcgen import plcspec
        request = plcspec.source_behavior_request(tmp_path, unit, json.loads(original),
                                                  dependency_adapter='running_permit_v1')
        assert request['dependency_adapter'] == 'running_permit_v1'
        qualified = plcspec.require_source_behavior(tmp_path, unit, json.loads(original),
                                                    dependency_adapter=request['dependency_adapter'])
        assert qualified['dependency_graph']['edges'] == result['running_permits']
        assert result['plan_sha256'] == digest(request['plan'])
        assert result['targets_sha256'] == digest({target['controller']: target for target in request['targets']})
    assert path.read_bytes() == original
    program.write_bytes(program.read_bytes() + b'\n(* manual edit *)\n')
    edited = program.read_bytes()
    assert generate().get('isError') and program.read_bytes() == edited
    assert generate(style='unreviewed').get('isError') and program.read_bytes() == edited

    q = next(r for r in view['mechanism_ownership']['behaviors']['reviews'] if r['key'].startswith('behavior-style:'))
    only_choice, = q['choices']
    view = answer(view, q, None)
    output = tmp_path / 'recovered'
    assert generate().get('isError') and not output.exists()
    view = confirm_behavior(answer(view, q, only_choice['id']))
    assert view == _ok(tool('plc_intake_read'))
    author(overwrite=True)
    assert _ok(generate())['status'] == 'offline_reviewed_draft'

    source = tmp_path / next(iter(source_manifest))
    source.write_bytes(source.read_bytes() + b'\n% edited source\n')
    output = tmp_path / 'changed-source'
    assert _ok(tool('plc_intake_read'))['status'] == 'stale'
    assert generate().get('isError') and not output.exists()


def test_installed_generation_rejects_unapproved_running_permit(tmp_path, monkeypatch):
    import json
    from pathlib import Path

    from test_plc_source_behavior import prepare_reviewed_drive_fixture

    project = tmp_path / 'project'
    project.mkdir()
    tool = _installed_plc(tmp_path, project)
    unit, mids, _, authored, *_ = prepare_reviewed_drive_fixture(project, monkeypatch, dependency='unverified')
    path = Path(_ok(tool('plc_spec_new', unit=unit))['file'])
    data = json.loads(path.read_bytes())
    data['mechanisms'] = authored['mechanisms']
    original = json.dumps(data).encode()
    path.write_bytes(original)
    schedule = dict(tasks=[dict(name='Cyclic', program='DriveScan', period_ms=25, priority=10)],
                    instances={mid: dict(task='Cyclic', fb_type=f'Drive{position}', mode='DriveMode', restart='DriveRestart')
                               for position, mid in mids.items()})
    output = project / 'blocked'
    response = tool('plc_generate', unit=unit, schedule=schedule, out_dir=str(output))
    assert response.get('isError') and 'не квалифицировано' in response['content'][0]['text'], response
    assert not output.exists() and path.read_bytes() == original
