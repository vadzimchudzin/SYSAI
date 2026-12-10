"""Exercise installed library contracts through the offline intake and spec lifecycle."""
import json

import pytest

from test_plc_intake_backend import plcintake, _mixed, _source
from test_plc_mechanism_ownership import _fixture, _row
import plcbehavior
import plcownership
import plcspec


def _observed(family='elevator', variant=''):
    f, units = _fixture(_row())
    f['mechanism_observations'][0].update(family=family, variant=variant)
    return f, units


def test_variants_are_candidates_only_and_printed_z_cannot_select_ordinary():
    f, units = _observed()
    ownership = plcownership.project([f], units, {})
    first = plcbehavior.project(ownership, units, {})
    q, = first['questions']
    assert {'noria:ordinary:1', 'noria:z:1'} <= {c['id'] for c in q['choices']}
    assert first['rows'][0]['selection'] is None
    f['mechanism_observations'][0]['variant'] = 'z'
    ownership = plcownership.project([f], units, {})
    blocked = plcbehavior.project(ownership, units, {q['key']: 'noria:ordinary:1'})
    assert blocked['rows'][0]['selection'] is None
    assert [c['id'] for c in blocked['questions'][0]['choices']] == ['noria:z:1']
    selected = plcbehavior.project(ownership, units, {q['key']: 'noria:z:1'})
    row, = selected['rows']
    assert row['selection']['contract']['variant'] == 'z'
    assert row['issues'] and not row['generation_allowed']
    assert all(not q['choices'] for q in selected['questions'] if q['key'].startswith('behavior-style:'))


def test_intake_behavior_snapshot_reopen_revision_and_source_drift(tmp_path, monkeypatch):
    src = _source(tmp_path, _mixed())
    digest = plcintake._digest(tmp_path, plcintake._manifest(tmp_path))
    f = digest['files'][0]
    row = _row()
    f['wiring_rows'] = [row]
    f['mechanism_observations'] = [{**row, 'sha256': f['sha256'], 'status': 'explicit_position',
                                   'position': '101', 'family': 'elevator', 'role': 'local_stop'}]
    (tmp_path / '_work/drawing/scheme.json').write_text(json.dumps(digest))
    ac = plcintake.start(tmp_path, prepared=True)
    a, b = (u['id'] for u in ac['units'])

    def answer(snapshot, q, value, unit=None):
        return plcintake.clarify(tmp_path, unit or q['unit'], snapshot['snapshot'],
                                 {'question': q['key'], 'answer': value})

    q, = ac['mechanism_ownership']['questions']
    ac = answer(ac, q, a)
    q, = ac['mechanism_ownership']['behaviors']['questions']
    prior = plcintake.ownership_revision(tmp_path, a)
    other = plcintake.ownership_revision(tmp_path, b)
    with pytest.raises(plcintake.IntakeError):
        answer(ac, q, 'noria:ordinary:1', b)
    ac2 = answer(ac, q, 'noria:ordinary:1')
    assert ac2 == plcintake.read(tmp_path)
    assert plcintake.ownership_revision(tmp_path, a) != prior
    assert plcintake.ownership_revision(tmp_path, b) == other
    with pytest.raises(plcintake.IntakeError, match='снимок устарел'):
        answer(ac, q, 'noria:z:1')
    binding, mechanisms, signals = plcintake.ownership_context(tmp_path, a)
    m, = mechanisms
    signal, = signals
    declaration = {k: m['behavior'][k] for k in ('selection', 'bindings', 'dependencies', 'style')}
    spec = {'source_ownership': binding, 'mechanisms': [{'id': 'M1', 'source_mechanism_id': m['id'],
            'source_behavior': declaration, 'in': {'local_stop': signal['ide_channel']},
            'source_signals': {'in': {'local_stop': signal['id']}}}]}
    plcspec.require_source_ownership(tmp_path, a, spec)
    with pytest.raises(plcspec.SpecError, match='не квалифицировано'):
        plcspec.require_source_behavior(tmp_path, a, spec)
    spec['mechanisms'][0]['source_behavior'] = {**declaration, 'dependencies': []}
    with pytest.raises(plcspec.SpecError, match='source_behavior'):
        plcspec.require_source_ownership(tmp_path, a, spec)
    spec['mechanisms'][0]['source_behavior'] = declaration
    original_catalog = plcbehavior._catalog()

    class ChangedCatalog:
        def call(self, op, args):
            result = original_catalog.call(op, args)
            if op == 'detail':
                result['contract']['title'] += ' changed at same revision'
            return result

    with monkeypatch.context() as patch:
        patch.setattr(plcbehavior, '_catalog', ChangedCatalog)
        with pytest.raises(plcspec.SpecError, match='контракта изменилась'):
            plcspec.require_source_ownership(tmp_path, a, spec)
        with pytest.raises(plcintake.IntakeError, match='контракт изменился'):
            answer(ac2, q, 'noria:z:1')
    ac3 = answer(ac2, q, None)
    assert ac3['mechanism_ownership']['behaviors']['rows'][0]['selection'] is None
    ac4 = answer(ac3, q, 'noria:ordinary:1')
    with pytest.raises(plcspec.SpecError, match='ревизии'):
        plcspec.require_source_ownership(tmp_path, a, spec)
    src.write_bytes(src.read_bytes() + b'\n% changed\n')
    assert plcintake.read(tmp_path)['status'] == 'stale'
    with pytest.raises(plcintake.IntakeError, match='снимок устарел'):
        answer(ac4, q, None)


