"""Synthetic policy and wiring fixtures only; never donor or deployment evidence."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
SEED = ROOT / 'hub' / 'seed' / 'plc-mechanisms'
sys.path.insert(0, str(SEED))
from contracts import Catalog
from executable_contracts import run_trace
from implementation_plan import ImplementationRegistry, ProjectImplementationCatalogs
sys.path.remove(str(SEED))


def digest(value):
    return sha256(json.dumps(value, ensure_ascii=True, sort_keys=True,
                             separators=(',', ':'), allow_nan=False).encode('ascii')).hexdigest()


def policy(family='conveyor', feedback=False):
    return dict(schema_version='1.0.0', contract_id='test-only', revision=7, family=family,
                profile='single_drive_feedback' if feedback else 'single_drive',
                origin=dict(kind='specified_policy', style=None, evidence=[], gaps=[]),
                signals=dict(stops=['head', 'tail'], permits=['healthy'], faults=['overload']),
                policy=dict(authority='selected_start_all_stop', startup='fresh_edge_after_ready', stop='immediate',
                            fault='latch_until_reset', reset='clear_only_when_inactive',
                            permit_loss='drop_and_require_fresh_edge', mode_change='drop_and_require_fresh_edge',
                            warm_fault='retain', cold_fault='clear', run_retention='never', start_delay_ms=75,
                            feedback_timeout_ms=125 if feedback else None))


def instance(iid='C1', cid='PLC1', family='conveyor', variant='dual-local-stop', offset=0, feedback=False):
    scope = dict(line=f'line-{cid}', cabinet=f'cabinet-{cid}', controller=cid)
    pins = ['ManualStart', 'AutoStart', 'Reset', 'stops.head', 'stops.tail', 'permits.healthy', 'faults.overload']
    if feedback:
        pins.append('Feedback')
    pins += ['DriveCommand', 'FaultLatched']
    ports, signals, points, bindings = [], [], [], []
    for i, pin in enumerate(pins):
        output = pin in ('DriveCommand', 'FaultLatched')
        polarity = 'low' if pin in ('stops.head', 'permits.healthy') else 'high'
        role, pid = f'role-{pin}', f'p-{iid}-{i}'
        desc = dict(direction='output' if output else 'input', plc_type='BOOL', polarity=polarity)
        port = dict(pin=pin, role=role)
        if not output:
            port['assertion'] = 'inactive' if pin == 'permits.healthy' else 'active'
        ports.append(port)
        signals.append(dict(id=role, **desc))
        points.append(dict(id=pid, controller=cid, address=f"%{'Q' if output else 'I'}X{offset+i}.0", **desc))
        bindings.append(dict(role=role, point=pid, access='write' if output else 'read'))
    controller_target = dict(environment='Machine Expert', language='ST')
    style = dict(family=family, variant=f'{variant}-style', revision=3, **controller_target,
                 features=[dict(id='configuration', value=variant)], signals=signals)
    contract_pin = dict(family=family, variant=variant, revision=2)
    inst = dict(id=iid, controller=cid, contract=contract_pin, style=style, bindings=bindings)
    pinned = {b['role']: dict(binding=b, point=p) for b, p in zip(bindings, points)}
    record = dict(project_id='test-project', instance=iid, **scope, style=style, contract_pin=contract_pin,
                  review_reference='synthetic-test-only', evidence_sha256=sha256(b'test only').hexdigest(),
                  bindings_sha256=digest(pinned), executable=policy('bucket-elevator' if family == 'noria' else family,
                                                                    feedback),
                  ports=ports, dependencies=[])
    return deepcopy((scope, dict(controller=cid, **controller_target), points, inst, record))


def plan_for(*fixtures):
    scope, targets, points, instances, records = zip(*fixtures)
    return dict(schema_version=1, project_id='test-project',
                controllers=list({r['controller']: r for r in scope}.values()),
                points=[p for block in points for p in block], instances=list(instances),
                dependencies=[], resources=[], links=[]), list({r['controller']: r for r in targets}.values()), list(records)


def persist(tmp_path, records):
    path = tmp_path / 'synthetic-registry.json'
    blob = json.dumps(dict(schema_version=1, records=records)).encode()
    path.write_bytes(blob)
    return path, sha256(blob).hexdigest()


def codes(result):
    assert result['status'] == 'blocked'
    assert result['instances'] == []
    assert result['generation_allowed'] is False
    return {i['code'] for i in result['issues']}


def test_exact_two_controller_selection_and_immutable_policy(tmp_path):
    plc1 = instance()
    plc2 = instance(iid='N1', cid='PLC2', family='noria', variant='ordinary', feedback=True)
    plan, targets, records = plan_for(plc1, plc2)
    path, pin = persist(tmp_path, records)
    catalog = Catalog(implementation_registry=path, implementation_registry_sha256=pin)
    args = dict(plan=plan, targets=targets)
    resolved = catalog.call('implementation_plan', args)
    assert resolved['registry_sha256'] == pin
    assert resolved['plan_sha256'] == digest(plan)
    assert resolved['status'] == 'draft_candidate'
    assert resolved['generation_allowed'] is False
    assert resolved['donor_equivalence'] == 'not_established'
    conv, noria = resolved['instances']
    assert conv['inputs']['stops'] == dict(head={'role': 'role-stops.head'}, tail={'role': 'role-stops.tail'})
    assert conv['source_semantics']['p-C1-3'] == dict(kind='electrical_level', active_when='active_low')
    assert dict(instance='C1', role='role-permits.healthy', assertion='inactive') in conv['binding_semantics']
    assert noria['style']['variant'] == 'ordinary-style'
    assert noria['scope']['controller'] == 'PLC2'
    assert noria['contract']['family'] == 'bucket-elevator'
    assert noria['contract']['policy']['start_delay_ms'] == 75
    assert noria['contract']['policy']['feedback_timeout_ms'] == 125
    assert noria['inputs']['Feedback'] == {'role': 'role-Feedback'}
    noria['contract']['policy']['start_delay_ms'] = 0
    assert catalog.call('implementation_plan', args)['instances'][1]['contract']['policy']['start_delay_ms'] == 75


@pytest.mark.parametrize(('mutation', 'code'), [
    (lambda p, t: p['instances'][0].pop('style'), 'unresolved_style'),
    (lambda p, t: p['instances'][0]['style'].update(variant='z-style'), 'implementation_unresolved'),
    (lambda p, t: p['instances'][0]['contract'].update(variant='z'), 'implementation_unresolved'),
    (lambda p, t: p['instances'][0]['style'].update(revision=4), 'implementation_unresolved'),
    (lambda p, t: p['instances'][0]['contract'].update(revision=4), 'implementation_unresolved'),
    (lambda p, t: p['instances'][0]['style']['features'][0].update(value='unknown'), 'style_feature_mismatch'),
    (lambda p, t: p['instances'][0].update(features=[{'id': 'configuration', 'value': 'z'}]), 'style_feature_mismatch'),
    (lambda p, t: p['controllers'][0].update(cabinet='another'), 'implementation_unresolved'),
    (lambda p, t: p.update(project_id='other-project'), 'implementation_unresolved'),
    (lambda p, t: p['points'][0].update(address='%IX99.0'), 'binding_revision_mismatch'),
    (lambda p, t: p['points'][0].update(polarity='unknown'), 'role_type_or_polarity_mismatch'),
    (lambda p, t: p['points'][0].update(plc_type='REAL'), 'role_type_or_polarity_mismatch'),
    (lambda p, t: p['instances'][0]['bindings'].pop(3), 'style_roles_mismatch'),
    (lambda p, t: p['instances'][0]['bindings'][0].update(point=p['points'][1]['id']), 'aliased_role_point'),
    (lambda p, t: p['points'][0].update(controller='plc1'), 'unresolved_local_role'),
    (lambda p, t: t[0].update(environment='Haiwell Happy'), 'unsupported_language'),
    (lambda p, t: t[0].update(language='LD'), 'unsupported_target_adapter'),
    (lambda p, t: t[0].update(environment='Haiwell Happy', language='LD'), 'unsupported_target_adapter'),
    (lambda p, t: t[0].update(controller='plc1'), 'target_scope'),
])
def test_mismatches_never_resolve_to_another_style(tmp_path, mutation, code):
    plan, targets, records = plan_for(instance(family='noria', variant='ordinary'))
    registry = ImplementationRegistry(*persist(tmp_path, records))
    mutation(plan, targets)
    assert code in codes(registry.resolve(plan, targets))


def dependency(source, target):
    return dict(source=source, target=target, requirement='downstream', kind='route', relationship='confirmed-running')


def require(target):
    return dict(id='downstream', kind='route', relationship='confirmed-running',
                target_contract=target['contract_pin'], target_instance=target['instance'])


def test_dependency_endpoints_exact_and_supported_execution_is_separate(tmp_path):
    plan, targets, records = plan_for(instance(), instance(iid='C2', offset=16), instance(iid='C3', cid='PLC2'))
    records[0]['dependencies'] = [require(records[1])]
    registry = ImplementationRegistry(*persist(tmp_path, records))
    assert 'missing_dependency' in codes(registry.resolve(plan, targets))
    plan['dependencies'] = [dependency('C1', 'C2')]
    assert codes(registry.resolve(plan, targets)) == {'dependency_execution_unsupported'}
    plan['dependencies'] = [dependency('C1', 'C3')]
    found = codes(registry.resolve(plan, targets))
    assert {'nonlocal_dependency', 'dependency_mismatch'} <= found
    plan['dependencies'] = [dependency('C1', 'c2'), dependency('C1', 'C2')]
    found = codes(registry.resolve(plan, targets))
    assert {'invalid_dependency_endpoint', 'duplicate_dependency'} <= found
    records[1]['dependencies'] = [require(records[0])]
    cyclic_registry = ImplementationRegistry(*persist(tmp_path, records))
    plan['dependencies'] = [dependency('C1', 'C2'), dependency('C2', 'C1')]
    assert {'route_cycle', 'dependency_execution_unsupported'} == codes(cyclic_registry.resolve(plan, targets))


def test_registry_integrity_and_no_implicit_approval(tmp_path):
    plan, targets, records = plan_for(instance())
    assert 'implementation_registry_unavailable' in codes(ImplementationRegistry().resolve(plan, targets))
    path, pin = persist(tmp_path, records)
    with pytest.raises(ValueError, match='absolute path and SHA-256'):
        ImplementationRegistry(path)
    path.write_bytes(path.read_bytes() + b'\n')
    with pytest.raises(ValueError, match='SHA-256 mismatch'):
        ImplementationRegistry(path, pin)
    records[0]['executable']['origin']['kind'] = 'donor_candidate'
    with pytest.raises(ValueError, match='not a donor candidate'):
        ImplementationRegistry(*persist(tmp_path, records))


@pytest.mark.parametrize('mutation', [
    lambda r: r['ports'].pop(3),
    lambda r: r['ports'][0].pop('assertion'),
    lambda r: r['ports'][1].update(role=r['ports'][0]['role']),
    lambda r: r['executable']['policy'].update(feedback_timeout_ms=0),
    lambda r: r['executable']['policy'].update(start_delay_ms=None),
    lambda r: r['executable']['policy'].update(start_delay_ms=2**32),
    lambda r: r['executable']['policy'].update(reset='unknown'),
])
def test_no_partial_or_unresolved_runtime_contract(tmp_path, mutation):
    _, _, records = plan_for(instance())
    mutation(records[0])
    with pytest.raises(ValueError):
        ImplementationRegistry(*persist(tmp_path, records))


def test_stdio_resolves_only_operator_registry(tmp_path):
    plan, targets, records = plan_for(instance())
    path, pin = persist(tmp_path, records)

    def rpc(i, **arguments):
        return dict(jsonrpc='2.0', id=i, method='tools/call',
                    params=dict(name='plc_mechanism_implementation_plan', arguments=dict(plan=plan, targets=targets) | arguments))

    proc = subprocess.run([sys.executable, str(SEED / 'server.py'), '--implementation-registry', str(path),
                           '--implementation-registry-sha256', pin], text=True, check=True, capture_output=True,
                          input='\n'.join(json.dumps(r) for r in (rpc(1), rpc(2, registry=str(path)))))
    accepted, refused = [json.loads(line)['result'] for line in proc.stdout.splitlines()]
    assert accepted['structuredContent']['status'] == 'draft_candidate'
    assert refused['isError']


def test_resolved_policy_runs_protection_delay_reset_and_fresh_start(tmp_path):
    plan, targets, records = plan_for(instance(family='noria', variant='ordinary', feedback=True))
    result = ImplementationRegistry(*persist(tmp_path, records)).resolve(plan, targets)
    selected = result['instances'][0]

    def scan(**overrides):
        return dict(duration_ms=25, restart='none', mode='manual', manual_start=False, auto_start=False,
                    reset=False, feedback=False, stops=dict(head=False, tail=False), permits=dict(healthy=True),
                    faults=dict(overload=False)) | overrides

    trace = run_trace(selected['contract'], [
        scan(restart='cold'), scan(manual_start=True), scan(duration_ms=74), scan(duration_ms=1),
        scan(duration_ms=125, reset=True), scan(reset=True), scan(),
        scan(reset=True, faults={'overload': True}), scan(), scan(reset=True),
        scan(manual_start=True), scan(), scan(manual_start=True),
        scan(duration_ms=75, stops={'head': False, 'tail': True}),
    ])
    assert trace['validation']['runnable']
    assert trace['scan_errors'] == []
    frames = trace['frames']
    assert [x['outputs']['drive_command'] for x in frames] == [False] * 3 + [True] + [False] * 10
    assert 'feedback_timeout' in frames[4]['effects']
    assert 'reject_reset_standing_fault' in frames[4]['effects']
    assert frames[5]['outputs']['fault_latched']
    assert 'reject_reset_standing_fault' in frames[7]['effects']
    assert 'clear_fault' in frames[9]['effects']
    assert 'accept_start' not in frames[10]['effects']
    assert 'accept_start' in frames[12]['effects']
    assert 'stop_asserted' in frames[13]['effects']


def map_for(tmp_path, projects, **kwargs):
    blob = json.dumps(dict(schema_version=1, projects=projects)).encode()
    path = tmp_path / 'synthetic-project-map.json'
    path.write_bytes(blob)
    return ProjectImplementationCatalogs(path, sha256(blob).hexdigest(), **kwargs)


def map_project(tmp_path, records, name='test-project'):
    registry, registry_hash = persist(tmp_path, records)
    evidence = tmp_path / 'synthetic-evidence.txt'
    evidence.write_bytes(b'test only')
    return dict(project_id=name, implementation_registry=dict(path=str(registry), sha256=registry_hash),
                review_evidence=[dict(path=str(evidence), sha256=sha256(evidence.read_bytes()).hexdigest())])


def test_authoritative_project_map_to_choices_and_resolution(tmp_path):
    plan, targets, records = plan_for(instance())
    project = map_project(tmp_path, records)
    other = dict(project, project_id='unrelated-project', inventory=dict(path=str(tmp_path / 'absent'), sha256='a' * 64))
    catalogs = map_for(tmp_path, [project, other])
    assert catalogs.open('unknown-project') is None
    assert catalogs.open('Test-Project') is None
    catalog = catalogs.open('test-project')
    controller = plan['controllers'][0]
    inst = plan['instances'][0]
    query = dict(project_id=plan['project_id'], **controller, instance=inst['id'],
                 contract_pin=inst['contract'], environment='Machine Expert', language='ST')
    choices = catalog.call('implementation_choices', query)
    assert choices['status'] == 'choices_available'
    assert choices['generation_allowed'] is False
    assert choices['choices'][0]['style'] == inst['style']
    policy = catalog.call('implementation_plan', dict(plan=plan, targets=targets))
    assert policy['instances'][0]['implementation_sha256'] == choices['choices'][0]['implementation_sha256']
    assert catalog.call('implementation_choices', dict(query, cabinet='other'))['choices'] == []
    assert catalog.call('implementation_choices', dict(query, project_id='unrelated-project'))['reason'] == 'project_scope_mismatch'
    changed = dict(plan, project_id='unrelated-project')
    assert codes(catalog.call('implementation_plan', dict(plan=changed, targets=targets))) == {'project_scope_mismatch'}


def test_project_map_rejects_foreign_or_changed_review_bytes(tmp_path):
    _, _, records = plan_for(instance())
    wrong_owner = map_project(tmp_path, records, 'some-other-project')
    with pytest.raises(ValueError, match='record for another project'):
        map_for(tmp_path, [wrong_owner]).open('some-other-project')
    project = map_project(tmp_path, records)
    catalogs = map_for(tmp_path, [project])
    Path(project['review_evidence'][0]['path']).write_bytes(b'changed')
    with pytest.raises(ValueError, match='review evidence SHA-256 mismatch'):
        catalogs.open('test-project')
    project['review_evidence'] = []
    with pytest.raises(ValueError, match='not pinned for this project'):
        map_for(tmp_path, [project]).open('test-project')


def test_project_map_rejects_stale_inventory_and_guessed_or_ambiguous_identity(tmp_path):
    _, _, records = plan_for(instance())
    project = map_project(tmp_path, records)
    inventory = tmp_path / 'synthetic-unparsed-inventory.json'
    inventory.write_bytes(b'newer revision')
    project['inventory'] = dict(path=str(inventory), sha256='a' * 64)
    with pytest.raises(ValueError, match='Project inventory SHA-256 mismatch'):
        map_for(tmp_path, [project]).open('test-project')
    with pytest.raises(ValueError, match='Ambiguous project_id'):
        map_for(tmp_path, [project, dict(project, project_id='TEST-PROJECT')])


def test_known_contract_dependencies_cannot_be_erased_in_policy_registry(tmp_path):
    plan, targets, records = plan_for(instance())
    base = next(row for row in json.loads((SEED / 'catalog.json').read_text())['contracts']
                if row['family'] == 'conveyor')
    contract = dict(base, **records[0]['contract_pin'], dependencies=[{'id': 'downstream', 'relationship': 'feeds'}])
    # Keep the new fixture focused on the dependency; unrelated draft questions
    # do not conflict with the independently supplied policy.
    registry, pin = persist(tmp_path, records)
    catalog = Catalog(contracts=[contract], implementation_registry=registry, implementation_registry_sha256=pin)
    chosen = plan['instances'][0]
    choice_args = dict(project_id=plan['project_id'], **plan['controllers'][0], instance=chosen['id'],
                       contract_pin=chosen['contract'], environment='Machine Expert', language='ST')
    assert catalog.call('implementation_choices', choice_args)['reason'] == 'catalog_constraint_conflict'
    result = catalog.call('implementation_plan', dict(plan=plan, targets=targets))
    assert 'catalog_constraint_conflict' in codes(result)
    assert any('Known mechanism dependency' in row['message'] for row in result['issues'])


def test_ordinary_and_z_selections_can_have_distinct_existing_policies(tmp_path):
    ordinary = instance(family='noria', variant='ordinary', feedback=True)
    z = instance(iid='Z1', family='noria', variant='z', offset=16, feedback=True)
    z[4]['executable']['policy']['start_delay_ms'] = 150
    plan, targets, records = plan_for(ordinary, z)
    registry = ImplementationRegistry(*persist(tmp_path, records))
    result = registry.resolve(plan, targets)
    assert result['status'] == 'draft_candidate'
    a, b = result['instances']
    assert a['implementation_sha256'] != b['implementation_sha256']
    assert (a['contract']['policy']['start_delay_ms'], b['contract']['policy']['start_delay_ms']) == (75, 150)
    plan['instances'][0]['style'] = deepcopy(plan['instances'][1]['style'])
    assert 'implementation_unresolved' in codes(registry.resolve(plan, targets))


def running_permit(producer, **overrides):
    execution = dict(kind='running_permit_v1', consumer_pin='permits.healthy',
                     producer_feedback_role='role-Feedback', producer_implementation_sha256=digest(producer),
                     evidence_sha256=producer['evidence_sha256'])
    execution.update(overrides)
    return dict(require(producer), execution=execution)


def test_project_scoped_two_drive_running_permit_same_scan(tmp_path):
    plan, targets, records = plan_for(instance(), instance(iid='C2', offset=16, feedback=True))
    records[0]['dependencies'] = [running_permit(records[1])]
    plan['dependencies'] = [dependency('C1', 'C2')]
    catalog = map_for(tmp_path, [map_project(tmp_path, records)]).open('test-project')
    request = dict(plan=plan, targets=targets)
    assert codes(catalog.call('implementation_plan', request)) == {'dependency_execution_unsupported'}
    result = catalog.call('implementation_plan', dict(request, dependency_adapter='running_permit_v1'))
    assert result['status'] == 'draft_candidate' and not result['generation_allowed']
    graph = result['dependency_graph']
    assert graph['schedules'] == {'PLC1': ['C2', 'C1']}
    edge, = graph['edges']
    assert edge == dict(kind='running_permit_v1', controller='PLC1', requirement='downstream',
                        relationship='confirmed-running', consumer='C1', consumer_pin='permits.healthy',
                        consumer_role='role-permits.healthy', producer='C2', producer_result='DriveCommand',
                        producer_feedback_pin='Feedback', producer_feedback_role='role-Feedback',
                        producer_implementation_sha256=digest(records[1]), evidence_sha256=records[1]['evidence_sha256'])
    rows = {r['id']: r for r in result['instances']}
    scans = {iid: [] for iid in rows}

    def scan(index, start, physical, stop, feedback):
        return dict(duration_ms=100, restart='cold' if index == 0 else 'none', mode='manual',
                    manual_start=start, auto_start=False, reset=False, feedback=feedback,
                    stops={'head': stop, 'tail': False}, permits={'healthy': physical}, faults={'overload': False})

    output = []
    # Start producer; command alone must not permit. Confirm feedback, then
    # start consumer. Keep feedback high when commanding producer off.
    images = [(0, 0, 0, 0, 1), (0, 0, 0, 0, 1), (1, 0, 0, 0, 1), (0, 1, 0, 0, 1),
              (0, 0, 0, 1, 0), (0, 0, 0, 1, 1), (0, 1, 0, 1, 1), (0, 1, 0, 1, 1),
              (0, 1, 1, 1, 1), (0, 1, 0, 1, 1)]
    for i, (p_start, c_start, p_stop, feedback, c_physical) in enumerate(images):
        commands = {}
        for iid in graph['schedules']['PLC1']:
            if iid == edge['producer']:
                image = scan(i, bool(p_start), True, bool(p_stop), bool(feedback))
            else:
                permit = bool(c_physical) and commands[edge['producer']] and scans[edge['producer']][-1]['feedback']
                image = scan(i, bool(c_start), permit, False, None)
            scans[iid].append(image)
            trace = run_trace(rows[iid]['contract'], scans[iid])
            assert not trace['scan_errors']
            commands[iid] = trace['frames'][-1]['outputs']['drive_command']
        output.append((commands['C2'], commands['C1']))
    assert output[3:9] == [(True, False)] * 4 + [(True, True), (False, False)]
    assert output[9] == (False, False)


@pytest.mark.parametrize('case,code', [
    ('cycle', 'route_cycle'), ('cross-controller', 'nonlocal_dependency'),
    ('unpinned-evidence', 'dependency_evidence_unverified'), ('unscoped', 'dependency_evidence_unverified'),
    ('wrong-feedback-role', 'dependency_producer_mismatch'), ('no-feedback', 'dependency_producer_mismatch'),
    ('stale-producer', 'dependency_producer_mismatch'), ('wrong-consumer-pin', 'dependency_consumer_mismatch'),
    ('duplicate-pin', 'dependency_consumer_mismatch'), ('unreviewed', 'dependency_execution_unsupported'),
])
def test_running_permit_graph_rejects_unsupported_or_unproven_edges(tmp_path, case, code):
    plan, targets, records = plan_for(instance(feedback=True), instance(iid='C2', offset=16,
        cid='PLC2' if case == 'cross-controller' else 'PLC1', feedback=case != 'no-feedback'))
    records[0]['dependencies'] = [running_permit(records[1])]
    plan['dependencies'] = [dependency('C1', 'C2')]
    execution = records[0]['dependencies'][0]['execution']
    if case == 'cycle':
        records[1]['dependencies'] = [running_permit(records[0])]
        plan['dependencies'].append(dependency('C2', 'C1'))
    elif case == 'unpinned-evidence':
        execution['evidence_sha256'] = '1' * 64
    elif case == 'wrong-feedback-role':
        execution['producer_feedback_role'] = 'role-DriveCommand'
    elif case == 'stale-producer':
        records[1]['executable']['policy']['feedback_timeout_ms'] += 1
    elif case == 'wrong-consumer-pin':
        execution['consumer_pin'] = 'stops.head'
    elif case == 'duplicate-pin':
        records[0]['dependencies'].append(dict(records[0]['dependencies'][0], id='another'))
        plan['dependencies'].append(dict(plan['dependencies'][0], requirement='another'))
    elif case == 'unreviewed':
        records[0]['dependencies'][0].pop('execution')
    if case == 'unscoped':
        result = ImplementationRegistry(*persist(tmp_path, records)).resolve(
            plan, targets, dependency_adapter='running_permit_v1')
    else:
        catalog = map_for(tmp_path, [map_project(tmp_path, records)]).open('test-project')
        result = catalog.call('implementation_plan', dict(plan=plan, targets=targets, dependency_adapter='running_permit_v1'))
    assert code in codes(result)
    assert result['status'] == 'blocked' and not result['instances'] and result['dependency_graph'] is None


def retarget(fixture, environment, language):
    scope, target, points, item, record = deepcopy(fixture)
    selected = dict(environment=environment, language=language)
    for row in (target, item['style'], record['style']):
        row.update(selected)
    return scope, target, points, item, record


@pytest.mark.parametrize('environment', ['Machine Expert', 'Haiwell Happy'])
def test_ld_implementation_choices_and_resolution_require_exact_target(tmp_path, environment):
    ld = retarget(instance(iid='C2', cid='PLC2'), environment, 'LD')
    plan, targets, records = plan_for(instance(), ld)
    other_environment = 'Haiwell Happy' if environment == 'Machine Expert' else 'Machine Expert'
    callback_calls = []

    def validate_ld(contract):
        callback_calls.append(deepcopy(contract))
        contract['policy']['start_delay_ms'] = 0  # A runtime callback cannot edit the reviewed record.

    project = map_project(tmp_path, records)
    catalogs = map_for(tmp_path, [project], policy_validators={(environment, 'LD'): validate_ld})
    catalog = catalogs.open('test-project')
    assert callback_calls == [records[1]['executable']]
    query = dict(project_id=plan['project_id'], **plan['controllers'][1], instance='C2',
                 contract_pin=plan['instances'][1]['contract'], environment=environment, language='LD')
    choices = catalog.call('implementation_choices', query)
    assert choices['status'] == 'choices_available'
    assert choices['choices'][0]['style'] == ld[3]['style']
    assert choices['generation_allowed'] is False
    assert catalog.call('implementation_choices', dict(query, environment=other_environment))['reason'] == 'unsupported_target_adapter'
    assert not catalog.call('implementation_choices', dict(query, language='ST'))['choices']
    for narrowed in (True, False):
        active = deepcopy(plan)
        active_targets = targets
        if narrowed:
            active.update(controllers=plan['controllers'][1:], instances=plan['instances'][1:], points=ld[2])
            active_targets = targets[1:]
        result = catalog.call('implementation_plan', dict(plan=active, targets=active_targets))
        assert result['status'] == 'draft_candidate'
        assert not result['generation_allowed'] and not result['engineering_qualified'] and not result['deployment_approved']
        assert result['vendor_compile_required'] and result['physical_verification_required']
        assert result['instances'][-1]['contract'] == records[1]['executable']
        assert result['instances'][-1]['implementation_sha256'] == choices['choices'][0]['implementation_sha256']
    plan['instances'][1]['style']['language'] = 'ST'
    assert codes(catalog.call('implementation_plan', dict(plan=plan, targets=targets))) == {'style_target_mismatch'}
    plan['instances'][1]['style']['language'] = 'LD'
    plan['instances'][1]['style']['revision'] += 1
    assert codes(catalog.call('implementation_plan', dict(plan=plan, targets=targets))) == {'implementation_unresolved'}


def test_ld_registry_admission_requires_adapter_policy_and_project_proof(tmp_path):
    _, _, records = plan_for(retarget(instance(), 'Haiwell Happy', 'LD'))
    project = map_project(tmp_path, records)
    with pytest.raises(ValueError, match='No reviewed policy adapter'):
        map_for(tmp_path, [project]).open('test-project')
    validators = {('Haiwell Happy', 'LD'): lambda contract: None}
    with pytest.raises(ValueError, match='requires project-pinned implementation evidence'):
        ImplementationRegistry(*persist(tmp_path, records), policy_validators=validators)
    with pytest.raises(ValueError, match='exact LD target'):
        map_for(tmp_path, [project], policy_validators={('Haiwell Happy', 'ST'): lambda contract: None})
    project_without_proof = dict(project, review_evidence=[])
    with pytest.raises(ValueError, match='not pinned for this project'):
        map_for(tmp_path, [project_without_proof], policy_validators=validators).open('test-project')

    def unsupported_policy(contract):
        assert contract == records[0]['executable']
        raise ValueError('synthetic policy unsupported')

    with pytest.raises(ValueError, match='synthetic policy unsupported'):
        map_for(tmp_path, [project], policy_validators={('Haiwell Happy', 'LD'): unsupported_policy}).open('test-project')


def test_ld_dependency_cannot_borrow_st_running_permit_adapter(tmp_path):
    def retarget_ld(fixture):
        return retarget(fixture, 'Machine Expert', 'LD')

    plan, targets, records = plan_for(retarget_ld(instance()), retarget_ld(instance(iid='C2', offset=16, feedback=True)))
    records[0]['dependencies'] = [running_permit(records[1])]
    plan['dependencies'] = [dependency('C1', 'C2')]
    validators = {('Machine Expert', 'LD'): lambda contract: None}
    catalog = map_for(tmp_path, [map_project(tmp_path, records)], policy_validators=validators).open('test-project')
    result = catalog.call('implementation_plan', dict(plan=plan, targets=targets, dependency_adapter='running_permit_v1'))
    assert codes(result) == {'dependency_execution_unsupported'}
    assert result['dependency_graph'] is None

    with pytest.raises(ValueError, match='matching exact LD policy validator'):
        map_for(tmp_path, [map_project(tmp_path, records)], policy_validators=validators,
                running_permit_targets=[('Haiwell Happy', 'LD')])

    catalog = map_for(tmp_path, [map_project(tmp_path, records)], policy_validators=validators,
                      running_permit_targets=[('Machine Expert', 'LD')]).open('test-project')
    result = catalog.call('implementation_plan', dict(plan=plan, targets=targets, dependency_adapter='running_permit_v1'))
    assert result['status'] == 'draft_candidate' and not result['generation_allowed']
    assert result['dependency_graph']['schedules'] == {'PLC1': ['C2', 'C1']}
    assert result['dependency_graph']['edges'][0]['producer_implementation_sha256'] == digest(records[1])


def test_same_mechanism_and_style_pin_do_not_substitute_between_languages(tmp_path):
    st = instance()
    ld = retarget(st, 'Machine Expert', 'LD')
    ld[4]['executable']['policy']['start_delay_ms'] = 125
    validators = {('Machine Expert', 'LD'): lambda contract: None}
    project = map_project(tmp_path, [st[4], ld[4]])
    catalog = map_for(tmp_path, [project], policy_validators=validators).open('test-project')
    choices = []
    for fixture in (st, ld):
        plan, targets, rows = plan_for(fixture)
        item = plan['instances'][0]
        query = dict(project_id=plan['project_id'], **targets[0], line=fixture[0]['line'],
                     cabinet=fixture[0]['cabinet'], instance=item['id'], contract_pin=item['contract'])
        choice = catalog.call('implementation_choices', query)['choices']
        assert len(choice) == 1 and choice[0]['style'] == item['style']
        result = catalog.call('implementation_plan', dict(plan=plan, targets=targets))
        assert result['instances'][0]['contract'] == rows[0]['executable']
        assert result['instances'][0]['implementation_sha256'] == choice[0]['implementation_sha256']
        choices.append(choice[0]['implementation_sha256'])
    assert len(set(choices)) == 2
