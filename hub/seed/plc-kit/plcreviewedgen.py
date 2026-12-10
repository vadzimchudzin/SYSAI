"""Write-time adapter for exact operator-reviewed mechanism policies.

The binding plan and selected targets must come from the trusted project
adapter. Only runtime scheduling/adapter symbols are specified separately;
never accept caller-provided policy text or a pre-resolved candidate.
"""
from copy import deepcopy
import json

import plccontractgen as gen
import plccontractplan as translation
import plcmechanisms as mechanisms


def _running_permits(plan, result, controller):
    """Accept only typed, exact catalog execution edges for this PLC."""
    if plan['links'] or plan['resources']:
        raise gen.DraftError('Reviewed generation does not execute links or resource arbitration')
    graph = result.get('dependency_graph')
    if not plan['dependencies'] and graph is None:
        return [], None
    if not graph or graph['adapter'] != 'running_permit_v1' or set(graph['schedules']) != {controller}:
        raise gen.DraftError('Catalog did not explicitly approve all exact running permits')
    rows = {r['id']: r for r in result['instances']}
    order = graph['schedules'][controller]
    if len(order) != len(rows) or set(order) != rows.keys():
        raise gen.DraftError('Catalog running schedule does not cover the exact reviewed instances')
    ranks = {iid: i for i, iid in enumerate(order)}
    expected = sorted((r['source'], r['target'], r['requirement'], r['relationship']) for r in plan['dependencies'])
    edges = graph['edges']
    actual = sorted((r['consumer'], r['producer'], r['requirement'], r['relationship']) for r in edges)
    if actual != expected:
        raise gen.DraftError('Catalog did not explicitly approve all exact running permits')
    for row in edges:
        consumer, producer = row['consumer'], row['producer']
        group, _, key = row['consumer_pin'].partition('.')
        permit = rows.get(consumer, {}).get('inputs', {}).get('permits', {}).get(key, {})
        producer_row = rows.get(producer, {})
        if (row['controller'] != controller or row['kind'] != 'running_permit_v1' or
                consumer not in ranks or producer not in ranks or ranks[consumer] <= ranks[producer] or
                group != 'permits' or permit.get('role') != row['consumer_role'] or
                row['producer_result'] != 'DriveCommand' or row['producer_feedback_pin'] != 'Feedback' or
                producer_row.get('inputs', {}).get('Feedback', {}).get('role') != row['producer_feedback_role'] or
                producer_row.get('implementation_sha256') != row['producer_implementation_sha256']):
            raise gen.DraftError('Invalid catalog running permit endpoints, ports or schedule')
    return edges, order