def test_declared_dependency_is_local_and_required_cannot_be_waved_away(monkeypatch):
    real = plcbehavior._catalog()

    class Catalog:
        def call(self, op, args):
            result = real.call(op, args)
            if op == 'detail':
                result['contract']['dependencies'] = [{'id': 'permit', 'relationship': 'downstream_permit'}]
            return result

    monkeypatch.setattr(plcbehavior, '_catalog', Catalog)
    f, units = _fixture(_row(), _row(pin='I1'), _row('A2'))
    for i, obs in enumerate(f['mechanism_observations']):
        obs.update(position=str(i + 1), family='elevator', variant='ordinary')
    ownership = plcownership.project([f], units, {})
    projection = plcbehavior.project(ownership, units, {})
    contract_answers = {q['key']: q['choices'][0]['id'] for q in projection['questions']}
    projection = plcbehavior.project(ownership, units, contract_answers)
    prior = {r['source_mechanism_id']: r for r in projection['rows']}
    questions = [q for q in projection['questions'] if q['key'].startswith('behavior-dependency:')]
    local = {m['id'] for m in ownership['mechanisms'] if m['unit'] == 'PLC1'}
    for q in questions:
        assert {c['id'] for c in q['choices']} == (local - {q['subject']} if q['unit'] == 'PLC1' else set())
    first, second = [q for q in questions if q['unit'] == 'PLC1']
    wrong = plcbehavior.project(ownership, units, {**contract_answers, first['key']: 'none'}, prior)
    assert all(not r['dependencies']['edges'] for r in wrong['rows'])
    valid = plcbehavior.project(ownership, units, {**contract_answers, first['key']: second['subject']}, prior)
    selected = next(r for r in valid['rows'] if r['source_mechanism_id'] == first['subject'])
    assert selected['dependencies']['status'] == 'declared_unverified'
    assert not selected['generation_allowed']
    cycle = plcbehavior.project(ownership, units, {**contract_answers, first['key']: second['subject'],
                                                 second['key']: first['subject']}, prior)
    assert sum(q['key'].startswith('behavior-dependency-conflict:') for q in cycle['questions']) == 2


