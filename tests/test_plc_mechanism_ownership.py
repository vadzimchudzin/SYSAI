"""Printed row ownership and source-bound clarification (offline)."""
import json

import pytest

from test_plc_intake_backend import plcintake
import plcownership


def _row(owner='A1', pin='I0', caption='Printed stop', **overrides):
    return dict(owner=owner, device=owner, pin=pin, channel=pin, wire='X0', group='di',
                connected_element='1K1', caption=caption, page=8, x=12, y=40, **overrides)


def _fixture(*rows):
    path = 'materials/source.pdf'
    sha = 'a' * 64
    source = {'file': path, 'sha256': sha}
    f = {**source, 'wiring_rows': list(rows), 'mechanism_observations': [
        {**r, 'sha256': sha, 'status': 'explicit_position', 'position': '1', 'role': 'local_stop', 'family': 'elevator'}
        for r in rows if r['caption'] == 'Printed stop']}
    units = [{'id': uid, 'controller_ref': ref, 'controller': 'TM241CE40T', 'evidence': {'controller': source}} for uid, ref in
             (('PLC1', 'A1'), ('PLC2', 'A2'))]
    return f, units


def test_exact_join_requires_hash_and_coordinates_and_does_not_infer_variant():
    f, units = _fixture(_row())
    expected = plcownership.project([f], units, {})
    s, = expected['signals']
    m, = expected['mechanisms']
    assert (s['unit'], s['mechanism_id'], s['role']) == ('PLC1', m['id'], 'local_stop')
    assert (m['family'], m['variant']) == ('elevator', '')
    assert s['sources'][0]['x'] == 12 and s['sources'][0]['sha256'] == f['sha256']
    assert not expected['questions']
    f['mechanism_observations'][0]['x'] += 1
    got = plcownership.project([f], units, {})
    assert got['signals'][0]['id'] == s['id']
    assert not got['signals'][0]['mechanism_id']
    assert got['questions'][0]['key'].startswith('signal-mechanism:')


def test_two_plcs_same_pin_and_wire_are_isolated_but_same_unit_conflict_blocks():
    f, units = _fixture(_row(), _row('A2', caption='Different stop'))
    got = plcownership.project([f], units, {})
    assert {s['unit'] for s in got['signals']} == {'PLC1', 'PLC2'}
    assert not any(q['key'].startswith('signal-conflict:') for q in got['questions'])
    f['wiring_rows'].append(_row(caption='Different source on same pin'))
    got = plcownership.project([f], units, {})
    assert any(q['key'].startswith('signal-conflict:') and not q['choices'] for q in got['questions'])
    assert not any(s['mechanism_id'] for s in got['signals'])


def test_exact_position_claimed_by_two_units_is_not_made_an_owner():
    f, units = _fixture(_row(), _row('A2'))
    got = plcownership.project([f], units, {})
    assert all(not s['mechanism_id'] for s in got['signals'])
    assert {q['unit'] for q in got['questions']} == {'PLC1', 'PLC2'}
    assert all(not q['choices'] for q in got['questions'])


