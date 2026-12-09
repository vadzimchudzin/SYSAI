from copy import deepcopy
import json
from pathlib import Path
import sys

import pytest

sys.path.append(str(Path(__file__).resolve().parents[1] / 'hub/seed/plc-kit'))
import plcmechanisms as binding


def plan():
    return dict(schema_version=1, project_id='mill', controllers=[
        dict(line='L1', cabinet='C1', controller='PLC1'),
        dict(line='L2', cabinet='C2', controller='PLC2')], points=[],
        instances=[], links=[], dependencies=[], resources=[])


def instance(name, variant='ordinary', controller='PLC1'):
    return dict(id=name, controller=controller, contract=dict(family='noria', variant=variant, revision=1),
                bindings=[], naming_profile='SameNamingProfile')


def test_seven_ordinary_three_z_and_unknown_are_not_collapsed():
    p = plan()
    p['instances'] = [instance(f'N{i}', 'ordinary' if i < 7 else 'z') for i in range(10)]
    p['instances'].append(instance('custom', 'unknown'))
    report = binding.review(p)
    rows = report['instances']
    assert len(rows) == 11
    assert [row['pin']['variant'] for row in rows] == ['ordinary'] * 7 + ['z'] * 3 + ['unknown']
    assert rows[0]['contract_sha256'] != rows[7]['contract_sha256']
    assert {(r['variant'], r['instances']) for r in report['pin_summary']} == {('ordinary', 7), ('z', 3), ('unknown', 1)}
    assert rows[-1]['contract_sha256'] is None
    assert any(i['code'] == 'instance_evidence' and i['subject'] == 'custom' for i in report['issues'])
    assert report['generation_allowed'] is False


def typed_fixture():
    module, base = binding._api()
    contract = base.call('detail', instance('A')['contract'])['contract']
    contract.update(unique=True, roles=[dict(id='sensor', direction='input', plc_type='BOOL', polarity='high',
                                              meaning='Sensor', fail_state='off', required=True)],
                    dependencies=[dict(id='next', relationship='feeds')])
    return module, module.Catalog([contract])


def test_typed_graph_duplicate_address_binding_constraints_and_cross_controller():
    p = plan()
    p['instances'] = [instance('A'), instance('B', controller='PLC2')]
    point = dict(id='sensor_a', controller='PLC1', address='%IX01.0', direction='input', plc_type='BOOL', polarity='high')
    p['points'] = [point, {**point, 'id': 'sensor_b', 'controller': 'PLC2', 'address': '%ix1.0'}]
    for row, suffix in zip(p['instances'], 'ab'):
        row['bindings'] = [dict(role='sensor', point=f'sensor_{suffix}', access='read')]
    edge = dict(source='A', target='B', requirement='next', kind='route', relationship='feeds', link='channel')
    p['links'] = [dict(id='channel', source='PLC1', target='PLC2', reference='drawing-1')]
    p['dependencies'] = [edge, {**edge, 'source': 'B', 'target': 'A'}]
    api = typed_fixture()
    report = binding.review(p, api=api)
    assert {i['code'] for i in report['issues'] if i['level'] == 'error'} == {'route_cycle', 'missing_cross_controller_link', 'unexpected_link'}
    assert {i['cabinet'] for i in report['io_identities']} == {'c1', 'c2'}
    p['dependencies'].append({**edge, 'target': 'gone'})
    p['points'].append({**point, 'id': 'alias', 'address': '%IW0', 'plc_type': 'INT'})
    p['instances'][0]['bindings'] += [dict(role='sensor', point='alias', access='write')]
    codes = {i['code'] for i in binding.review(p, api=api)['issues']}
    assert {'duplicate_address', 'duplicate_dependency', 'dangling_target', 'duplicate_binding',
            'invalid_access', 'role_type_direction'} <= codes