def test_role_review_is_source_bound_and_does_not_infer_polarity(monkeypatch):
    real = plcbehavior._catalog()

    class Catalog:
        def call(self, op, args):
            result = real.call(op, args)
            if op == 'detail':
                result['contract']['roles'] = [
                    {'id': 'local_stop', 'direction': 'input', 'plc_type': 'BOOL', 'required': True},
                    {'id': 'run', 'direction': 'output', 'plc_type': 'BOOL', 'required': True},
                ]
            return result

    monkeypatch.setattr(plcbehavior, '_catalog', Catalog)
    f, units = _observed(variant='ordinary')
    owned = plcownership.project([f], units, {})
    prior = plcbehavior.project(owned, units, {})
    q, = prior['questions']
    answers = {q['key']: 'noria:ordinary:1'}
    prior = plcbehavior.project(owned, units, answers)
    mid = q['subject']
    qs = {q['key']: q['choices'] for q in prior['questions']}
    signal, = owned['signals']
    stop_key = 'behavior-role:local_stop:' + mid
    none_key = 'behavior-dependencies:' + mid
    assert [c['id'] for c in qs[stop_key]] == [signal['id']]
    assert qs['behavior-role:run:' + mid] == []
    assert [c['id'] for c in qs[none_key]] == ['none']
    stored = plcbehavior.project(owned, units, {**answers, stop_key: signal['id'], none_key: 'none'},
                                {mid: prior['rows'][0]})
    row, = stored['rows']
    assert row['bindings'] == [{'role': 'local_stop', 'signal': signal['id'], 'channel': 'DI.I0',
                                'direction': 'input', 'provenance': 'engineer_confirmation'}]
    assert row['dependencies']['status'] == 'none_declared'
    assert any('полярность' in issue for issue in row['issues']) and not row['generation_allowed']


def test_canonical_graph_requires_exact_verified_ports_and_local_endpoints():
    import plcbehavior_evidence as evidence
    card = {'id': 'PLC1', 'line_id': 'L1', 'cabinet_id': 'C1'}
    picks = {'ide': 'machine_expert', 'language': 'st'}
    pin = {'family': 'noria', 'variant': 'ordinary', 'revision': 1}
    role = {'id': 'stop', 'direction': 'input', 'plc_type': 'BOOL', 'polarity': 'low'}
    approved = {'id': 'peer', 'kind': 'interlock', 'relationship': 'ready',
                'target_contract': pin, 'target_instance': 'M2'}
    def row(mid, pid, channel, dependencies, edges=()):
        return {'unit': 'PLC1', 'source_mechanism_id': mid, 'selection': {'contract': pin},
                'style': {'record': {'signals': [role]}, 'dependencies': dependencies},
                'bindings': [{'role': 'stop', 'signal': pid, 'channel': channel}],
                'dependencies': {'status': 'declared_unverified' if edges else 'none_declared',
                                 'edges': list(edges)}}
    edge = {'requirement': 'peer', 'target': 'M2', 'relationship': 'ready'}
    projection = {'rows': [row('M1', 'S1', 'I0', [approved], [edge]), row('M2', 'S2', 'I1', [])]}
    points = {key: {'unit': 'PLC1', 'ide_channel': ch, 'address': address, 'plc_type': 'BOOL', 'polarity': 'low'}
              for key, ch, address in [('S1', 'I0', '%IX4.1'), ('S2', 'I1', '%IX4.2')]}
    operator = {'project_id': 'fixture', 'points': points}
    req = evidence.request(operator, card, picks, projection)
    assert req['targets'] == [{'controller': 'PLC1', 'environment': 'Machine Expert', 'language': 'ST'}]
    assert req['plan']['points'][0]['address'] == '%IX4.1'  # not derived from I0
    assert req['plan']['dependencies'] == [dict(source='M1', requirement='peer', target='M2',
                                                kind='interlock', relationship='ready')]
    edge['target'] = 'M3'
    with pytest.raises(evidence.EvidenceError, match='approved local endpoint'):
        evidence.request(operator, card, picks, projection)
    edge['target'] = 'M2'
    points['S1']['polarity'] = 'high'
    with pytest.raises(evidence.EvidenceError, match='polarity'):
        evidence.request(operator, card, picks, projection)
    points['S1']['polarity'] = 'low'
    points['S1']['ide_channel'] = 'I1'
    with pytest.raises(evidence.EvidenceError, match='terminal'):
        evidence.request(operator, card, picks, projection)
    points['S1']['ide_channel'] = 'I0'
    points['S1']['address'] = '%IX4.2'
    with pytest.raises(evidence.EvidenceError, match='Overlapping'):
        evidence.request(operator, card, picks, projection)