def test_reviews_snapshot_persistence_and_invalidations(tmp_path):
    from test_plc_intake_backend import _source, _mixed
    _source(tmp_path, _mixed())
    digest = plcintake._digest(tmp_path, plcintake._manifest(tmp_path))
    f = digest['files'][0]
    f['wiring_rows'] = [_row(caption='Printed system power')]
    # Inject prepared drawing evidence without calling drawing runtime in intake.
    folder = tmp_path / '_work/drawing'
    folder.mkdir(parents=True, exist_ok=True)
    (folder / 'scheme.json').write_text(json.dumps(digest))
    initial = plcintake.start(tmp_path, prepared=True)
    assert initial['status'] == 'needs_clarification'
    q, = initial['mechanism_ownership']['questions']
    a, b = initial['units']
    with pytest.raises(plcintake.IntakeError, match='другому'):
        plcintake.clarify(tmp_path, b['id'], initial['snapshot'], {'question': q['key'], 'answer': a['id']})
    with pytest.raises(plcintake.IntakeError, match='допустимый'):
        plcintake.clarify(tmp_path, q['unit'], initial['snapshot'], {'question': q['key'], 'answer': 'not a candidate'})
    assigned = plcintake.clarify(tmp_path, q['unit'], initial['snapshot'], {'question': q['key'], 'answer': a['id']})
    assert assigned == plcintake.read(tmp_path)
    assert assigned == plcintake.clarify(tmp_path, q['unit'], assigned['snapshot'],
                                        {'question': q['key'], 'answer': a['id']})
    with pytest.raises(plcintake.IntakeError, match='неподтверждённые'):
        plcintake.require_ownership_ready(tmp_path, a['id'])
    plcintake.require_ownership_ready(tmp_path, b['id'])
    assert assigned['units'][0]['revision'] != a['revision']
    assert assigned['units'][1]['revision'] == b['revision']
    assert assigned['mechanism_ownership']['signals'][0]['unit_basis'] == 'engineer_confirmation'
    question, = assigned['mechanism_ownership']['questions']
    done = plcintake.clarify(tmp_path, question['unit'], assigned['snapshot'],
                            {'question': question['key'], 'answer': 'not_mechanism'})
    assert not done['mechanism_ownership']['questions']
    plcintake.require_ownership_ready(tmp_path)
    edited = plcintake.clarify(tmp_path, q['unit'], done['snapshot'], {'question': q['key'], 'answer': b['id']})
    assert edited['mechanism_ownership']['signals'][0]['unit'] == b['id']
    assert {review['key'] for review in edited['mechanism_ownership']['reviews']} == {q['key']}
    assert edited['mechanism_ownership']['questions'][0]['unit'] == b['id']
    done = edited
    reopened = plcintake.clarify(tmp_path, q['unit'], done['snapshot'], {'question': q['key'], 'answer': None})
    assert not reopened['mechanism_ownership']['signals'][0]['unit']
    with pytest.raises(plcintake.IntakeError, match='устарел'):
        plcintake.clarify(tmp_path, q['unit'], done['snapshot'], {'question': q['key'], 'answer': b['id']})
    _source(tmp_path, _mixed()[::-1])
    assert plcintake.read(tmp_path)['status'] == 'stale'
    with pytest.raises(plcintake.IntakeError, match='устарели'):
        plcintake.require_ownership_ready(tmp_path, a['id'])



def test_only_exact_element_is_candidate_and_system_caption_offers_no_mechanism():
    f, units = _fixture(_row(caption='Пуск системы'), _row(pin='I1', caption='Unknown caption'))
    f['mechanisms'] = [{'mechanism': '1', 'devices': ['1K1'], 'sheets': [2]},
                       {'mechanism': '2', 'devices': ['2K1'], 'sheets': [8]}]
    result = plcownership.project([f], units, {})
    by_subject = {q['subject']: q for q in result['questions']}
    by_caption = {s['caption']: by_subject[s['id']]['choices'] for s in result['signals']}
    assert [c['id'] for c in by_caption['Пуск системы']] == ['not_mechanism']
    assert [c['label'] for c in by_caption['Unknown caption']] == ['1']


def test_duplicate_locators_do_not_hide_conflicting_roles_or_position():
    first = _row()
    repeated = {**first, 'page': 9}
    f, units = _fixture(first, repeated)
    clean = plcownership.project([f], units, {})
    signal, = clean['signals']
    assert len(signal['sources']) == 2 and signal['mechanism_id']
    f['wiring_rows'].reverse()
    f['mechanism_observations'][1]['position'] = 'other'
    f['mechanism_observations'][1]['role'] = 'run_feedback'
    conflicted = plcownership.project([f], units, {})
    found, = conflicted['signals']
    assert (found['id'], found['mechanism_id']) == (signal['id'], '')
    q, = conflicted['questions']
    assert q['key'].startswith('signal-label-conflict:') and q['choices'] == []


def test_specs_bind_per_unit_and_stay_stale_after_reverting_an_ownership_change(tmp_path):
    import plcspec
    from test_plc_intake_backend import _source, _mixed
    _source(tmp_path, _mixed())
    digest = plcintake._digest(tmp_path, plcintake._manifest(tmp_path))
    digest['files'][0]['wiring_rows'] = [_row(caption='Printed system power')]
    (tmp_path / '_work/drawing/scheme.json').write_text(json.dumps(digest))
    state = plcintake.start(tmp_path, prepared=True)
    a, b = (u['id'] for u in state['units'])
    owner, = state['mechanism_ownership']['questions']
    state = plcintake.clarify(tmp_path, owner['unit'], state['snapshot'], {'question': owner['key'], 'answer': a})
    system, = state['mechanism_ownership']['questions']
    draft = {'mechanisms': [], 'signals': []}
    def confirm(current):
        return plcintake.clarify(tmp_path, system['unit'], current['snapshot'],
                                 {'question': system['key'], 'answer': 'not_mechanism'})
    state = confirm(state)
    spec_a = plcspec.stamp_source_ownership(tmp_path, a, draft)
    spec_b = plcspec.stamp_source_ownership(tmp_path, b, draft)
    assert 'source_ownership' not in draft
    with pytest.raises(plcspec.SpecError, match='не соответствует'):
        plcspec.require_source_ownership(tmp_path, b, spec_a)
    with pytest.raises(plcspec.SpecError, match='не соответствует'):
        plcspec.require_source_ownership(tmp_path, a, draft)
    reopened = plcintake.clarify(tmp_path, a, state['snapshot'], {'question': system['key'], 'answer': None})
    with pytest.raises(plcspec.SpecError, match='неподтверждённые'):
        plcspec.require_source_ownership(tmp_path, a, spec_a)
    new = confirm(reopened)
    assert new == plcintake.read(tmp_path)
    assert state['snapshot'] != new['snapshot']
    with pytest.raises(plcspec.SpecError, match='не соответствует'):
        plcspec.require_source_ownership(tmp_path, a, spec_a)
    with pytest.raises(plcspec.SpecError, match='нельзя обновлять'):
        plcspec.stamp_source_ownership(tmp_path, a, spec_a)
    plcspec.require_source_ownership(tmp_path, b, spec_b)
    with pytest.raises(plcspec.SpecError, match='пропущены'):
        plcspec.require_source_ownership(tmp_path, a, plcspec.stamp_source_ownership(tmp_path, a, draft))