def prepare(plan, targets, schedule, *, api=None):
    """Validate and render one controller; no filesystem output.

    schedule = {tasks: [{name, program, period_ms, priority}], instances:
      {plan_instance_id: {task, fb_type, mode, restart, fault_status?}}}.
    mode/restart and optional fault_status are explicitly named logical ports,
    not assertions that external producers or consumers are installed.
    """
    if type(targets) is not list or len(targets) != 1 or len(plan['controllers']) != 1:
        raise gen.DraftError('Supply one exact current PLC slice to reviewed generation')
    target = targets[0]
    renderer = mechanisms._reviewed_renderer(target['environment'], target['language'])
    controller = target['controller']
    trusted = api if api is not None else mechanisms._api(project_id=plan['project_id'], implementations=True)
    result = trusted[1].call('implementation_plan', {'plan': plan, 'targets': targets,
                                                      'dependency_adapter': 'running_permit_v1'})
    if result['status'] != 'draft_candidate':
        raise gen.DraftError('; '.join(f"{i['code']}: {i['message']}" for i in result['issues']))
    permits, order = _running_permits(plan, result, controller)
    report = mechanisms.review(plan, api=trusted, generation_controller=None if permits else controller)
    # Registry approval supplies exact scoped implementation/point evidence.
    # A draft family may not yet declare its project-specific style roles;
    # the exact style and linked contract constraints are checked by Catalog.
    # Do not waive graph, address, ownership, binding or feature errors.
    evidence_only = {'project_evidence_unverified', 'contract_blocker', 'style_unverified', 'style_blocker',
                     'undeclared_role', 'undeclared_dependency'}
    errors = [i for i in report['issues'] if i['level'] == 'error' and i['code'] not in evidence_only]
    if errors:
        raise gen.DraftError('; '.join(f"{i['code']}: {i['subject']}: {i['message']}" for i in errors))
    gen._object(schedule, 'tasks', 'instances')
    rows = result['instances']
    if order:
        by_id = {row['id']: row for row in rows}
        rows = [by_id[iid] for iid in order]
    if not rows or type(schedule['instances']) is not dict or schedule['instances'].keys() != {r['id'] for r in rows}:
        raise gen.DraftError('Explicit scheduling must cover all reviewed mechanisms exactly')
    spec = dict(schema_version=1, project_id=plan['project_id'],
                controllers=[dict(id=controller, target=target['environment'], language=target['language'],
                                  tasks=deepcopy(schedule['tasks']))], instances=[], source_semantics={}, binding_semantics=[])
    points = {row['id']: row for row in plan['points']}
    for row in rows:
        iid = row['id']
        declaration = schedule['instances'][iid]
        required = {'task', 'fb_type', 'mode', 'restart'}
        if 'FaultLatched' not in row['results']:
            required.add('fault_status')
        gen._object(declaration, *sorted(required))
        inputs, results = deepcopy(row['inputs']), deepcopy(row['results'])
        inputs.update(Mode={'offline': declaration['mode']}, Restart={'offline': declaration['restart']})
        if 'fault_status' in declaration:
            results['FaultLatched'] = {'offline': declaration['fault_status']}
        for pin, ref in row['results'].items():
            if points[row['role_points'][ref['role']]].get('polarity') != 'high':
                raise gen.DraftError(f'{iid}/{pin}: output adapter requires a reviewed active-high point')
        for pid, declaration_ in row['source_semantics'].items():
            if spec['source_semantics'].setdefault(pid, declaration_) != declaration_:
                raise gen.DraftError(f'{pid}: contradictory electrical semantics')
        spec['binding_semantics'].extend(row['binding_semantics'])
        spec['instances'].append(dict(id=iid, task=declaration['task'], fb_type=declaration['fb_type'],
                                      contract=row['contract'], inputs=inputs, results=results))
    executable_edges = [(translation._artifact_id(edge['consumer'], 'Mechanism'),
                         translation._artifact_id(edge['producer'], 'Mechanism'),
                         edge['consumer_pin'].partition('.')[2]) for edge in permits]
    files = None

    def render(project):
        nonlocal files
        files = renderer(project, reviewed_running_permits=executable_edges)

    compiled = translation._translate(plan, spec, report, reviewed=True, _renderer=render)
    artifact = compiled['project']['controllers'][0]['id']
    evidence = dict(artifact_controller=artifact, status='offline_reviewed_draft', project_id=plan['project_id'], controller=controller,
                    compiled=False, deployment_approved=False, provenance=compiled['provenance'],
                    implementations={r['id']: r['implementation_sha256'] for r in rows}, running_permits=permits,
                    **{k: result[k] for k in ('plan_sha256', 'targets_sha256', 'registry_sha256')})
    files[f'{artifact}/reviewed-generation.json'] = gen._json(evidence)
    return files, evidence



def attach_build_handoff(files, evidence, handoff, target):
    """Separate management identity from the exact approved hardware model string."""
    if handoff['unit'] != evidence['controller']:
        raise gen.DraftError('Reviewed build handoff belongs to another PLC')
    path = f"{evidence['artifact_controller']}/project.json"
    meta = json.loads(files[path])
    meta['controller'] = handoff['hardware']
    meta['reviewed_source'] = dict(unit=handoff['unit'], revision=handoff['revision'],
                                   environment=target['environment'], language=target['language'])
    files[path] = gen._json(meta)