def test_operator_catalog_style_to_reviewed_draft(tmp_path, monkeypatch):
    import hashlib
    import plcbehavior_evidence as evidence
    if not hasattr(evidence.plcmechanisms, 'project_implementation_catalog'):
        pytest.skip('requires joined managed catalog loader')
    from test_plc_implementation_plan import instance, map_project, digest

    def pinned(name, value):
        blob = json.dumps(value).encode()
        file = tmp_path / (name + '.json')
        file.write_bytes(blob)
        monkeypatch.setenv(name, str(file))
        monkeypatch.setenv(name + '_SHA256', hashlib.sha256(blob).hexdigest())

    cid, mid = 'PLC1', 'M1'
    scope, _, points, inst, record = instance(mid, cid, 'noria', 'ordinary')
    manifest = {'drawing.pdf': 'a' * 64}
    pins = {point['id']: {'unit': cid, 'ide_channel': f'P{i}', 'address': point['address'],
                         'plc_type': point['plc_type'], 'polarity': point['polarity']}
            for i, point in enumerate(points)}
    monkeypatch.setenv('SYSAI_PLC_MECHANISM_PROJECT_ID', record['project_id'])
    pinned('SYSAI_PLC_PROJECT_EVIDENCE', {'project_id': record['project_id'], 'sources': manifest, 'points': pins})
    pinned('SYSAI_PLC_MECHANISM_IMPLEMENTATION_MAP', {'schema_version': 1, 'projects': [map_project(tmp_path, [record])]})
    context = evidence.context(manifest)
    card = {'id': cid, 'cabinet_id': scope['cabinet'], 'line_id': scope['line']}
    picks = {'ide': 'machine_expert', 'language': 'st'}
    choice, = evidence.styles(context, card, picks, mid, inst['contract'])
    assert choice['style'] == inst['style']
    assert not evidence.styles(context, card, {**picks, 'language': 'ld'}, mid, inst['contract'])
    review = {'rows': [{'unit': cid, 'source_mechanism_id': mid, 'selection': {'contract': inst['contract']},
                        'style': {'record': choice['style'], 'dependencies': choice['dependencies']},
                        'dependencies': {'status': 'none_declared'},
                        'bindings': [{**binding, 'signal': binding['point'],
                                      'channel': pins[binding['point']]['ide_channel']}
                                     for binding in inst['bindings']]}]}
    request = evidence.request(context, card, picks, review)
    resolver = context['catalog']
    result = resolver.call('implementation_plan', request)
    assert result['status'] == 'draft_candidate', result
    assert result['plan_sha256'] == digest(request['plan'])
    assert result['instances'][0]['implementation_sha256'] == choice['implementation_sha256']
    context['points'][points[0]['id']]['address'] = '%IX500.0'
    mutated = evidence.request(context, card, picks, review)
    assert resolver.call('implementation_plan', mutated)['status'] == 'blocked'
    with pytest.raises(evidence.EvidenceError, match='current uploaded sources'):
        evidence.context({'drawing.pdf': 'b' * 64})