def test_shared_resource_and_missing_dependency():
    p = plan()
    p['instances'] = [instance('A'), instance('B')]
    p['resources'] = [dict(id='chute', members=['A', 'B', 'missing'], reference='drawing-2')]
    p['dependencies'] = [dict(source='A', target='chute', requirement='next', kind='shared_resource', relationship='wrong')]
    codes = {i['code'] for i in binding.review(p, api=typed_fixture())['issues']}
    assert {'dependency_relationship', 'missing_dependency', 'missing_resource_dependency', 'dangling_member'} <= codes


def test_atomic_snapshot_no_clobber_and_no_partial_file(tmp_path, monkeypatch):
    p = plan()
    p['instances'] = [instance('A')]
    dest = tmp_path / 'draft.json'
    result = binding.save_draft(p, str(dest))
    original = dest.read_bytes()
    content = json.loads(original)
    assert content.pop('snapshot_sha256') == result['snapshot_sha256'] == binding._hash(content)
    assert content['review']['plan_sha256'] == binding._hash(p)
    assert content['review']['generation_allowed'] is False
    with pytest.raises(binding.BindingError):
        binding.save_draft(p, str(dest))
    assert dest.read_bytes() == original
    invalid = deepcopy(p)
    invalid['instances'].append(instance('a'))
    assert binding.save_draft(invalid, str(dest))['status'] == 'blocked'
    assert dest.read_bytes() == original

    def fail(*args):
        raise OSError('simulated publish failure')

    monkeypatch.setattr(binding.os, 'link', fail)
    with pytest.raises(binding.BindingError):
        binding.save_draft(p, str(tmp_path / 'new.json'))
    assert list(tmp_path.iterdir()) == [dest]


def test_plc_check_explicit_opt_in_uses_existing_program_validation(tmp_path):
    from test_hub_seed_plc import _server

    (tmp_path / 'IO.st').write_text('VAR_GLOBAL\n Sensor AT %IX1.0 : BOOL;\nEND_VAR\n')
    p = plan()
    p['instances'] = [instance('A')]
    p['points'] = [dict(id='present', controller='PLC1', address='%IX1.0', direction='input', plc_type='BOOL'),
                   dict(id='absent', controller='PLC1', address='%IX1.1', direction='input', plc_type='BOOL')]
    args = dict(path=str(tmp_path))
    replies = _server([('plc_check', args), ('plc_check', {**args, 'mechanism_plan': p, 'mechanism_controller': 'PLC1'})])
    legacy, opted = (json.loads(r['result']['content'][0]['text']) for r in replies[2:])
    assert 'mechanism_review' not in legacy
    assert opted['mechanism_review']['generation_allowed'] is False
    declaration = [i['text'] for i in opted['issues'] if 'no declaration at' in i['text']]
    assert declaration == ['absent: no declaration at the planned physical address with type BOOL.']


def test_mcp_tool_lists_are_disjoint_and_new_plan_name_dispatches():
    import subprocess

    seed = Path(__file__).resolve().parents[1] / 'hub' / 'seed'
    listing = dict(jsonrpc='2.0', id=1, method='tools/list')
    invoke = dict(jsonrpc='2.0', id=2, method='tools/call', params={
        'name': 'plc_mechanism_plan_review', 'arguments': {'plan': plan()}})

    def call(bundle, *messages):
        output = subprocess.run([sys.executable, str(seed / bundle / 'server.py')],
                                input=''.join(json.dumps(m) + '\n' for m in messages),
                                capture_output=True, check=True, encoding='utf-8', timeout=20)
        return [json.loads(line)['result'] for line in output.stdout.splitlines()]

    kit_list, review = call('plc-kit', listing, invoke)
    catalog_list, = call('plc-mechanisms', listing)
    kit_names = {row['name'] for row in kit_list['tools']}
    catalog_names = {row['name'] for row in catalog_list['tools']}
    assert kit_names.isdisjoint(catalog_names)
    assert 'plc_mechanism_plan_review' in kit_names
    assert 'plc_mechanism_review' in catalog_names
    assert review['structuredContent']['generation_allowed'] is False
