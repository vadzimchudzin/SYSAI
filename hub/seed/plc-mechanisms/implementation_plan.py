"""Shared exact-style resolver for offline PLC engineering drafts.

The registry is an operator trust root, not an MCP/caller argument. Nothing in
this module promotes observed style evidence or approves deployment.
"""
from collections import Counter, defaultdict
from heapq import heappop, heappush
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path

from contracts import ID, KEY, TEXT, HASH, FEATURE, PLC_TYPE, LEVEL, arr, enum, obj, indexed, validate

PIN = obj(KEY)
TARGET = dict(environment=enum('Machine Expert', 'Haiwell Happy'), language=enum('LD', 'ST'))
SCOPE = dict(line=ID, cabinet=ID, controller=ID)
SIGNAL = obj(dict(id=ID, direction=enum('input', 'output'), plc_type=PLC_TYPE, polarity=LEVEL))
POINT = obj(dict(**SIGNAL['properties'], controller=ID, address=TEXT),
            ['id', 'direction', 'plc_type', 'controller', 'address'])
STYLE = obj(dict(**KEY, **TARGET, features=arr(FEATURE), signals=arr(SIGNAL)))
BINDING = obj(dict(role=ID, point=ID, access=enum('read', 'write')))
KIND = enum('route', 'interlock', 'shared_resource')
EDGE = obj(dict(source=ID, requirement=ID, target=ID, kind=KIND, relationship=TEXT,
                link=ID, links=arr(ID)), ['source', 'requirement', 'target', 'kind', 'relationship'])
INSTANCE = obj(dict(id=ID, controller=ID, contract=PIN, style=STYLE, bindings=arr(BINDING),
                    features=arr(FEATURE), naming_profile=TEXT), ['id', 'controller', 'contract', 'bindings'])
PLAN = obj(dict(schema_version=enum(1), project_id=ID, controllers=arr(obj(SCOPE)), points=arr(POINT),
                instances=arr(INSTANCE), dependencies=arr(EDGE),
                links=arr(obj(dict(id=ID, source=ID, target=ID, reference=TEXT))),
                resources=arr(obj(dict(id=ID, members=arr(ID), reference=TEXT)))))
RUNNING_PERMIT = 'running_permit_v1'
REQUEST = obj(dict(plan=PLAN, targets=arr(obj(dict(controller=ID, **TARGET))),
                   dependency_adapter=enum(RUNNING_PERMIT)), ['plan', 'targets'])
CHOICE_REQUEST = obj(dict(project_id=ID, instance=ID, **SCOPE, contract_pin=PIN, **TARGET))
EDGE_EXECUTION = obj(dict(kind=enum(RUNNING_PERMIT), consumer_pin=ID, producer_feedback_role=ID,
                          producer_implementation_sha256=HASH, evidence_sha256=HASH))
REQUIRED_EDGE = obj(dict(id=ID, kind=KIND, relationship=TEXT, target_contract=PIN, target_instance=ID,
                         execution=EDGE_EXECUTION), ['id', 'kind', 'relationship', 'target_contract', 'target_instance'])
PORT = obj(dict(pin=ID, role=ID, assertion=enum('active', 'inactive')), ['pin', 'role'])
RECORD = obj(dict(project_id=ID, instance=ID, **SCOPE, style=STYLE, contract_pin=PIN,
                  review_reference=TEXT, evidence_sha256=HASH, bindings_sha256=HASH, executable={}, ports=arr(PORT),
                  dependencies=arr(REQUIRED_EDGE)))
REGISTRY = obj(dict(schema_version=enum(1), records=arr(RECORD)))
FILE_PIN = obj(dict(path=TEXT, sha256=HASH))
_EVIDENCE_FILES = ('inventory', 'scheme_trace', 'behavior_evidence', 'family_library',
                   'deep_evidence_registry', 'source_map')
PROJECT_RECORD = obj(dict(project_id=ID, implementation_registry=FILE_PIN, review_evidence=arr(FILE_PIN),
                          **{k: FILE_PIN for k in _EVIDENCE_FILES}),
                     ['project_id', 'implementation_registry', 'review_evidence'])
PROJECT_MAP = obj(dict(schema_version=enum(1), projects=arr(PROJECT_RECORD)))
SCHEMA_VERSION = 1
_ST_TARGET = ('Machine Expert', 'ST')
_LD_TARGETS = frozenset({('Machine Expert', 'LD'), ('Haiwell Happy', 'LD')})