def test_new_spec_roundtrip_checks_ownership_rows_and_recovery(tmp_path):
    import plcspec
    import plcchan
    from test_plc_intake_backend import _source, _mixed

    _source(tmp_path, _mixed())
    manifest = plcintake._manifest(tmp_path)
    digest = plcintake._digest(tmp_path, manifest)
    f = digest['files'][0]
    rows = [_row(), _row(pin='I1', caption='Printed system power')]
    f['wiring_rows'] = rows
    f['mechanism_observations'] = [{**rows[0], 'sha256': f['sha256'], 'status': 'explicit_position',
                                   'position': '101', 'role': 'local_stop'}]
    (tmp_path / '_work/drawing/scheme.json').write_text(json.dumps(digest))
    state = plcintake.start(tmp_path, prepared=True)
    a, b = state['units']
    unit, controller = a['id'], a['controller']
    path = plcspec.path_of(str(tmp_path), unit)
    kwargs = {'project': {'controller': controller}, 'project_dir': tmp_path, 'unit': unit}

    def answer(current, q, value):
        return plcintake.clarify(tmp_path, q['unit'], current['snapshot'], {'question': q['key'], 'answer': value})

    for q in state['mechanism_ownership']['questions']:
        state = answer(state, q, unit)
    system, = state['mechanism_ownership']['questions']
    with pytest.raises(plcspec.SpecError, match='неподтверждённые'):
        plcspec.new(path, 'Example', **kwargs)
    state = answer(state, system, 'not_mechanism')
    made = plcspec.new(path, 'Example', **kwargs)
    assert plcspec.load(path) == made and made['source_ownership']['unit'] == unit
    assert not plcspec.check(made, project_dir=tmp_path, unit=unit)['summary']['complete']
    signals = {s['pin']: s for s in state['mechanism_ownership']['signals']}
    inputs = [r['spec'] for r in plcchan.known(controller)['rows'] if r['direction'] == 'input']

    def author(template):
        spec = json.loads(json.dumps(template))
        spec.update(expected={'mechanisms': 1, 'signals': 2}, types={'custom': {'in': ['local_stop'], 'out': []}},
                    mechanisms=[{'id': 'M1', 'type': 'custom', 'title': 'Drive', 'src': 'Drawing page 8',
                                 'source_mechanism_id': signals['I0']['mechanism_id'],
                                 'in': {'local_stop': inputs[0]},
                                 'source_signals': {'in': {'local_stop': signals['I0']['id']}}}],
                    signals=[{'id': 'Power', 'dir': 'in', 'channel': inputs[1], 'source_signal_id': signals['I1']['id']}])
        return spec

    def check(spec):
        return plcspec.check(spec, project_dir=tmp_path, unit=unit)

    spec = author(made)
    assert check(spec)['summary']['complete'], check(spec)
    broken = author(made)
    broken['mechanisms'][0]['source_signals']['in']['local_stop'] = signals['I1']['id']
    assert any(i['where'] == 'source_ownership' for i in check(broken)['issues'])
    broken = author(made)
    broken['signals'][0]['channel'] = inputs[2]
    assert any(i['where'] == 'source_ownership' and 'канал IDE' in i['text'] for i in check(broken)['issues'])
    assert check(spec)['summary']['complete']
    broken['signals'].clear()
    assert any('пропущены' in i['text'] for i in check(broken)['issues'])
    from pathlib import Path
    Path(path).write_text(json.dumps(spec))
    state = answer(state, system, None)
    assert not check(plcspec.load(path))['summary']['complete']
    with pytest.raises(plcspec.SpecError, match='неподтверждённые'):
        plcspec.new(path, 'Example', overwrite=True, **kwargs)
    assert plcspec.load(path) == spec
    state = answer(state, system, 'not_mechanism')
    assert not check(plcspec.load(path))['summary']['complete']
    recreated = plcspec.new(path, 'Example', overwrite=True, **kwargs)
    assert recreated['source_ownership'] != spec['source_ownership']
    assert plcspec.load(recreated['kept']) == spec
    assert check(author(plcspec.load(path)))['summary']['complete']
    with pytest.raises(plcspec.SpecError, match='не соответствует'):
        plcspec.require_source_ownership(tmp_path, b['id'], spec)


