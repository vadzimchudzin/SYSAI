"""Versioned PLC mechanism contracts; deliberately not a code generator."""
from copy import deepcopy
from hashlib import file_digest
import json
from pathlib import Path
import re

HERE = Path(__file__).resolve().parent
ID = {'type': 'string', 'pattern': r'^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$'}
INSTANCE_ID = {'type': 'string', 'pattern': r'^[A-Za-z0-9][A-Za-z0-9_.:\[\]-]{0,255}$'}
TEXT = {'type': 'string', 'minLength': 1}
REV = {'type': 'integer', 'minimum': 1}
HASH = {'type': 'string', 'pattern': '^[a-f0-9]{64}$'}
BOOL = {'type': 'boolean'}


def enum(*values):
    return {'enum': list(values)}


def obj(fields, required=None):
    return {'type': 'object', 'properties': fields, 'required': list(fields) if required is None else required,
            'additionalProperties': False}


def arr(item):
    return {'type': 'array', 'items': item}


KEY = dict(family=ID, variant=ID, revision=REV)
FEATURE = obj(dict(id=ID, value=TEXT))
PLC_TYPE = enum('BOOL', 'INT', 'UINT', 'DINT', 'UDINT', 'REAL', 'TIME')
LEVEL = enum('high', 'low', 'not_applicable', 'unknown')
ROLE = obj(dict(id=ID, direction=enum('input', 'output'), plc_type=PLC_TYPE,
                polarity=LEVEL, meaning=TEXT, fail_state=TEXT, required=BOOL))
RESTART = obj(dict(warm=enum('fresh_start_after_permissives', 'automatic', 'unknown'),
                   cold=enum('fresh_start_after_permissives', 'automatic', 'unknown'),
                   retains_run_request=enum(True, False, None)))
RESET = obj(dict(standing_fault=enum('reject_reset', 'clear_latch', 'unknown'),
                 run_request=enum('no_run_request', 'issue_run_request', 'unknown'),
                 rearm=enum('fresh_start_required', 'resume_previous_run', 'unknown')))
BEHAVIOR = obj(dict(start=arr(TEXT), stop=arr(TEXT), interlocks=arr(TEXT), fault_reset=arr(TEXT),
                    sequence=arr(TEXT), modes=arr(TEXT), override_authority=arr(TEXT),
                    timing=arr(TEXT), restart=RESTART, reset_semantics=RESET),
               ['start', 'stop', 'interlocks', 'fault_reset', 'sequence', 'modes', 'override_authority', 'timing', 'restart'])
DEPENDENCY = obj(dict(id=ID, relationship=TEXT))
EVIDENCE = obj(dict(source_id=ID, sha256=HASH, locator=TEXT, fact=ID, value=TEXT, literal=TEXT))
CONTRACT = obj(dict(**KEY, status=enum('draft', 'observed', 'reviewed'), title=TEXT, unique=BOOL,
                    features=arr(FEATURE), roles=arr(ROLE), behavior=BEHAVIOR, dependencies=arr(DEPENDENCY),
                    evidence=arr(EVIDENCE), reviewer=TEXT, review_reference=TEXT),
               [*KEY, 'status', 'title', 'unique', 'features', 'roles', 'behavior', 'dependencies', 'evidence'])
SCOPE = dict(line_id=ID, cabinet_id=ID, controller_id=ID)
BINDING = obj(dict(**SCOPE, role=ID, device_id=ID, slot={'type': 'integer', 'minimum': 0},
                   channel=ID, direction=enum('input', 'output'), plc_type=PLC_TYPE, polarity=LEVEL))
EDGE = obj(dict(**SCOPE, dependency=ID, instance_id=ID, relationship=TEXT))
SCHEMAS = {
    'search': obj(dict(family=ID, variant=ID, features=arr(FEATURE)), ['family', 'features']),
    'detail': obj(KEY), 'review': obj(KEY),
    'observation': obj(dict(project_id=ID, mechanism_id=INSTANCE_ID)),
    'applicability': obj(dict(**KEY, **SCOPE, instance_id=ID, environment=enum('Machine Expert', 'Haiwell Happy'),
                              language=enum('LD', 'ST'), features=arr(FEATURE), bindings=arr(BINDING),
                              dependencies=arr(EDGE))),
}