def prepare_reviewed_drive_fixture(tmp_path, monkeypatch, *, bad_terminal=False, dependency=None):
    import hashlib
    import plcbehavior_evidence as evidence
    if not hasattr(evidence.plcmechanisms, 'project_implementation_catalog'):
        pytest.skip('requires joined managed catalog loader')
    from test_plc_implementation_plan import instance, map_project, digest, running_permit

    def pinned(name, value):
        blob = json.dumps(value).encode()
        path = tmp_path / (name + '.json')
        path.write_bytes(blob)
        monkeypatch.setenv(name, str(path))
        monkeypatch.setenv(name + '_SHA256', hashlib.sha256(blob).hexdigest())

    _source(tmp_path, _mixed())
    source_manifest = plcintake._manifest(tmp_path)
    prepared = plcintake._digest(tmp_path, source_manifest)
    file = prepared['files'][0]
    drives = [instance('placeholder1', 'PLC1', 'noria', 'ordinary')]
    if dependency:
        drives.append(instance('placeholder2', 'PLC1', 'noria', 'ordinary', offset=16, feedback=True))
    counts = {'I': 0, 'Q': 0}
    rows = []
    for drive_index, (_, _, points, _, _) in enumerate(drives):
        for point in points:
            prefix = 'Q' if point['direction'] == 'output' else 'I'
            channel = prefix + str(counts[prefix])
            counts[prefix] += 1
            j = len(rows)
            rows.append({**_row(pin=channel, caption=f'Documented terminal {j}'),
                         'group': 'do' if prefix == 'Q' else 'di', 'wire': f'W{j}', 'x': 12 + j,
                         'position': str(101 + drive_index)})
    file['wiring_rows'] = rows
    file['mechanism_observations'] = [{**row, 'sha256': file['sha256'], 'status': 'explicit_position',
                                      'family': 'elevator', 'variant': 'ordinary'} for row in rows]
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
    binding, mechanisms, signals = plcintake.ownership_context(tmp_path, unit)
    by_channel = {signal['pin']: signal for signal in signals}
    card = view['units'][0]
    pins, hashed_bindings, records = {}, {}, []
    mids = {m['position']: m['id'] for m in mechanisms}
    for pos, (_, _, points, inst, record) in enumerate(drives, 101):
        mid = mids[str(pos)]
        record.update(instance=mid, controller=unit, line=card['line_id'], cabinet=card['cabinet_id'],
                      contract_pin={'family': 'noria', 'variant': 'ordinary', 'revision': 1})
        drive_bindings = {}
        for row, point, b in zip((r for r in rows if r['position'] == str(pos)), points, inst['bindings']):
            signal = by_channel[row['channel']]
            sid = signal['id']
            pins[sid] = {k: point[k] for k in ('address', 'plc_type', 'polarity')} | {'unit': unit, 'ide_channel': signal['ide_channel']}
            drive_bindings[b['role']] = {'binding': {**b, 'point': sid}, 'point': {**point, 'id': sid, 'controller': unit}}
        record['bindings_sha256'] = digest(drive_bindings)
        hashed_bindings[mid] = drive_bindings
        records.append(record)
    if dependency:
        required = running_permit(records[1])
        if dependency == 'unverified':
            required.pop('execution')
        records[0]['dependencies'] = [required]
    first_signal = hashed_bindings[mids['101']]['role-ManualStart']['point']['id']
    if bad_terminal:
        pins[first_signal]['ide_channel'] = 'DI.I99'  # same polarity, wrong exact terminal

    monkeypatch.setenv('SYSAI_PLC_MECHANISM_PROJECT_ID', record['project_id'])
    pinned('SYSAI_PLC_PROJECT_EVIDENCE', {'project_id': record['project_id'], 'sources': source_manifest, 'points': pins})
    pinned('SYSAI_PLC_MECHANISM_IMPLEMENTATION_MAP', {'schema_version': 1, 'projects': [map_project(tmp_path, records)]})
    view = plcintake.start(tmp_path, prepared=True)
    for _ in range(50):
        questions = view['mechanism_ownership']['behaviors']['questions']
        if not questions:
            break
        q = questions[0]
        key = q['key'].split(':')
        if key[0] == 'behavior-role':
            choice = hashed_bindings[q['subject']][key[1]]['point']['id']
        else:
            assert len(q['choices']) == 1, q
            choice = q['choices'][0]['id']
        view = answer(view, q, choice)
    assert view == plcintake.read(tmp_path)
    binding, mechanisms, _ = plcintake.ownership_context(tmp_path, unit)
    spec = {'source_ownership': binding, 'mechanisms': []}
    for mechanism in mechanisms:
        declaration = {k: mechanism['behavior'][k] for k in ('selection', 'bindings', 'dependencies', 'style')}
        mid = mechanism['id']
        authored = {'id': 'M' + mechanism['position'], 'source_mechanism_id': mid, 'source_behavior': declaration,
                    'source_signals': {}}
        for direction in ('in', 'out'):
            roles = [r for r in declaration['bindings'] if r['direction'] == {'in': 'input', 'out': 'output'}[direction]]
            authored[direction] = {r['role']: r['channel'] for r in roles}
            authored['source_signals'][direction] = {r['role']: r['signal'] for r in roles}
        spec['mechanisms'].append(authored)
    return unit, mids, view, spec, card, evidence.context(source_manifest), pins, first_signal


