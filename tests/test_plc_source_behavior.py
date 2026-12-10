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


def test_intake_behavior_snapshot_reopen_revision_and_source_drift(tmp_path):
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