def validate(value, schema, path='$'):
    """Validate the small JSON Schema subset used by this module."""
    def fail(reason):
        raise ValueError(f'{path}: {reason}')
    if 'enum' in schema and not any(type(value) is type(v) and value == v for v in schema['enum']):
        fail('unexpected value')
    kind = schema.get('type')
    types = {'object': dict, 'array': list, 'integer': int, 'boolean': bool, 'string': str}
    if kind and type(value) is not types[kind]:
        fail(f'expected {kind}')
    if kind == 'object':
        fields = schema['properties']
        missing, extra = sorted(set(schema['required']) - value.keys()), sorted(set(value) - fields.keys())
        if missing or extra:    # Russian, as the other servers of the hub: the agent sees what to pass
            fail('; '.join(([f"нужны параметры: {', '.join(missing)}"] if missing else [])
                           + ([f"лишние параметры: {', '.join(extra)}"] if extra else [])))
        for key, child in value.items():
            validate(child, fields[key], f'{path}.{key}')
    elif kind == 'array':
        for i, child in enumerate(value):
            validate(child, schema['items'], f'{path}[{i}]')
    elif kind == 'string':
        if not value.strip() or ('pattern' in schema and not re.fullmatch(schema['pattern'], value)):
            fail('invalid string')
    elif kind == 'integer' and value < schema['minimum']:
        fail('below minimum')


def indexed(rows, key):
    result = {}
    for row in rows:
        if row[key] in result:
            raise ValueError(f'duplicate {key}: {row[key]}')
        result[row[key]] = row
    return result


def located_literal(path, locator, literal):
    """Resolve exact text line or JSON pointer, then compare literal bytes as text."""
    try:
        if locator.startswith('line:'):
            index = int(locator.removeprefix('line:'))
            return index > 0 and literal == path.read_text(encoding='utf-8').splitlines()[index - 1]
        if locator.startswith('/'):
            value = json.loads(path.read_text(encoding='utf-8'))
            for part in locator[1:].split('/'):
                part = part.replace('~1', '/').replace('~0', '~')
                if isinstance(value, list):
                    if not re.fullmatch(r'0|[1-9][0-9]*', part):
                        return False
                    value = value[int(part)]
                else:
                    value = value[part]
            return isinstance(value, str) and literal in value.splitlines()
    except (OSError, ValueError, TypeError, KeyError, IndexError):
        return False
    return False


def key(row):
    return tuple(row[name] for name in KEY)


def feature_diff(contract, requested):
    documented = {r['id']: r['value'] for r in contract['features']}
    supplied = {i: r['value'] for i, r in indexed(requested, 'id').items()}
    return {
        'matched': sorted(k for k in documented.keys() & supplied.keys() if documented[k] == supplied[k]),
        'different': [{'id': k, 'documented': documented[k], 'requested': supplied[k]}
                      for k in sorted(documented.keys() & supplied.keys()) if documented[k] != supplied[k]],
        'not_documented': sorted(supplied.keys() - documented.keys()),
        'not_supplied': sorted(documented.keys() - supplied.keys()),
    }