@pytest.mark.parametrize('bad_terminal', [False, True])
def test_prepared_intake_review_to_managed_spec_candidate(tmp_path, monkeypatch, bad_terminal):
    import plcbehavior_evidence as evidence
    unit, _, view, spec, card, context, pins, first_signal = prepare_reviewed_drive_fixture(
        tmp_path, monkeypatch, bad_terminal=bad_terminal)
    for claim in spec['mechanisms'][0]['source_behavior']['bindings']:
        if bad_terminal and claim['signal'] == first_signal:
            assert 'polarity' not in claim and 'polarity_provenance' not in claim
        else:
            assert claim['polarity'] == pins[claim['signal']]['polarity']
            assert claim['polarity_provenance'] == {
                'kind': 'pinned_operator_evidence', 'project_evidence_sha256': context['sha256']}
    if bad_terminal:
        with pytest.raises(evidence.EvidenceError, match='terminal'):
            evidence.request(context, card, {'ide': 'machine_expert', 'language': 'st'},
                             view['mechanism_ownership']['behaviors'])
        return
    req = plcspec.source_behavior_request(tmp_path, unit, spec)
    result = context["catalog"].call("implementation_plan", req)
    assert result["status"] == "draft_candidate", result
    assert result["plan_sha256"] == evidence.plcmechanisms._hash(req["plan"])
    assert result["targets_sha256"] == evidence.plcmechanisms._hash({row["controller"]: row for row in req["targets"]})
    assert plcspec.require_source_behavior(tmp_path, unit, spec)['status'] == 'draft_candidate'
    q = next(r for r in view['mechanism_ownership']['behaviors']['reviews'] if r['key'].startswith('behavior-style:'))
    plcintake.clarify(tmp_path, unit, view['snapshot'], {'question': q['key'], 'answer': None})
    with pytest.raises(plcspec.SpecError, match='ревизии'):
        plcspec.require_source_behavior(tmp_path, unit, spec)


@pytest.mark.parametrize('dependency', ['trusted', 'unverified'])
def test_persisted_two_drive_running_permit_requires_explicit_adapter(tmp_path, monkeypatch, dependency):
    unit, mids, view, spec, *_ = prepare_reviewed_drive_fixture(tmp_path, monkeypatch, dependency=dependency)
    base = plcspec.source_behavior_request(tmp_path, unit, spec)
    adapter = 'running_permit_v1'
    opted = plcspec.source_behavior_request(tmp_path, unit, spec, dependency_adapter=adapter)
    assert opted == {**base, 'dependency_adapter': adapter}
    assert base['plan']['dependencies'] == [dict(source=mids['101'], target=mids['102'], requirement='downstream',
                                                 kind='route', relationship='confirmed-running')]
    with pytest.raises(plcspec.SpecError, match='не квалифицировано'):
        plcspec.require_source_behavior(tmp_path, unit, spec)
    if dependency == 'unverified':
        with pytest.raises(plcspec.SpecError, match='не квалифицировано'):
            plcspec.require_source_behavior(tmp_path, unit, spec, dependency_adapter=adapter)
        return
    result = plcspec.require_source_behavior(tmp_path, unit, spec, dependency_adapter=adapter)
    assert result['status'] == 'draft_candidate' and result['generation_allowed'] is False
    assert result['dependency_graph']['schedules'] == {unit: [mids['102'], mids['101']]}
    edge, = result['dependency_graph']['edges']
    assert edge['producer'] == mids['102'] and edge['consumer'] == mids['101']
    q = next(row for row in view['mechanism_ownership']['behaviors']['reviews']
             if row['key'].startswith('behavior-dependency:'))
    plcintake.clarify(tmp_path, unit, view['snapshot'], {'question': q['key'], 'answer': None})
    with pytest.raises(plcspec.SpecError, match='ревизии'):
        plcspec.require_source_behavior(tmp_path, unit, spec, dependency_adapter=adapter)
