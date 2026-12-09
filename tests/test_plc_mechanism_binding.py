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
    assert report['status'] == 'blocked'
    assert all(row['project_evidence'] == 'unverified' for row in rows)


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
    assert {i['code'] for i in report['issues'] if i['level'] == 'error'} == {'route_cycle', 'missing_cross_controller_link', 'unexpected_link', 'project_evidence_unverified'}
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
    assert binding.save_draft(p, str(dest))['status'] == 'blocked'
    assert not dest.exists()
    module, base = binding._api()

    class TraceCatalog:
        def call(self, operation, pin):
            result = base.call(operation, pin)
            if operation == 'detail':
                result['behavior_evidence'] = dict(behavior_evidence_sha256='c' * 64, status='observed_unqualified')
            if operation == 'review':
                result['scheme_trace'] = dict(scheme_trace_sha256='a' * 64, inventory_sha256='b' * 64)
            return result

    api = module, TraceCatalog()
    result = binding.save_draft(p, str(dest), api=api)
    original = dest.read_bytes()
    content = json.loads(original)
    assert content.pop('snapshot_sha256') == result['snapshot_sha256'] == binding._hash(content)
    assert content['review']['plan_sha256'] == binding._hash(p)
    assert content['review']['generation_allowed'] is False
    assert content['review']['instances'][0]['behavior_evidence_sha256'] == 'c' * 64
    assert content['review']['instances'][0]['behavior_evidence_status'] == 'observed_unqualified'
    with pytest.raises(binding.BindingError):
        binding.save_draft(p, str(dest), api=api)
    assert dest.read_bytes() == original
    invalid = deepcopy(p)
    invalid['instances'].append(instance('a'))
    assert binding.save_draft(invalid, str(dest))['status'] == 'blocked'
    assert dest.read_bytes() == original

    def fail(*args):
        raise OSError('simulated publish failure')

    monkeypatch.setattr(binding.os, 'link', fail)
    with pytest.raises(binding.BindingError):
        binding.save_draft(p, str(tmp_path / 'new.json'), api=api)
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


def test_provisioned_visual_conflict_blocks_review_save_and_check(tmp_path, monkeypatch):
    import os
    from hashlib import sha256
    from test_hub_seed_plc import _server

    inventory = os.environ.get('SYSAI_MECHANISM_INVENTORY_TEST')
    trace = os.environ.get('SYSAI_MECHANISM_SCHEME_TEST')
    if not inventory or not trace:
        pytest.skip('Provision local operator inventory and visual trace fixtures')
    prefix = 'SYSAI_PLC_MECHANISM_'
    for name in ('PROJECT_ID', 'INVENTORY', 'SCHEME_TRACE', 'SOURCE_MAP'):
        monkeypatch.delenv(prefix + name, raising=False)
    p = plan()
    output = tmp_path / 'draft.json'
    (tmp_path / 'IO.st').write_text('VAR_GLOBAL\n Sensor AT %IX1.0 : BOOL;\nEND_VAR\n')
    source_map = tmp_path / 'source-map.json'
    source_map.write_text('{}')
    behavior = os.environ.get('SYSAI_MECHANISM_BEHAVIOR_TEST')
    if behavior:
        monkeypatch.setenv(prefix + 'BEHAVIOR_EVIDENCE', behavior)
    monkeypatch.setenv(prefix + 'PROJECT_ID', p['project_id'])
    monkeypatch.setenv(prefix + 'INVENTORY', inventory)
    monkeypatch.setenv(prefix + 'SCHEME_TRACE', trace)
    monkeypatch.setenv(prefix + 'SOURCE_MAP', str(source_map))
    _, catalog = binding._api(project_id=p['project_id'])
    found = next(c for c in catalog.call('search', dict(family='noria', features=[]))['candidates']
                 if c['title'].startswith('Noria_class '))
    p['instances'] = [instance('A')]
    p['instances'][0]['contract'] = {k: found[k] for k in ('family', 'variant', 'revision')}
    calls = [('plc_mechanism_plan_review', dict(plan=p)),
             ('plc_mechanism_save_draft', dict(plan=p, out_file=str(output))),
             ('plc_check', dict(path=str(tmp_path), mechanism_plan=p, mechanism_controller='PLC1')),
             ('plc_mechanism_plan_review', dict(plan=p, inventory=inventory))]
    review, save, check, injection = [r['result'] for r in _server(calls)[2:]]
    review = review['structuredContent']
    assert review['status'] == 'blocked' and review['generation_allowed'] is False
    row, = review['instances']
    assert row['inventory_sha256'] == sha256(Path(inventory).read_bytes()).hexdigest()
    assert row['scheme_trace_sha256'] == sha256(Path(trace).read_bytes()).hexdigest()
    if behavior:
        assert row['behavior_evidence_sha256'] == sha256(Path(behavior).read_bytes()).hexdigest()
        assert row['behavior_evidence_status'] == 'observed_unqualified'
    assert row['contract_sha256'] == binding._hash(catalog.call('detail', row['pin'])['contract'])
    for channel in ('I16', 'I17'):
        assert any(i['code'] == 'contract_blocker' and channel in i['message'] for i in review['issues'])
        assert any(i['level'] == 'error' and channel in i['text']
                   for i in json.loads(check['content'][0]['text'])['issues'])
    assert save['isError'] and save['structuredContent'] == review and not output.exists()
    assert injection['isError']

    monkeypatch.delenv(prefix + 'PROJECT_ID')
    default = _server(calls[:1])[2]['result']['structuredContent']
    assert default['status'] == 'blocked' and default['generation_allowed'] is False
    assert default['instances'][0]['project_evidence'] == 'unverified'
    assert any(i['code'] == 'project_evidence_unverified' for i in default['issues'])
    assert not any(i['code'] == 'contract_blocker' for i in default['issues'])


