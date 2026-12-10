"""Write-time adapter for exact operator-reviewed mechanism policies.

The binding plan and selected targets must come from the trusted project
adapter. Only runtime scheduling/adapter symbols are specified separately;
never accept caller-provided policy text or a pre-resolved candidate.
"""
from copy import deepcopy

import plccontractgen as gen
import plccontractplan as translation
import plcmechanisms as mechanisms


def _running_permits(plan, result):
    """Accept only explicit catalog approval of all exact plan edges."""
    if plan['links'] or plan['resources']:
        raise gen.DraftError('Reviewed generation does not execute links or resource arbitration')
    approved = result.get('running_permits', [])
    expected = []
    for edge in plan['dependencies']:
        if (edge['kind'], edge['relationship']) != ('interlock', 'requires_running') or edge.get('link') or edge.get('links'):
            raise gen.DraftError('Only reviewed local requires_running interlocks can execute')
        expected.append({k: edge[k] for k in ('source', 'target', 'requirement')})
    keys = lambda rows: sorted((r['source'], r['target'], r['requirement']) for r in rows)
    if keys(expected) != keys(approved):
        raise gen.DraftError('Catalog did not explicitly approve all exact running permits')
    return expected


def prepare(plan, targets, schedule, *, api=None):
    """Validate and render one controller; no filesystem output.

    schedule = {tasks: [{name, program, period_ms, priority}], instances:
      {plan_instance_id: {task, fb_type, mode, restart, fault_status?}}}.
    mode/restart and optional fault_status are explicitly named logical ports,
    not assertions that external producers or consumers are installed.
    """
    if type(targets) is not list or len(targets) != 1 or len(plan['controllers']) != 1:
        raise gen.DraftError('Supply one exact current PLC slice to reviewed generation')
    if (targets[0]['environment'], targets[0]['language']) != ('Machine Expert', 'ST'):
        raise gen.DraftError('Reviewed source-style generation supports Machine Expert ST only; LD is unsupported')
    controller = targets[0]['controller']
    trusted = api if api is not None else mechanisms._api(project_id=plan['project_id'], implementations=True)
    report = mechanisms.review(plan, api=trusted, generation_controller=controller)
    # Registry approval supplies exact scoped implementation/point evidence.
    # A draft family may not yet declare its project-specific style roles;
    # the exact style and linked contract constraints are checked by Catalog.
    # Do not waive graph, address, ownership, binding or feature errors.
    evidence_only = {'project_evidence_unverified', 'contract_blocker', 'style_unverified', 'style_blocker',
                     'undeclared_role', 'undeclared_dependency'}
    errors = [i for i in report['issues'] if i['level'] == 'error' and i['code'] not in evidence_only]
    if errors:
        raise gen.DraftError('; '.join(f"{i['code']}: {i['subject']}: {i['message']}" for i in errors))
    result = trusted[1].call('implementation_plan', {'plan': plan, 'targets': targets})
    if result['status'] != 'draft_candidate':
        raise gen.DraftError('; '.join(f"{i['code']}: {i['message']}" for i in result['issues']))

    permits = _running_permits(plan, result)
    gen._object(schedule, 'tasks', 'instances')
    rows = result['instances']
    if not rows or type(schedule['instances']) is not dict or schedule['instances'].keys() != {r['id'] for r in rows}:
        raise gen.DraftError('Explicit scheduling must cover all reviewed mechanisms exactly')
    target = targets[0]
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
    compiled = translation._translate(plan, spec, report, reviewed=True)
    executable_edges = [(translation._artifact_id(edge['source'], 'Mechanism'),
                         translation._artifact_id(edge['target'], 'Mechanism')) for edge in permits]
    files = gen.render(compiled['project'], reviewed_running_permits=executable_edges)
    artifact = compiled['project']['controllers'][0]['id']
    evidence = dict(artifact_controller=artifact, status='offline_reviewed_draft', project_id=plan['project_id'], controller=controller,
                    compiled=False, deployment_approved=False, provenance=compiled['provenance'],
                    implementations={r['id']: r['implementation_sha256'] for r in rows}, running_permits=permits,
                    **{k: result[k] for k in ('plan_sha256', 'targets_sha256', 'registry_sha256')})
    files[f'{artifact}/reviewed-generation.json'] = gen._json(evidence)
    return files, evidence