def test_haiwell_native_address_or_explicit_review_never_wire_guess(tmp_path):
    import plcspec
    from test_plc_intake_backend import _source, _mixed

    _source(tmp_path, _mixed())
    digest = plcintake._digest(tmp_path, plcintake._manifest(tmp_path))
    f = digest['files'][0]
    row = _row('A2')  # Printed I0 with wire X0 is not a native Haiwell address.
    f['wiring_rows'] = [row]
    f['mechanism_observations'] = [{**row, 'sha256': f['sha256'], 'status': 'explicit_position',
                                   'position': '101', 'role': 'local_stop'}]
    (tmp_path / '_work/drawing/scheme.json').write_text(json.dumps(digest))
    state = plcintake.start(tmp_path, prepared=True)
    a, b = state['units']
    uid = b['id']

    def answer(state, q, value):
        return plcintake.clarify(tmp_path, q['unit'], state['snapshot'], {'question': q['key'], 'answer': value})

    q, = state['mechanism_ownership']['questions']
    state = answer(state, q, uid)
    q, = state['mechanism_ownership']['questions']
    signal, = state['mechanism_ownership']['signals']
    assert q['key'] == 'signal-channel:' + signal['id'] and not signal['ide_channel']
    with pytest.raises(plcintake.IntakeError):
        answer(state, q, 'Y0')
    old = state
    state = answer(state, q, 'X0')
    assert plcintake.read(tmp_path) == state
    assert state['units'][0]['evidence']['mechanism_ownership'] == old['units'][0]['evidence']['mechanism_ownership']
    with pytest.raises(plcintake.IntakeError):
        answer(old, q, 'X1')
    signal, = state['mechanism_ownership']['signals']
    assert (signal['ide_channel'], signal['channel_basis']) == ('X0', 'engineer_confirmation')
    path = plcspec.path_of(str(tmp_path), uid)
    spec = plcspec.new(path, 'Haiwell', project={'controller': b['controller']}, project_dir=tmp_path, unit=uid)
    spec.update(expected={'mechanisms': 1, 'signals': 1}, types={'custom': {'in': ['local_stop'], 'out': []}},
                mechanisms=[{'id': 'M1', 'type': 'custom', 'title': 'Drive', 'src': 'Page 8',
                             'source_mechanism_id': signal['mechanism_id'], 'in': {'local_stop': 'X0'},
                             'source_signals': {'in': {'local_stop': signal['id']}}}])
    plcspec.require_source_ownership(tmp_path, uid, spec)
    spec['mechanisms'][0]['in']['local_stop'] = 'X1'
    with pytest.raises(plcspec.SpecError, match='канал IDE'):
        plcspec.require_source_ownership(tmp_path, uid, spec)
    spec['mechanisms'][0]['in']['local_stop'] = '!PLC.X0'
    plcspec.require_source_ownership(tmp_path, uid, spec)
    state = answer(state, q, 'X1')
    with pytest.raises(plcspec.SpecError):
        plcspec.require_source_ownership(tmp_path, uid, spec)
    updated = plcspec.new(path, 'Haiwell', overwrite=True, project={'controller': b['controller']}, project_dir=tmp_path, unit=uid)
    spec['source_ownership'] = updated['source_ownership']
    spec['mechanisms'][0]['in']['local_stop'] = 'X1'
    plcspec.require_source_ownership(tmp_path, uid, spec)

    f, units = _fixture(_row(pin='X0'))
    units[0]['controller'] = 'T60S0T'
    native = plcownership.project([f], units, {})
    assert native['signals'][0]['channel_basis'] == 'printed_channel'
    f, units = _fixture({**_row(pin='I0(+)'), 'group': 'ai'})
    analog = plcownership.project([f], units, {})
    assert analog['questions'][0]['key'].startswith('signal-channel:')
    assert not analog['questions'][0]['choices']