def test_behavior_loader_imports_real_sibling_and_rejects_unpinned_artifact(tmp_path, monkeypatch):
    evidence = tmp_path / 'untrusted.json'
    evidence.write_text('{}')
    monkeypatch.setenv('SYSAI_PLC_MECHANISM_PROJECT_ID', 'mill')
    monkeypatch.setenv('SYSAI_PLC_MECHANISM_BEHAVIOR_EVIDENCE', str(evidence))
    # The upstream digest error proves the real sibling loader ran.
    import os
    inventory = os.environ.get('SYSAI_MECHANISM_INVENTORY_TEST')
    if not inventory:
        pytest.skip('Provision local operator inventory fixture')
    monkeypatch.setenv('SYSAI_PLC_MECHANISM_INVENTORY', inventory)
    with pytest.raises(binding.BindingError) as exc:
        binding._api(project_id='mill')
    assert isinstance(exc.value.__cause__, ValueError)
    assert 'pinned' in str(exc.value.__cause__).lower()
    binding._api(project_id='different-project')


def test_private_style_selection_actual_binding_and_atomic_failure(tmp_path, monkeypatch):
    def put(name, data):
        path = tmp_path / name
        path.write_bytes(binding._json(data))
        return str(path)

    native = put('native', 'source')
    digest = binding._hash('source')
    locator = dict(source_id='plc', source_instance='Drive', location='line:1')
    evidence = dict(id='e/[1]', kind='decoded_code', locator=locator, literal='Run request')
    artifact = dict(schema_version='1.0.0', project_id='donor', sources=[dict(source_id='plc', sha256=digest)],
                    mechanisms=[dict(id='drive', family='noria', source_locator=locator, roles=[], rules=[],
                                     dependencies=[], gaps=[], evidence=[evidence])])
    registry = dict(projects=[dict(project_id='donor', path=put('artifact', artifact), sha256=binding._hash(artifact),
                                   source_paths={'plc': native})], links=[])
    citations = [dict(donor_id='d', evidence_ids=['e/[1]'])]
    donor = dict(id='d', project_id='donor', mechanism_id='drive', artifact_sha256=binding._hash(artifact),
                 source_locator_sha256=binding._hash(locator))
    signal = dict(id='sensor', direction='input', plc_type='BOOL', polarity='high')
    style = dict(id='tested', donors=[donor], distinguishing_features=[], dependencies=[], differences=[], gaps=[],
                 clauses=[dict(id='a', phase='startup', guard='request', effects=['start'], citations=citations)],
                 targets=[dict(environment='Haiwell Happy', language='LD', citations=citations)],
                 signals=[dict(**signal, citations=citations)])
    library = dict(schema_version='1.0.0', families=[dict(family='noria', revision=1,
                   status='observed_unqualified', variants=[style])])
    monkeypatch.setenv('SYSAI_PLC_MECHANISM_PROJECT_ID', 'mill')
    monkeypatch.setenv('SYSAI_PLC_DEEP_EVIDENCE_REGISTRY', put('registry', registry))
    monkeypatch.setenv('SYSAI_PLC_FAMILY_LIBRARY', put('family', library))
    p = plan()
    row = instance('N1')
    selection = dict(family='noria', revision=1, variant='tested', environment='Haiwell Happy', language='LD',
                     features=[], signals=[signal])
    row.update(style=selection, bindings=[dict(role='sensor', point='I1', access='read')])
    p['instances'] = [row]
    p['points'] = [dict(id='I1', controller='PLC1', address='%IW1', direction='input', plc_type='INT', polarity='low')]
    r = binding.review(p)
    assert r['instances'][0]['style_review']['status'] == 'blocked'
    assert not r['instances'][0]['style_review']['generation_allowed']
    assert {i['code'] for i in r['issues']} >= {'style_signal_mismatch', 'style_blocker', 'project_evidence_unverified'}
    assert len(r['instances'][0]['style_review']['blockers']) == 2
    p['points'][0].update(address='%IX1.0', plc_type='BOOL', polarity='high')
    assert binding.review(p)['instances'][0]['style_review']['status'] == 'needs_clarification'
    selection['language'] = 'ST'
    assert 'Haiwell Happy supports LD only.' in binding.review(p)['instances'][0]['style_review']['blockers']
    selection.update(language='LD', revision=2)
    out = tmp_path / 'must-not-exist.json'
    assert binding.save_draft(p, out)['status'] == 'blocked'
    assert not out.exists()
    assert 'style_unverified' in {i['code'] for i in binding.review(p)['issues']}
    selection['revision'] = 1
    p['project_id'] = 'other'
    assert 'style_unverified' in {i['code'] for i in binding.review(p)['issues']}
    p['project_id'] = 'mill'
    donor['artifact_sha256'] = '0' * 64
    put('family', library)
    assert 'style_unverified' in {i['code'] for i in binding.review(p)['issues']}