def _policy_validators(validators):
    """Capabilities are trusted runtime code, not registry or request data."""
    result = dict(validators or {})
    if any(key not in _LD_TARGETS or not callable(check) for key, check in result.items()):
        raise ValueError('Policy validators must be callable and keyed by an exact LD target')
    return result


def _running_permit_targets(targets, validators):
    extra = frozenset(targets)
    if not extra <= validators.keys():
        raise ValueError('Running-permit support requires a matching exact LD policy validator')
    return extra | {_ST_TARGET}


def policy_family_for(family):
    """Translate only the catalog/runtime noun; never map mechanism variants."""
    return {'noria': 'bucket-elevator'}.get(family, family)


def _json(value):
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('ascii')


def _digest(value):
    return sha256(_json(value)).hexdigest()


def _pairs(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError(f'Duplicate registry field: {key}')
        obj[key] = value
    return obj


def _read_pinned(path, expected_sha256, label):
    if path is None or expected_sha256 is None or not Path(path).is_absolute():
        raise ValueError(f'{label} requires a trusted absolute path and SHA-256')
    validate(expected_sha256, HASH)
    content = Path(path).read_bytes()
    if sha256(content).hexdigest() != expected_sha256:
        raise ValueError(f'{label} SHA-256 mismatch')
    return content


def _target(row):
    return row['environment'], row['language']


def _pin(row):
    return tuple(row[k] for k in KEY)


def _scope_key(row):
    return row['project_id'], row['instance'], *(row[k] for k in SCOPE), _pin(row['contract_pin'])


def _record_key(row):
    return *_scope_key(row), _pin(row['style']), _target(row['style'])


def _pin_to_direction(executable):
    pins = {k: 'input' for k in ('ManualStart', 'AutoStart', 'Reset')}
    if executable['profile'] == 'single_drive_feedback':
        pins['Feedback'] = 'input'
    for group, ids in executable['signals'].items():
        pins.update({f'{group}.{k}': 'input' for k in ids})
    pins['DriveCommand'] = 'output'
    return pins


def _check_case_ids(rows, key):
    result = indexed(rows, key)
    if len({k.lower() for k in result}) != len(result):
        raise ValueError(f'Ambiguous {key} differing only by case')
    return result


class ImplementationRegistry:
    """Load independently reviewed local specifications, pinned by raw-byte SHA-256.

    A record authorizes a precise use of an existing policy as a local draft,
    not reuse as a proven donor. The constructor is intentionally not an MCP
    input. Packaged catalog installations have no authorized records by default.
    ``policy_validators`` is a trusted local mapping from exact LD target to a
    callback that returns None for a supported executable or raises ValueError.
    It must come from the qualified adapter, not the registry or API request.
    ``running_permit_targets`` is a separate opt-in for qualified LD dependency
    execution. Supporting a single policy does not imply running-permit support.
    """

    def __init__(self, path=None, expected_sha256=None, *, project_id=None, evidence_digests=None,
                 policy_validators=None, running_permit_targets=()):
        self._policy_validators = _policy_validators(policy_validators)
        self._running_permit_targets = _running_permit_targets(running_permit_targets, self._policy_validators)
        self._records = {}
        self._choices = defaultdict(list)
        self.project_id = project_id
        self._evidence_digests = None if evidence_digests is None else frozenset(evidence_digests)
        if project_id is not None:
            validate(project_id, ID)
        self.sha256 = None
        if path is None and expected_sha256 is None:
            return
        content = _read_pinned(path, expected_sha256, 'Implementation registry')
        bundle = json.loads(content, object_pairs_hook=_pairs)
        validate(bundle, REGISTRY)
        self.sha256 = expected_sha256
        for row in bundle['records']:
            if project_id is not None and row['project_id'] != project_id:
                raise ValueError('Implementation registry contains a record for another project')
            if evidence_digests is not None and row['evidence_sha256'] not in evidence_digests:
                raise ValueError('Implementation registry cites review evidence not pinned for this project')
            self._load_record(row)

    def _load_record(self, row):
        from executable_contracts import validate_contract

        style, executable = row['style'], row['executable']
        if not validate_contract(executable)['runnable'] or executable['origin']['kind'] != 'specified_policy':
            raise ValueError('Registry requires an existing runnable specified_policy, not a donor candidate')
        target = _target(style)
        if target == _ST_TARGET:
            if any((value or 0) > 4294967295 for key, value in executable['policy'].items() if key.endswith('_ms')):
                raise ValueError('Policy timing exceeds the ST adapter UDINT range')
        else:
            check = self._policy_validators.get(target)
            if check is None:
                raise ValueError('No reviewed policy adapter for this exact environment and language')
            if self.project_id is None or self._evidence_digests is None:
                raise ValueError('Reviewed LD requires project-pinned implementation evidence')
            # Validators reject by raising ValueError; they cannot mutate the
            # exact executable validated against the operator's pinned digest.
            if check(deepcopy(executable)) is not None:
                raise ValueError('LD policy validator must return None on acceptance')
        if style['family'] != row['contract_pin']['family'] or policy_family_for(style['family']) != executable['family']:
            raise ValueError('Registry mechanism, style and policy families disagree')
        features = _check_case_ids(style['features'], 'id')
        if not features or any(v['value'].strip().casefold() in {'unknown', 'tbd', 'unresolved'} for v in features.values()):
            raise ValueError('Registry requires explicit distinguishing features')
        roles = _check_case_ids(style['signals'], 'id')
        ports = _check_case_ids(row['ports'], 'pin')
        _check_case_ids(row['dependencies'], 'id')
        expected = _pin_to_direction(executable)
        if set(ports) != set(expected) and set(ports) != set(expected) | {'FaultLatched'}:
            raise ValueError('Registry ports must cover the policy pins exactly')
        expected['FaultLatched'] = 'output'
        used_roles = set()
        for pin, port in ports.items():
            role = port['role']
            desc = roles.get(role)
            if role in used_roles or desc is None or (desc['direction'], desc['plc_type']) != (expected[pin], 'BOOL'):
                raise ValueError(f'Wrong or reused typed role for policy pin {pin}')
            if desc['polarity'] not in ('high', 'low'):
                raise ValueError(f'Unresolved electrical polarity for role {role}')
            if (expected[pin] == 'input') != ('assertion' in port):
                raise ValueError(f'Input assertion semantics required only for inputs: {pin}')
            used_roles.add(role)
        if used_roles != roles.keys():
            raise ValueError('Every style role must map to a supported executable pin')
        key = _record_key(row)
        if key in self._records:
            raise ValueError('Duplicate project-scoped implementation record')
        record = deepcopy(row)
        self._records[key] = record
        self._choices[_scope_key(record), _target(style)].append(record)

    def choices(self, selection):
        """List project-scoped styles before resolving roles; not an approval."""
        validate(selection, CHOICE_REQUEST)
        if self.project_id is not None and selection['project_id'] != self.project_id:
            return dict(status='blocked', reason='project_scope_mismatch', choices=[], generation_allowed=False)
        if _target(selection) != _ST_TARGET and _target(selection) not in self._policy_validators:
            reason = ('unsupported_language' if _target(selection) == ('Haiwell Happy', 'ST')
                      else 'unsupported_target_adapter')
            return dict(status='blocked', reason=reason, choices=[], generation_allowed=False)
        records = self._choices.get((_scope_key(selection), _target(selection)), [])
        choices = [dict(style=deepcopy(row['style']), dependencies=deepcopy(row['dependencies']),
                        implementation_sha256=_digest(row))
                   for row in sorted(records, key=lambda record: _pin(record['style']))]
        result = dict(status='choices_available' if choices else 'needs_clarification',
                      choices=choices, generation_allowed=False, registry_sha256=self.sha256)
        if not choices:
            result['reason'] = 'implementation_unresolved' if self.sha256 else 'implementation_registry_unavailable'
        return result

    def resolve(self, plan, targets, *, dependency_adapter=None):
        """Resolve all selected instances or return no rows. Call again at draft write."""
        request = dict(plan=plan, targets=targets)
        if dependency_adapter is not None:
            request['dependency_adapter'] = dependency_adapter
        validate(request, REQUEST)
        issues = []

        def issue(code, subject, message):
            issues.append(dict(code=code, subject=subject, message=message))

        def result(rows=(), dependency_graph=None):
            return dict(schema_version=SCHEMA_VERSION, project_id=plan['project_id'],
                        plan_sha256=_digest(plan), targets_sha256=_digest(targets), registry_sha256=self.sha256,
                        status='blocked' if issues else 'draft_candidate', issues=issues,
                        instances=list(rows) if not issues else [],
                        dependency_graph=dependency_graph if not issues else None, generation_allowed=False,
                        engineering_qualified=False, deployment_approved=False,
                        human_review_required=True, vendor_compile_required=True,
                        physical_verification_required=True, donor_equivalence='not_established')

        if self.project_id is not None and plan['project_id'] != self.project_id:
            issue('project_scope_mismatch', plan['project_id'], 'This registry was provisioned for another project.')
            return result()

        try:
            controllers = _check_case_ids(plan['controllers'], 'controller')
            points = _check_case_ids(plan['points'], 'id')
            instances = _check_case_ids(plan['instances'], 'id')
            targets = _check_case_ids(targets, 'controller')
        except ValueError as exc:
            issue('ambiguous_identity', plan['project_id'], str(exc))
            return result()
        if not instances or not controllers:
            issue('empty_plan', plan['project_id'], 'A project must contain controller and mechanism rows.')
        if targets.keys() != controllers.keys():
            issue('target_scope', plan['project_id'], 'Choose an exact environment/language for every controller.')
        for cid, target in targets.items():
            env, lang = _target(target)
            if (env, lang) == ('Haiwell Happy', 'ST'):
                issue('unsupported_language', cid, 'Haiwell Happy supports LD only.')
            elif (env, lang) != _ST_TARGET and (env, lang) not in self._policy_validators:
                issue('unsupported_target_adapter', cid, 'No executable adapter for this environment/language.')
        for pid, point in points.items():
            if point['controller'] not in controllers:
                issue('unknown_point_owner', pid, 'Point does not belong to an exact controller in the plan.')
        if self.sha256 is None:
            issue('implementation_registry_unavailable', plan['project_id'], 'Provision a trusted reviewed implementation registry.')
        rows, records = [], {}
        writers = set()
        addresses = defaultdict(list)
        for point in points.values():
            addresses[point['controller'], point['address'].strip().casefold()].append(point['id'])
        for iid, inst in instances.items():
            start = len(issues)
            cid = inst['controller']
            style = inst.get('style')
            if cid not in controllers or cid not in targets:
                issue('unresolved_owner', iid, 'Mechanism needs an exact controller and target.')
                continue
            if style is None:
                issue('unresolved_style', iid, 'Select the exact family, variant and style revision.')
                continue
            if _target(style) != _target(targets[cid]):
                issue('style_target_mismatch', iid, 'Selected style disagrees with the owning controller target.')
                continue
            query = dict(project_id=plan['project_id'], instance=iid, **controllers[cid],
                         contract_pin=inst['contract'], style=style)
            row = self._records.get(_record_key(query))
            if row is None:
                issue('implementation_unresolved', iid, 'No implementation for the exact mechanism, style, revision and scope.')
                continue
            records[iid] = row
            try:
                style_features = _check_case_ids(style['features'], 'id')
                style_signals = _check_case_ids(style['signals'], 'id')
                bindings = _check_case_ids(inst['bindings'], 'role')
                instance_features = _check_case_ids(inst.get('features', []), 'id')
            except ValueError as exc:
                issue('ambiguous_style_binding', iid, str(exc))
                continue
            if (style_features != indexed(row['style']['features'], 'id') or
                    any(style_features.get(k) != v for k, v in instance_features.items())):
                issue('style_feature_mismatch', iid, 'Project features differ from the exact reviewed style.')
            roles = indexed(row['style']['signals'], 'id')
            if style_signals != roles or bindings.keys() != roles.keys():
                issue('style_roles_mismatch', iid, 'Selected style and bindings must cover exactly all reviewed roles.')
            physical, pinned = {}, {}
            for role, signal in roles.items():
                binding = bindings.get(role)
                point = points.get(binding['point']) if binding else None
                if point is None or point['controller'] != cid:
                    issue('unresolved_local_role', iid, f'{role}: requires an exact local point.')
                    continue
                attrs = ('direction', 'plc_type', 'polarity')
                if any(point.get(k) != signal[k] for k in attrs) or binding['access'] != (
                        'read' if signal['direction'] == 'input' else 'write'):
                    issue('role_type_or_polarity_mismatch', iid, f'{role}: wrong direction, type, polarity or access.')
                addr = cid, point['address'].strip().casefold()
                if len(addresses[addr]) > 1:
                    issue('ambiguous_point_address', iid, f'{role}: multiple point IDs use the same address.')
                if point['id'] in physical.values():
                    issue('aliased_role_point', iid, f'{role}: role reuses another role’s point.')
                physical[role] = point['id']
                pinned[role] = dict(binding=binding, point=point)
                if binding['access'] == 'write':
                    if addr in writers:
                        issue('duplicate_output_writer', iid, f'{role}: output already has a writer.')
                    writers.add(addr)
            if len(pinned) == len(roles) and _digest(pinned) != row['bindings_sha256']:
                issue('binding_revision_mismatch', iid, 'Bound point identities or metadata changed since implementation review.')
            if len(issues) == start:
                rows.append(self._project_row(iid, row, physical))
        dependency_graph = self._dependencies(plan, instances, records, dependency_adapter, issue)
        return result(rows, dependency_graph)

    @staticmethod
    def _project_row(iid, row, points):
        executable = deepcopy(row['executable'])
        inputs = {k: {} for k in executable['signals']}
        results, source_semantics, binding_semantics = {}, {}, []
        role_types = indexed(row['style']['signals'], 'id')
        for item in row['ports']:
            pin, role = item['pin'], item['role']
            ref = dict(role=role)
            if 'assertion' in item:
                source_semantics[points[role]] = dict(kind='electrical_level',
                                                      active_when='active_' + role_types[role]['polarity'])
                binding_semantics.append(dict(instance=iid, role=role, assertion=item['assertion']))
            group, sep, name = pin.partition('.')
            if sep:
                inputs[group][name] = ref
            elif pin in ('DriveCommand', 'FaultLatched'):
                results[pin] = ref
            else:
                inputs[pin] = ref
        return dict(id=iid, scope={k: row[k] for k in SCOPE}, style=deepcopy(row['style']),
                    contract_pin=deepcopy(row['contract_pin']), implementation_sha256=_digest(row),
                    contract=executable, inputs=inputs, results=results, role_points=dict(points),
                    source_semantics=source_semantics, binding_semantics=binding_semantics)

    def _dependencies(self, plan, instances, records, adapter, issue):
        graph = defaultdict(list)
        indegree = Counter({iid: 0 for iid in instances})
        seen, consumer_pins, resolved = set(), set(), []
        requirements = {iid: indexed(row['dependencies'], 'id') for iid, row in records.items()}
        for edge in plan['dependencies']:
            source, target, requirement = (edge[k] for k in ('source', 'target', 'requirement'))
            key = source, requirement
            if key in seen:
                issue('duplicate_dependency', source, f'{requirement}: dependency is specified more than once.')
            seen.add(key)
            expected = requirements.get(source, {}).get(requirement)
            if expected is None:
                issue('undeclared_dependency', source, f'{requirement}: not declared on the selected implementation.')
            if source not in instances or target not in instances or source == target:
                issue('invalid_dependency_endpoint', source, f'{requirement}: needs two distinct exact mechanism IDs.')
                continue
            if instances[source]['controller'] != instances[target]['controller'] or edge.get('link') or edge.get('links'):
                issue('nonlocal_dependency', source, f'{requirement}: this adapter supports local dependencies only.')
            if expected and (any(expected[k] != edge[k] for k in ('kind', 'relationship')) or
                             expected['target_contract'] != instances[target]['contract'] or expected['target_instance'] != target):
                issue('dependency_mismatch', source, f'{requirement}: wrong relationship or endpoint contract.')
            if edge['kind'] == 'route':
                graph[target].append(source)
                indegree[source] += 1
            if adapter == RUNNING_PERMIT and expected is not None:
                if _target(records[source]['style']) not in self._running_permit_targets:
                    issue('dependency_execution_unsupported', source,
                          f'{requirement}: this target has no reviewed running-permit implementation.')
                    continue
                execution = expected.get('execution')
                if edge['kind'] != 'route' or execution is None:
                    issue('dependency_execution_unsupported', source, f'{requirement}: no reviewed running permit.')
                    continue
                producer = records.get(target)
                consumer = records[source]
                feedback = next((p for p in producer['ports'] if p['pin'] == 'Feedback'), None) if producer else None
                pin = execution['consumer_pin']
                permit_names = {'permits.' + p for p in consumer['executable']['signals']['permits']}
                permit = next((p for p in consumer['ports'] if p['pin'] == pin), None)
                if (self.project_id is None or self._evidence_digests is None or
                        execution['evidence_sha256'] not in self._evidence_digests):
                    issue('dependency_evidence_unverified', source, f'{requirement}: project-pinned execution evidence required.')
                elif (not producer or not feedback or
                      execution['producer_feedback_role'] != feedback['role'] or
                      execution['producer_implementation_sha256'] != _digest(producer)):
                    issue('dependency_producer_mismatch', source, f'{requirement}: exact producer policy and feedback required.')
                elif pin not in permit_names or permit is None or (source, pin) in consumer_pins:
                    issue('dependency_consumer_mismatch', source, f'{requirement}: needs a unique reviewed consumer permit.')
                else:
                    consumer_pins.add((source, pin))
                    resolved.append(dict(kind=RUNNING_PERMIT, controller=instances[source]['controller'],
                                         requirement=requirement, relationship=edge['relationship'],
                                         consumer=source, consumer_pin=pin, consumer_role=permit['role'],
                                         producer=target, producer_result='DriveCommand', producer_feedback_pin='Feedback',
                                         producer_feedback_role=feedback['role'],
                                         producer_implementation_sha256=execution['producer_implementation_sha256'],
                                         evidence_sha256=execution['evidence_sha256']))
        for source, needed in requirements.items():
            for rid in needed:
                if (source, rid) not in seen:
                    issue('missing_dependency', source, f'{rid}: required dependency not bound.')
        ready = sorted(iid for iid, degree in indegree.items() if degree == 0)
        schedule = []
        while ready:
            node = heappop(ready)
            schedule.append(node)
            for nxt in graph[node]:
                indegree[nxt] -= 1
                if indegree[nxt] == 0:
                    heappush(ready, nxt)
        if len(schedule) != len(indegree):
            issue('route_cycle', plan['project_id'], 'The route dependency graph contains a cycle.')
        if plan['links'] or plan['resources'] or (plan['dependencies'] and adapter != RUNNING_PERMIT):
            issue('dependency_execution_unsupported', plan['project_id'],
                  'Execution requires the running-permit adapter; links and resource arbitration are unsupported.')
        if adapter == RUNNING_PERMIT and resolved:
            schedules = defaultdict(list)
            for iid in schedule:
                schedules[instances[iid]['controller']].append(iid)
            return dict(adapter=RUNNING_PERMIT,
                        edges=sorted(resolved, key=lambda e: (e['controller'], e['consumer'], e['requirement'])),
                        schedules=dict(sorted(schedules.items())))
        return None


class ProjectImplementationCatalogs:
    """Operator-only exact project -> evidence/implementation mapping.

    Do not derive the project ID from a path, cabinet caption or config ID.
    Callers supply the authoritative persisted project ID from server state.
    """

    def __init__(self, path, expected_sha256, *, policy_validators=None, running_permit_targets=()):
        self._policy_validators = _policy_validators(policy_validators)
        self._running_permit_targets = _running_permit_targets(running_permit_targets, self._policy_validators) - {_ST_TARGET}
        content = _read_pinned(path, expected_sha256, 'Project implementation map')
        bundle = json.loads(content, object_pairs_hook=_pairs)
        validate(bundle, PROJECT_MAP)
        self._projects = _check_case_ids(bundle['projects'], 'project_id')
        for row in self._projects.values():
            files = [row[key] for key in set(row) - {'project_id', 'review_evidence'}] + row['review_evidence']
            if any(not Path(entry['path']).is_absolute() for entry in files):
                raise ValueError('Project map requires absolute evidence paths')

    def open(self, project_id):
        """Load only the exact project's pinned artifacts. Never fall back."""
        from contracts import Catalog

        validate(project_id, ID)
        row = self._projects.get(project_id)
        if row is None:
            return None
        modules = {}
        for key in _EVIDENCE_FILES:
            if key not in row:
                continue
            path, digest = row[key]['path'], row[key]['sha256']
            content = _read_pinned(path, digest, f'Project {key}')
            if key == 'source_map':
                source_files = json.loads(content, object_pairs_hook=_pairs)
                if not isinstance(source_files, dict) or any(not isinstance(v, str) or not Path(v).is_absolute()
                                                             for v in source_files.values()):
                    raise ValueError('Project source map requires absolute artifact paths')
                modules['source_files'] = source_files
            else:
                # Existing Catalog loaders verify native evidence hashes and
                # citations. Trust root and provisioned paths are operator-owned.
                modules[key] = path
        evidence_digests = set()
        for entry in row['review_evidence']:
            path, digest = entry['path'], entry['sha256']
            _read_pinned(path, digest, 'Implementation review evidence')
            evidence_digests.add(digest)
        registry = row['implementation_registry']
        return Catalog(**modules, implementation_registry=registry['path'],
                       implementation_registry_sha256=registry['sha256'], implementation_project_id=project_id,
                       implementation_evidence_digests=evidence_digests,
                       policy_validators=self._policy_validators,
                       running_permit_targets=self._running_permit_targets)
