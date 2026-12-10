"""Write-time adapter for exact operator-reviewed mechanism policies.

The binding plan and selected targets must come from the trusted project
adapter. Only runtime scheduling/adapter symbols are specified separately;
never accept caller-provided policy text or a pre-resolved candidate.
"""
from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
import re

import plccontractgen as gen
import plccontractplan as translation
import plcmechanisms as mechanisms


_HAIWELL_CONFIG_ENV = 'SYSAI_PLC_MECHANISM_HAIWELL_NATIVE_CONFIG'
_HAIWELL_ARTIFACT_KIND = 'haiwell_native_ld_draft'
_REVIEW_HASHES = ('plan_sha256', 'targets_sha256', 'registry_sha256')


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise gen.DraftError(f'Duplicate Haiwell native configuration key: {key}')
        result[key] = value
    return result


def _haiwell_config_pin():
    name = os.environ.get(_HAIWELL_CONFIG_ENV)
    digest = os.environ.get(_HAIWELL_CONFIG_ENV + '_SHA256', '')
    if not name or not Path(name).is_absolute() or not re.fullmatch('[a-f0-9]{64}', digest):
        raise gen.DraftError('Reviewed Haiwell LD requires an absolute path and SHA-256 for the operator-pinned native configuration')
    return Path(name), digest


def _haiwell_config(pin, plan, controller, result, schedule):
    """Read an operator-pinned, project-scoped draft binding; no caller config.

    The pinned JSON has schema_version=1 and bindings=[{project_id,
    controller, plan_sha256, targets_sha256, registry_sha256, schedule_sha256,
    cpu, modules, physical_points, offline_ports, scratch_bits}]. The separate
    binding pins the IEC-source-ID-to-X/Y map, not an IEC address conversion.
    schedule_sha256 pins the logical Mode/Restart assignments as well as the
    draft task description; it does not establish actual runtime cadence.
    """
    path, digest = pin
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise gen.DraftError('Cannot read pinned Haiwell native configuration') from exc
    if sha256(raw).hexdigest() != digest:
        raise gen.DraftError('Haiwell native configuration SHA-256 mismatch')
    try:
        data = json.loads(raw, object_pairs_hook=_unique_pairs)
        schedule_sha = mechanisms._hash(schedule)
    except gen.DraftError:
        raise
    except (ValueError, TypeError, OverflowError) as exc:
        raise gen.DraftError('Invalid Haiwell native configuration or schedule JSON') from exc
    gen._object(data, 'schema_version', 'bindings')
    if type(data['schema_version']) is not int or data['schema_version'] != 1:
        raise gen.DraftError('Unsupported Haiwell native configuration schema')
    seen, chosen = set(), None
    for row in gen._sequence(data['bindings']):
        gen._object(row, 'project_id', 'controller', *_REVIEW_HASHES, 'schedule_sha256',
                    'cpu', 'modules', 'physical_points', 'offline_ports', 'scratch_bits')
        key = row['project_id'], row['controller']
        if not all(type(v) is str and v for v in key) or key in seen:
            raise gen.DraftError('Invalid or duplicate Haiwell native configuration scope')
        seen.add(key)
        if key == (plan['project_id'], controller):
            chosen = row
    if chosen is None:
        raise gen.DraftError('No pinned Haiwell native configuration for this exact project and controller')
    for k, expected in {**{k: result[k] for k in _REVIEW_HASHES}, 'schedule_sha256': schedule_sha}.items():
        if chosen[k] != expected or type(expected) is not str or not re.fullmatch('[a-f0-9]{64}', expected):
            raise gen.DraftError(f'Haiwell native configuration does not match reviewed {k}')
    return chosen, digest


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
    haiwell = (target['environment'], target['language']) == mechanisms._REVIEWED_HAIWELL_LD
    request = dict(plan=plan, targets=targets)
    if haiwell:
        config_pin = _haiwell_config_pin()
        if plan['dependencies'] or plan['links'] or plan['resources']:
            raise gen.DraftError('Reviewed Haiwell LD does not execute dependencies, links or resource arbitration')
    else:
        request['dependency_adapter'] = 'running_permit_v1'
    trusted = api if api is not None else mechanisms._api(project_id=plan['project_id'], implementations=True)
    result = trusted[1].call('implementation_plan', request)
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

    def render(project, **native_kwargs):
        nonlocal files
        if haiwell:
            files = renderer(project, **native_kwargs)
        else:
            files = renderer(project, reviewed_running_permits=executable_edges)

    native, native_digest = _haiwell_config(config_pin, plan, controller, result, schedule) if haiwell else (None, None)
    translated = translation._translate(plan, spec, report, reviewed=True, _renderer=render, _native_config=native)
    artifact = translated['project']['controllers'][0]['id']
    evidence = dict(artifact_controller=artifact, status='offline_reviewed_draft', project_id=plan['project_id'], controller=controller,
                    compiled=False, deployment_approved=False, provenance=translated['provenance'],
                    implementations={r['id']: r['implementation_sha256'] for r in rows}, running_permits=permits,
                    **{k: result[k] for k in _REVIEW_HASHES})
    if haiwell:
        evidence.update(artifact_kind=_HAIWELL_ARTIFACT_KIND, engineering_qualified=False, native_binding_sha256=native_digest,
                        schedule_sha256=native['schedule_sha256'], source_hardware_verified=False,
                        native_hardware=dict(cpu=native['cpu'], modules=native['modules']),
                        unresolved=translated['unresolved'])
        path = f'{artifact}/project.json'
        meta = json.loads(files[path])
        meta.update(artifact_kind=_HAIWELL_ARTIFACT_KIND, status='offline_reviewed_draft',
                    compiled=False, engineering_qualified=False, deployment_approved=False)
        files[path] = gen._json(meta)
    files[f'{artifact}/reviewed-generation.json'] = gen._json(evidence)
    return files, evidence