class Catalog:
    def __init__(self, contracts=None, *, source_files=None, inventory=None, scheme_trace=None, behavior_evidence=None,
                 deep_evidence_registry=None, family_library=None, implementation_registry=None,
                 implementation_registry_sha256=None, implementation_project_id=None,
                 implementation_evidence_digests=None, policy_validators=None, running_permit_targets=()):
        """source_files: trusted operator mapping from inventory source ID to local immutable artifact path."""
        if contracts is None:
            bundle = json.loads((HERE / 'catalog.json').read_text(encoding='utf-8'))
            if type(bundle['schema_version']) is not int or bundle['schema_version'] != 1:
                raise ValueError('unknown catalog schema version')
            contracts = bundle['contracts']
        self._contracts = {}
        self._inventory = {}
        if inventory is not None:
            from inventory import load_inventory
            self._inventory = load_inventory(inventory)
            contracts = [*contracts, *(v['contract'] for v in self._inventory.values())]
        if scheme_trace is not None and inventory is None:
            raise ValueError('Scheme trace requires its source inventory')
        if self._inventory:
            from scheme import coverage, load_scheme
            inventory_digest = next(iter(self._inventory.values()))['inventory_content_sha256']
            pin = coverage(inventory_digest)
            trace = load_scheme(scheme_trace, inventory) if scheme_trace is not None else None
            if pin:
                refs = set(pin['inventory_refs'])
                for record in self._inventory.values():
                    if refs.intersection(o['index'] for o in record['source_observations']):
                        record['scheme_coverage'] = {'status': 'snapshot_matches' if trace else 'required_trace_missing',
                                                     'required_pages': deepcopy(pin['pages'])}
                        if trace:
                            record['scheme_trace'] = trace
            else:
                for record in self._inventory.values():
                    if any(o['source_sha256'] == known['native_sha256'] or o['source_name'] == known['native_name']
                           for o in record['source_observations'] for known in coverage()):
                        record['scheme_coverage'] = {'status': 'inventory_revision_unverified'}
        elif scheme_trace is not None:
            raise ValueError('Scheme trace requires matching inventory observations')
        if behavior_evidence is not None:
            if inventory is None:
                raise ValueError('Behavior evidence requires the source inventory')
            from behavior import load_behavior
            behavior = load_behavior(behavior_evidence, inventory)
            linked = [record for record in self._inventory.values() if any(
                o['source_sha256'] == behavior['source_sha256'] and o['family'] == 'noria' and
                o['locator'] == 'POU Noria_class declaration' for o in record['source_observations'])]
            if len(linked) != 1:
                raise ValueError('Behavior evidence requires one matching observed Noria_class record')
            linked[0]['behavior_evidence'] = behavior
        self._source_files = {i: Path(p) for i, p in (source_files or {}).items()}
        self._deep_instances, self._deep_links = {}, {}
        if deep_evidence_registry is not None:
            from deep_evidence import load_deep_registry
            self._deep_instances, self._deep_links, donors = load_deep_registry(deep_evidence_registry, self._inventory)
            contracts = [*contracts, *donors]
        for contract in deepcopy(contracts):
            validate(contract, CONTRACT)
            for section, field in [('roles', 'id'), ('features', 'id'), ('dependencies', 'id')]:
                indexed(contract[section], field)
            if key(contract) in self._contracts:
                raise ValueError('duplicate contract revision')
            self._contracts[key(contract)] = contract

        self._implementations = None
        if any(x is not None for x in (implementation_registry, implementation_registry_sha256, implementation_project_id)):
            from implementation_plan import ImplementationRegistry
            self._implementations = ImplementationRegistry(implementation_registry, implementation_registry_sha256,
                                                             project_id=implementation_project_id, evidence_digests=implementation_evidence_digests,
                                                             policy_validators=policy_validators,
                                                             running_permit_targets=running_permit_targets)

        self._families = None
        if family_library is not None:
            from family_library import FamilyLibrary
            self._families = FamilyLibrary(family_library, self._deep_instances)

    def _observation(self, args):
        observed = self._deep_instances.get((args['project_id'], args['mechanism_id']))
        if observed is None:
            return {'status': 'unknown_instance', 'generation_allowed': False}
        return deepcopy(observed)

    def call(self, operation, args):
        if operation in ('implementation_choices', 'implementation_plan'):
            return self._implementation(operation, args)
        if operation not in SCHEMAS:
            from family_library import FamilyLibrary, SCHEMAS as family_schemas
            validate(args, family_schemas[operation])
            return (self._families or FamilyLibrary(None, {})).call(operation, args)
        validate(args, SCHEMAS[operation])
        return getattr(self, '_' + operation)(args)

    def _implementation(self, operation, args):
        from implementation_plan import ImplementationRegistry, REQUEST

        registry = self._implementations or ImplementationRegistry()
        if operation == 'implementation_choices':
            result = registry.choices(args)
            if result['choices']:
                candidates = []
                for row in result['choices']:
                    if not self._implementation_conflicts(args['contract_pin'], row['style'], row['dependencies']):
                        candidates.append(row)
                result['choices'] = candidates
                if not candidates:
                    result.update(status='blocked', reason='catalog_constraint_conflict')
            return result
        validate(args, REQUEST)
        result = registry.resolve(args['plan'], args['targets'], dependency_adapter=args.get('dependency_adapter'))
        if result['status'] != 'draft_candidate':
            return result
        dependencies = {}
        for edge in args['plan']['dependencies']:
            dependencies.setdefault(edge['source'], []).append(dict(id=edge['requirement'], relationship=edge['relationship']))
        for row in result['instances']:
            for message in self._implementation_conflicts(row['contract_pin'], row['style'], dependencies.get(row['id'], [])):
                result['issues'].append(dict(code='catalog_constraint_conflict', subject=row['id'], message=message))
        if result['issues']:
            result.update(status='blocked', instances=[], dependency_graph=None)
        return result

    def _implementation_conflicts(self, pin, style, dependency_requirements):
        """A reviewed policy never removes constraints in linked source material."""
        conflicts = []
        contract = self._contracts.get(key(pin))
        if contract is not None:
            if self._review(pin)['blockers']:
                conflicts.append('Resolve blocking evidence for the exact mechanism contract.')
            known_dependencies = {d['id']: d['relationship'] for d in contract['dependencies']}
            supplied_dependencies = {d['id']: d['relationship'] for d in dependency_requirements}
            if any(supplied_dependencies.get(k) != v for k, v in known_dependencies.items()):
                conflicts.append('Known mechanism dependency is missing or has different semantics.')
            roles = indexed(style['signals'], 'id')
            for role in contract['roles']:
                signal = roles.get(role['id'])
                if signal is None:
                    mismatch = role['required']
                else:
                    mismatch = (any(signal[k] != role[k] for k in ('direction', 'plc_type')) or
                                role['polarity'] not in ('unknown', signal['polarity']))
                if mismatch:
                    conflicts.append(f'Known mechanism role differs or is missing: {role["id"]}.')
            if feature_diff(contract, style['features'])['different']:
                conflicts.append('Distinguishing features contradict the exact mechanism contract.')
        if self._families and self._families.call('style_review', style).get('blockers'):
            conflicts.append('The reviewed style contradicts the same exact observed style revision.')
        return conflicts

    def _search(self, args):
        indexed(args['features'], 'id')
        variant = args.get('variant')
        candidates = []
        for (family, name, _), row in sorted(self._contracts.items()):
            if family != args['family'] or (variant is not None and name != variant):
                continue
            inventory = self._inventory.get(key(row), {})
            candidates.append({**{k: row[k] for k in KEY}, 'title': row['title'], 'status': row['status'],
                               'comparison': feature_diff(row, args['features']),
                               'source_observation_count': len(inventory.get('source_observations', ()))})
        return {'status': 'candidates_only' if candidates else 'needs_clarification', 'candidates': candidates,
                'selected': None, 'generation_allowed': False,
                'questions': [] if candidates else ['Provide the exact family and variant and its documented behavior.']}

    @staticmethod
    def _unknown():
        return {'status': 'needs_clarification', 'generation_allowed': False,
                'questions': ['What is the exact documented family, variant and revision? No fallback is used.']}

    def _detail(self, args):
        contract = self._contracts.get(key(args))
        if contract is None:
            return self._unknown()
        return {'status': 'found', 'schema_version': 1, 'contract': deepcopy(contract), 'generation_allowed': False,
                **self._observations(args)}

    def _observations(self, args):
        revision = key(args)
        result = {k: deepcopy(v) for k, v in self._inventory.get(revision, {}).items() if k != 'contract'}
        if revision in self._deep_links:
            result['deep_behavior_evidence'] = deepcopy(self._deep_links[revision])
        return result

    def _review(self, args):
        row = self._contracts.get(key(args))
        if row is None:
            return self._unknown()
        blockers, questions, checks = [], [], []
        if row['status'] != 'reviewed' or not row.get('reviewer') or not row.get('review_reference'):
            questions.append('Obtain a human review of this exact revision with a traceable review reference.')
        record = self._inventory.get(key(args), {})
        trace = record.get('scheme_trace')
        if record.get('scheme_coverage', {}).get('status') == 'required_trace_missing':
            blockers.append('Required drawing evidence snapshot is missing; conflicts cannot be excluded.')
        if trace:
            for conflict in trace['validated_stop_name_conflicts']:
                blockers.append(f'Drawing/native conflict, page {conflict["page"]}, {conflict["channel"]}: '
                                f'{conflict["drawing_role"]} vs {conflict["native_variable_name"]}.')
            questions.extend(gap for sheet in trace['traces'] for gap in sheet['gaps'])
        if record.get('scheme_coverage', {}).get('status') == 'inventory_revision_unverified':
            blockers.append('Drawing evidence is not pinned to this inventory revision; conflicts cannot be excluded.')
        claims = {}
        hashes = {}
        for evidence in row['evidence']:
            src = evidence['source_id']
            claims.setdefault(evidence['fact'], set()).add(evidence['value'])
            if src not in hashes:
                try:
                    with self._source_files[src].open('rb') as artifact:
                        hashes[src] = file_digest(artifact, 'sha256').hexdigest()
                except (KeyError, OSError):
                    hashes[src] = None
            current = hashes[src]
            state = ('artifact_unavailable' if current is None else
                     'stale_hash' if current != evidence['sha256'] else
                     'locator_matches' if located_literal(self._source_files[src], evidence['locator'], evidence['literal'])
                     else 'locator_mismatch')
            checks.append({**evidence, 'state': state})
            if state == 'stale_hash':
                blockers.append(f'Stale source hash: {src} at {evidence["locator"]}.')
            elif state == 'locator_mismatch':
                blockers.append(f'Unresolved source locator: {src} at {evidence["locator"]}.')
            elif state == 'artifact_unavailable':
                questions.append(f'Provide the original artifact for {src}.')
        for fact, values in sorted(claims.items()):
            if len(values) > 1:
                blockers.append(f'Conflicting evidence for {fact}.')
        if not checks:
            questions.append('Link reviewed contract claims to exact source hashes and locators; observations alone do not qualify.')
        if not row['features'] or not row['roles']:
            questions.append('Document the distinguishing features and typed signal roles.')
        for role in row['roles']:
            levels = ('low', 'high') if role['plc_type'] == 'BOOL' else ('not_applicable',)
            if role['polarity'] not in levels or role['fail_state'].casefold() in ('unknown', 'tbd'):
                questions.append(f'Document electrical polarity and failure state for {role["id"]}.')
        for name, value in row['behavior'].items():
            if name not in ('restart', 'reset_semantics') and (not value or any(x.casefold() in ('unknown', 'tbd') for x in value)):
                questions.append(f'Document behavior: {name}.')
        restart = row['behavior']['restart']
        if 'automatic' in restart.values() or restart['retains_run_request'] is True:
            blockers.append('Unsafe restart: automatic restart or retained run request is prohibited by this gate.')
        elif 'unknown' in restart.values() or restart['retains_run_request'] is None:
            questions.append('Document warm and cold restart and run-request retention.')
        reset = row['behavior'].get('reset_semantics')
        if reset and ('clear_latch' in reset.values() or 'issue_run_request' in reset.values() or
                      'resume_previous_run' in reset.values()):
            blockers.append('Unsafe reset: a standing fault must prevent clearing, and reset must not issue or resume a run.')
        elif not reset or 'unknown' in reset.values():
            questions.append('Specify reset behavior for standing fault, run request, and fresh start after reset.')
        if row['unique'] and not row['dependencies']:
            questions.append('Document the unique mechanism dependencies and route relationships.')
        return self._result(blockers, questions, contract_status=row['status'], evidence_checks=checks, **self._observations(args))

    @staticmethod
    def _result(blockers, questions, **extra):
        structural_status = 'blocked' if blockers else 'needs_clarification' if questions else 'structural_candidate'
        verification = {
            'trusted_review_record': 'unverified',
            'claim_to_source_coverage': 'unverified',
            'authoritative_dependency_graph': 'unverified',
            'fault_reset_semantics': 'unverified',
        }
        verification_questions = [
            'Provide independently trusted sign-off for this exact contract revision and scope.',
            'Verify that the cited evidence covers the safety-critical contract claims.',
            'Verify target existence, completeness and topology against the authoritative project dependency graph.',
            'Verify standing-fault, reset and fresh-start behavior with reviewed target-specific cases.',
        ]
        return {'status': 'blocked' if blockers else 'needs_clarification', 'structural_status': structural_status,
                'verification': verification, 'review_verified': False, 'structural_questions': sorted(set(questions)),
                'blockers': sorted(set(blockers)), 'questions': sorted(set(questions + verification_questions)),
                'generation_allowed': False, 'human_review_required': True,
                'vendor_compile_required': True, 'physical_verification_required': True, **extra}

    def _applicability(self, args):
        contract = self._contracts.get(key(args))
        if contract is None:
            return self._unknown()
        review = self._review(args)
        blockers, questions = review['blockers'], review['structural_questions']
        if args['environment'] == 'Haiwell Happy' and args['language'] != 'LD':
            blockers.append('Haiwell Happy supports LD only.')
        diff = feature_diff(contract, args['features'])
        blockers.extend(f'Conflicting feature: {x["id"]}.' for x in diff['different'])
        questions.extend(f'Clarify feature: {x}.' for x in diff['not_documented'] + diff['not_supplied'])
        roles = indexed(contract['roles'], 'id')
        seen_roles, channels = set(), set()
        device_slots, slot_devices = {}, {}
        for binding in args['bindings']:
            role_id = binding['role']
            if any(binding[k] != args[k] for k in SCOPE):
                blockers.append(f'Cross-scope binding: {role_id}.')
            address = (binding['slot'], binding['direction'], binding['channel'].casefold())
            device = binding['device_id'].casefold()
            if role_id in seen_roles or address in channels:
                blockers.append(f'Binding alias or duplicate role: {role_id}.')
            if (device_slots.setdefault(device, binding['slot']) != binding['slot'] or
                    slot_devices.setdefault(binding['slot'], device) != device):
                blockers.append(f'Device/slot identity conflict: {role_id}.')
            channels.add(address)
            seen_roles.add(role_id)
            role = roles.get(role_id)
            if role is None:
                questions.append(f'Explain undocumented signal role: {role_id}.')
            else:
                for field in ('direction', 'plc_type', 'polarity'):
                    if field == 'polarity' and 'unknown' in (role[field], binding[field]):
                        questions.append(f'Confirm polarity for {role_id}.')
                    elif role[field] != binding[field]:
                        blockers.append(f'Binding {field} mismatch: {role_id}.')
        questions.extend(f'Bind required role {i} to an exact channel.' for i, role in roles.items()
                         if role['required'] and i not in seen_roles)
        deps = indexed(contract['dependencies'], 'id')
        seen_deps = set()
        for edge in args['dependencies']:
            dep = edge['dependency']
            if dep in seen_deps or edge['instance_id'] == args['instance_id']:
                blockers.append(f'Duplicate or self dependency: {dep}.')
            seen_deps.add(dep)
            if any(edge[k] != args[k] for k in SCOPE):
                blockers.append(f'Cross-scope dependency: {dep}.')
            if dep not in deps:
                questions.append(f'Document extra dependency: {dep}.')
            elif deps[dep]['relationship'] != edge['relationship']:
                blockers.append(f'Dependency relationship mismatch: {dep}.')
        questions.extend(f'Identify required dependency instance and relationship: {i}.' for i in deps.keys() - seen_deps)
        return self._result(blockers, questions, comparison=diff, contract_status=contract['status'],
                            evidence_checks=review['evidence_checks'], adapter_verified=False,
                            **self._observations(args))