def attach_build_handoff(files, evidence, handoff, target):
    """Separate management identity from the exact approved hardware model string."""
    if handoff['unit'] != evidence['controller']:
        raise gen.DraftError('Reviewed build handoff belongs to another PLC')
    if (target['environment'], target['language']) == mechanisms._REVIEWED_HAIWELL_LD:
        import plcbehavior_evidence
        from plcunits import config_of

        hardware = evidence['native_hardware']
        if handoff['hardware'] != config_of(hardware['cpu'], hardware['modules']):
            raise gen.DraftError('Haiwell native CPU or ordered modules disagree with the approved source hardware')
        # Intake's exact IDE channel and IEC provenance are distinct. A
        # separately approved native map cannot silently override either one.
        try:
            source, source_digest = plcbehavior_evidence._pinned('SYSAI_PLC_PROJECT_EVIDENCE')
        except (plcbehavior_evidence.EvidenceError, UnicodeError) as exc:
            raise gen.DraftError('Cannot verify the pinned Haiwell source point evidence') from exc
        if (type(source) is not dict or source.get('project_id') != evidence['project_id']
                or type(source.get('points')) is not dict):
            raise gen.DraftError('Haiwell native draft requires pinned source point evidence for this exact project')
        for signal in evidence['provenance'][handoff['unit']]['signals'].values():
            if signal['kind'] != 'actual_plan_point':
                continue
            point = signal['point_id']
            expected = dict(unit=handoff['unit'], ide_channel=signal['native_address'],
                            address=signal['source_address'], plc_type=signal['plc_type'], polarity=signal['polarity'])
            if source['points'].get(point) != expected:
                raise gen.DraftError(f'{point}: Haiwell native channel disagrees with the approved source point')
        # This is evidence of configuration agreement only. Do not add the
        # Machine Expert build handoff or rewrite the adapter's hardware.
        evidence.update(source_hardware_verified=True, source_revision=handoff['revision'],
                        source_point_evidence_sha256=source_digest)
        files[f"{evidence['artifact_controller']}/reviewed-generation.json"] = gen._json(evidence)
        return
    if target['environment'] != 'Machine Expert' or target['language'] not in ('ST', 'LD'):
        raise gen.DraftError('Native reviewed I/O mapping is supported for Machine Expert ST/LD only')
    import plcreviewedmeio

    rows, mapping = plcreviewedmeio.mapping(files, evidence, handoff)
    artifact = evidence['artifact_controller']
    path = f'{artifact}/project.json'
    meta = json.loads(files[path])
    meta['controller'] = handoff['hardware']
    meta['reviewed_source'] = dict(unit=handoff['unit'], revision=handoff['revision'],
                                   environment=target['environment'], language=target['language'])
    files[path] = gen._json(meta)
    evidence['native_io_mapping'] = mapping
    files[f'{artifact}/io_map.json'] = gen._json(rows)
    files[f'{artifact}/reviewed-generation.json'] = gen._json(evidence)
    draft_path = f'{artifact}/draft.json'
    draft = json.loads(files[draft_path])
    draft['qualification_gaps'] = [
        'Native channel claims require exact archive readback and commissioning verification'
        if gap == 'No physical channel/polarity mapping' else gap for gap in draft['qualification_gaps']]
    files[draft_path] = gen._json(draft)
