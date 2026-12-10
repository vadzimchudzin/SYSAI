"""Review-only PLC binding plans. No generator, compiler or controller access.

The PLC-kit MCP exposes project-wide review as `plc_mechanism_plan_review`.
The sibling catalog reserves `plc_mechanism_review` for one exact contract.

The co-installed sibling `plc-mechanisms` is trusted package code, not a path
provided by a tool caller. If unavailable, opted-in checks fail closed.

Operator environment: SYSAI_PLC_MECHANISM_PROJECT_ID selects the project;
SYSAI_PLC_MECHANISM_INVENTORY, SYSAI_PLC_MECHANISM_SCHEME_TRACE and optional
SYSAI_PLC_MECHANISM_SOURCE_MAP and SYSAI_PLC_MECHANISM_BEHAVIOR_EVIDENCE
are absolute paths. Behavior observations are never approval. The map is a JSON object
from source IDs to absolute artifact paths. Keep these files immutable during
review. Optional style evidence uses SYSAI_PLC_FAMILY_LIBRARY and
SYSAI_PLC_DEEP_EVIDENCE_REGISTRY for the same configured project. Tool arguments cannot select or override the trusted paths.
"""
import builtins
from collections import Counter, defaultdict, deque
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
import json
import os
from pathlib import Path
import re
import tempfile


class BindingError(ValueError):
    pass


ID = {'type': 'string', 'pattern': r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}'}
TEXT = {'type': 'string'}


def obj(required, **optional):
    return {'type': 'object', 'properties': {**required, **optional},
            'required': list(required), 'additionalProperties': False}


def arr(item):
    return {'type': 'array', 'items': item}


def enum(*values):
    return {'enum': list(values)}


PIN = obj(dict(family=ID, variant=ID, revision={'type': 'integer', 'minimum': 1}))
STYLE_SIGNAL = obj(dict(id=ID, direction=enum('input', 'output'),
                        plc_type=enum('BOOL', 'INT', 'UINT', 'DINT', 'UDINT', 'REAL', 'TIME'),
                        polarity=enum('high', 'low', 'not_applicable', 'unknown')))
STYLE = obj(dict(**PIN['properties'], environment=enum('Machine Expert', 'Haiwell Happy'),
                 language=enum('LD', 'ST'), features=arr(obj(dict(id=ID, value=TEXT)))),
            signals=arr(STYLE_SIGNAL))
SCOPE = dict(line=ID, cabinet=ID, controller=ID)
PLAN = obj(dict(schema_version=enum(1), project_id=ID,
                controllers=arr(obj(SCOPE)),
                points=arr(obj(dict(id=ID, controller=ID, address=TEXT,
                                    direction=enum('input', 'output'),
                                    plc_type=enum('BOOL', 'INT', 'UINT', 'DINT', 'UDINT', 'REAL', 'TIME')),
                               polarity=enum('high', 'low', 'not_applicable', 'unknown'))),
                instances=arr(obj(dict(id=ID, controller=ID, contract=PIN,
                                       bindings=arr(obj(dict(role=ID, point=ID, access=enum('read', 'write'))))),
                                  style=STYLE, naming_profile=TEXT, features=arr(obj(dict(id=ID, value=TEXT))))),
                links=arr(obj(dict(id=ID, source=ID, target=ID, reference=TEXT))),
                dependencies=arr(obj(dict(source=ID, requirement=ID, target=ID,
                                          kind=enum('route', 'interlock', 'shared_resource'), relationship=TEXT), link=ID, links=arr(ID))),
                resources=arr(obj(dict(id=ID, members=arr(ID), reference=TEXT)))))


_REVIEWED_ST = ('Machine Expert', 'ST')
_REVIEWED_ME_LD = ('Machine Expert', 'LD')
_REVIEWED_HAIWELL_LD = ('Haiwell Happy', 'LD')


def _installed_reviewed_adapter(filename, module_name):
    """Load only an adapter installed alongside this PLC kit, if present."""
    path = Path(__file__).resolve().with_name(filename)
    if not path.is_file():
        return None
    spec = spec_from_file_location(module_name, path)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _reviewed_me_ld():
    return _installed_reviewed_adapter('plcreviewedmeld.py', '_sysai_plc_reviewed_me_ld')


def _reviewed_haiwell_ld():
    return _installed_reviewed_adapter('plcreviewedhaiwell.py', '_sysai_plc_reviewed_haiwell_ld')


def _reviewed_renderer(environment, language):
    """Resolve the exact reviewed target without any fallback or language alias."""
    import plccontractgen as gen

    target = (environment, language)
    if target == _REVIEWED_ST:
        return gen.render
    if target == _REVIEWED_ME_LD:
        adapter = _reviewed_me_ld()
        if adapter is not None:
            return adapter.render
    if target == _REVIEWED_HAIWELL_LD:
        adapter = _reviewed_haiwell_ld()
        if adapter is not None:
            return adapter.render
    detail = ' (LD is unsupported without an exact installed adapter)' if language == 'LD' else ''
    raise gen.DraftError(f'No reviewed renderer for exact target {environment!r}/{language!r}{detail}')


def _api(*, project_id=None, styles=False, implementations=False):
    sibling = Path(__file__).resolve().parent.parent / 'plc-mechanisms'
    if not (sibling / 'contracts.py').is_file() or not (sibling / 'catalog.json').is_file():
        raise BindingError('Install the trusted plc-mechanisms bundle alongside plc-kit; no fallback contract is used.')
    modules = {}

    def load(name):
        if name not in modules:
            spec = spec_from_file_location(f'_sysai_plc_mechanism_{name}', sibling / f'{name}.py')
            module = module_from_spec(spec)
            module.__dict__['__builtins__'] = {**vars(builtins), '__import__': sibling_import}
            spec.loader.exec_module(module)
            modules[name] = module
        return modules[name]

    def sibling_import(name, globals=None, locals=None, fromlist=(), level=0):
        # Upstream standalone modules use absolute imports. Resolve just their
        # local dependencies without mutating sys.path or sys.modules.
        if not level and name in {'contracts', 'inventory', 'scheme', 'behavior', 'deep_evidence', 'family_library',
                                  'implementation_plan', 'executable_contracts'}:
            return load(name)
        return builtins.__import__(name, globals, locals, fromlist, level)

    try:
        module = load('contracts')
        env = 'SYSAI_PLC_MECHANISM_'
        if implementations:
            map_path = os.environ.get(env + 'IMPLEMENTATION_MAP')
            digest = os.environ.get(env + 'IMPLEMENTATION_MAP_SHA256')
            if not project_id or not map_path or not Path(map_path).is_absolute() or not digest:
                raise BindingError('Reviewed generation requires a trusted project ID and pinned implementation map.')
            me_ld, haiwell_ld = _reviewed_me_ld(), _reviewed_haiwell_ld()
            validators = {}
            if me_ld is not None:
                validators[_REVIEWED_ME_LD] = me_ld.validate_policy
            if haiwell_ld is not None:
                validators[_REVIEWED_HAIWELL_LD] = haiwell_ld.validate_policy
            catalog = load('implementation_plan').ProjectImplementationCatalogs(
                map_path, digest, policy_validators=validators,
                running_permit_targets=() if me_ld is None else (_REVIEWED_ME_LD,)).open(project_id)
            if catalog is None:
                raise BindingError('No operator implementation configuration for this project identity.')
            return module, catalog
        configured_project = os.environ.get(env + 'PROJECT_ID')
        paths = {name: os.environ.get(env + name.upper())
                 for name in ('inventory', 'scheme_trace', 'source_map', 'behavior_evidence')}
        if project_id is None or not configured_project or configured_project != project_id:
            return module, module.Catalog()
        if styles:
            paths.update({key: os.environ.get('SYSAI_PLC_' + key.upper())
                          for key in ('family_library', 'deep_evidence_registry')})
        if any(path is not None and not Path(path).is_absolute() for path in paths.values()):
            raise ValueError('Evidence paths must be absolute')
        sources = json.loads(Path(paths['source_map']).read_bytes()) if paths['source_map'] else {}
        if not isinstance(sources, dict) or any(not isinstance(p, str) or not Path(p).is_absolute()
                                                for p in sources.values()):
            raise ValueError('Expected source IDs mapped to absolute artifact paths')
        kwargs = {k: Path(path) for k, path in paths.items() if k != 'source_map' and path}
        return module, module.Catalog(source_files=sources, **kwargs)
    except BindingError:
        raise
    except (OSError, ImportError, ValueError, TypeError, KeyError, AttributeError) as exc:
        raise BindingError('Cannot load the local plc-mechanisms bundle or operator-provisioned evidence.') from exc


def project_implementation_catalog(project_id):
    """Open the operator-pinned catalog for an authoritative project identity."""
    return _api(project_id=project_id, implementations=True)[1]


def _json(data):
    return json.dumps(data, ensure_ascii=True, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('ascii')


def _hash(data):
    return sha256(_json(data)).hexdigest()


def _address(value):
    """Explicit IEC direct address subset. X indices are byte-based in this plan,
    never a claim that the target vendor uses this numbering convention.
    """
    m = re.fullmatch(r'%([IQ])([XBWD])([0-9]{1,9})(?:\.([0-7]))?', value.strip().upper())
    if not m:
        return None
    area, width, byte, bit = m.groups()
    if (width == 'X') != (bit is not None):
        return None
    size = {'X': 1, 'B': 8, 'W': 16, 'D': 32}[width]
    start = int(byte) * (8 if width == 'X' else size) + int(bit or 0)
    return area, range(start, start + size)


def review(plan, *, api=None, generation_controller=None):
    project_id = plan.get('project_id') if isinstance(plan, dict) else None
    module, catalog = _api(project_id=project_id) if api is None else api
    try:
        module.validate(plan, PLAN)
    except ValueError as exc:
        raise BindingError(str(exc)) from exc
    style_catalog, style_error = catalog, False
    if api is None and any('style' in row for row in plan['instances']):
        try:
            _, style_catalog = _api(project_id=project_id, styles=True)
        except BindingError:
            style_error = True
    issues, details, cache = [], [], {}

    def issue(code, subject, message, level='error'):
        issues.append(dict(code=code, subject=subject, message=message, level=level))

    def index(rows, kind):
        result = {}
        for row in rows:
            key = row['controller' if kind == 'controller' else 'id'].lower()
            if key in result:
                issue('duplicate_id', key, f'Duplicate {kind} ID (case insensitive).')
            else:
                result[key] = row
        return result

    for section in ('controllers', 'instances'):
        if not plan[section]:
            issue('empty_scope', section, 'Document the complete project scope.')
    controllers = index(plan['controllers'], 'controller')
    points = index(plan['points'], 'point')
    instances = index(plan['instances'], 'instance')
    links = index(plan['links'], 'link')
    resources = index(plan['resources'], 'resource')
    physical = {}
    identities = []
    for key, row in points.items():
        controller = row['controller'].lower()
        scope = controllers.get(controller)
        if not scope:
            issue('dangling_controller', key, row['controller'])
        addr = _address(row['address'])
        if not addr:
            issue('invalid_address', key, 'Use explicit IEC direct addressing with byte-numbered X addresses.')
            continue
        area, bits = addr
        if area != ('I' if row['direction'] == 'input' else 'Q'):
            issue('address_direction', key, 'Address area disagrees with signal direction.')
        expected_size = {'BOOL': 1, 'INT': 16, 'UINT': 16}.get(row['plc_type'], 32)
        if expected_size != len(bits):
            issue('address_width', key, 'Address width disagrees with PLC type.')
        overlaps = set()
        for bit in bits:
            occupied = physical.setdefault((controller, area, bit), key)
            if occupied != key:
                overlaps.add(occupied)
        for other in sorted(overlaps):
            issue('duplicate_address', key, f'Address overlaps {other} on controller {controller}.')
        if scope:
            identities.append(dict(point=key, **{k: scope[k].lower() for k in SCOPE}, area=area,
                                   bit_offset=bits.start, bit_width=len(bits), plc_type=row['plc_type'],
                                   direction=row['direction']))

    writers, requirements = {}, {}
    for key, row in instances.items():
        controller = row['controller'].lower()
        if controller not in controllers:
            issue('dangling_controller', key, row['controller'])
        pin = row['contract']
        version = tuple(pin[k] for k in ('family', 'variant', 'revision'))
        if version not in cache:
            detail = catalog.call('detail', pin)
            cache[version] = detail, catalog.call('review', pin)
        detail, result = cache[version]
        contract = detail.get('contract')
        behavior = detail.get('behavior_evidence') or {}
        trace = result.get('scheme_trace') or {}
        trace_hash = trace.get('scheme_trace_sha256')
        inventory_hash = trace.get('inventory_sha256')
        if not trace_hash or not inventory_hash:
            issue('project_evidence_unverified', key, 'Provision matching inventory and drawing evidence for this exact contract revision; project review is blocked.')
        details.append(dict(instance=key, pin=pin, naming_profile=row.get('naming_profile'),
                            contract_sha256=_hash(contract) if contract else None,
                            behavior_evidence_sha256=behavior.get('behavior_evidence_sha256'),
                            behavior_evidence_status=behavior.get('status'),
                            scheme_trace_sha256=trace_hash, inventory_sha256=inventory_hash,
                            project_evidence='trace_loaded' if trace_hash and inventory_hash else 'unverified',
                            review_status=result.get('structural_status', result['status'])))
        requirements[key] = {d['id']: d['relationship'] for d in contract['dependencies']} if contract else {}
        if not contract or contract['unique']:
            issue('instance_evidence', key, 'Provide instance-specific behavior, I/O, route and dependency evidence; do not substitute another variant.', 'question')
        for message in result.get('blockers', []):
            issue('contract_blocker', key, message)
        for message in result.get('questions', []):
            issue('contract_question', key, message, 'question')
        features = row.get('features', [])
        if len({f['id'] for f in features}) != len(features):
            issue('duplicate_feature', key, 'Each documented feature must appear once.')
        elif contract:
            comparison = module.feature_diff(contract, features)
            for item in comparison['different']:
                issue('feature_mismatch', key, item['id'])
            for feature in comparison['not_documented'] + comparison['not_supplied']:
                issue('feature_evidence', key, f'Clarify feature: {feature}.', 'question')
        roles = {role['id']: role for role in contract['roles']} if contract else {}
        seen = set()
        for binding in row['bindings']:
            role_id, point_id, access = binding['role'], binding['point'].lower(), binding['access']
            if role_id in seen:
                issue('duplicate_binding', key, role_id)
            seen.add(role_id)
            role, point = roles.get(role_id), points.get(point_id)
            if not role:
                issue('undeclared_role', key, role_id)
            if not point:
                issue('dangling_point', key, point_id)
                continue
            if point['controller'].lower() != controller:
                issue('remote_io_binding', key, 'Bind local I/O only; represent remote dependencies with explicit links.')
            if role and (role['direction'], role['plc_type']) != (point['direction'], point['plc_type']):
                issue('role_type_direction', key, role_id)
            polarity = point.get('polarity', 'unknown')
            if role and 'unknown' in (role['polarity'], polarity):
                issue('polarity_evidence', key, f'Confirm electrical polarity for {role_id}.', 'question')
            elif role and role['polarity'] != polarity:
                issue('role_polarity', key, role_id)
            if access != ('read' if point['direction'] == 'input' else 'write'):
                issue('invalid_access', key, f'{access} is incompatible with {point_id}.')
            if access == 'write':
                if point_id in writers:
                    issue('multiple_writers', key, f'{point_id} already written by {writers[point_id]}.')
                else:
                    writers[point_id] = key
        if 'style' in row:
            selection = row['style']
            inputs = {k: v for k, v in selection.items() if k != 'signals'}
            bound = defaultdict(list)
            for b in row['bindings']:
                bound[b['role']].append(points.get(b['point'].lower()))
            signals = {}
            for role_id, candidates in bound.items():
                if len(candidates) != 1 or candidates[0] is None:
                    issue('style_binding_unresolved', key, f'Cannot resolve a unique point for {role_id}.')
                    continue
                point = candidates[0]
                signals[role_id] = dict(id=role_id, direction=point['direction'], plc_type=point['plc_type'],
                                        polarity=point.get('polarity', 'unknown'))
            claimed = set()
            for signal in selection.get('signals', []):
                role_id = signal['id']
                if role_id in claimed or signals.get(role_id) != signal:
                    issue('style_signal_mismatch', key, f'{role_id}: selection disagrees with actual plan binding.')
                claimed.add(role_id)
            style_result = None
            try:
                if not style_error:
                    style_result = style_catalog.call('style_review', {**inputs, 'signals': list(signals.values())})
            except (ValueError, KeyError):
                issue('style_invalid_request', key, 'Cannot review the exact style with these inputs.')
            if not style_result or not style_result.get('style'):
                issue('style_unverified', key, 'Provision project-scoped evidence for this exact style revision.')
            for message in (style_result or {}).get('blockers', []):
                issue('style_blocker', key, message)
            for message in (style_result or {}).get('questions', []):
                issue('style_question', key, message, 'question')
            details[-1]['style_review'] = {**(style_result or {'status': 'blocked'}), 'generation_allowed': False}
        for role_id in sorted(roles.keys() - seen):
            if roles[role_id]['required']:
                issue('missing_role', key, role_id)

    for link_id, link in links.items():
        if any(link[k].lower() not in controllers for k in ('source', 'target')):
            issue('dangling_link', link_id, 'Link endpoints must be declared controllers.')

    memberships = {}
    for resource_id, resource in resources.items():
        members = [m.lower() for m in resource['members']]
        memberships[resource_id] = set(members)
        if len(members) != len(set(members)):
            issue('duplicate_member', resource_id, 'Resource member listed more than once.')
        if len(set(members)) < 2:
            issue('unshared_resource', resource_id, 'A shared resource requires at least two members.')
        for member in sorted(set(members) - instances.keys()):
            issue('dangling_member', resource_id, member)
        issue('resource_arbitration', resource_id, 'Verify ownership, arbitration and failure behavior against project evidence.', 'question')

    assigned, routes, indegree = set(), defaultdict(set), dict.fromkeys(instances, 0)
    covered_members = defaultdict(set)
    for edge in plan['dependencies']:
        source, target = edge['source'].lower(), edge['target'].lower()
        requirement, kind = edge['requirement'], edge['kind']
        if source not in instances:
            issue('dangling_source', source, requirement)
            continue
        if (source, requirement) in assigned:
            issue('duplicate_dependency', source, requirement)
        assigned.add((source, requirement))
        if requirement not in requirements[source]:
            issue('undeclared_dependency', source, requirement)
        elif edge['relationship'] != requirements[source][requirement]:
            issue('dependency_relationship', source, f'{requirement}: relationship differs from the pinned contract.')
        if kind == 'shared_resource':
            if target not in resources:
                issue('dangling_target', source, target)
                continue
            if source not in memberships[target]:
                issue('resource_membership', source, target)
            covered_members[target].add(source)
            targets = memberships[target] & instances.keys() - {source}
        elif target not in instances:
            issue('dangling_target', source, target)
            continue
        else:
            targets = {target}
            if target == source:
                issue('self_dependency', source, requirement)
            if kind == 'route' and target not in routes[source]:
                routes[source].add(target)
                indegree[target] += 1
        src = instances[source]['controller'].lower()
        remote = {instances[t]['controller'].lower() for t in targets} - {src}
        referenced = [ref.lower() for ref in edge.get('links', [])]
        if 'link' in edge:
            referenced.append(edge['link'].lower())
        covered = set()
        for ref in referenced:
            link = links.get(ref)
            if not link or link['source'].lower() != src or link['target'].lower() not in remote:
                issue('unexpected_link', source, f'{requirement}: {ref} has no matching directed endpoint.')
                continue
            endpoint = link['target'].lower()
            if endpoint in covered:
                issue('duplicate_dependency_link', source, f'{requirement}: multiple links to {endpoint}.')
            covered.add(endpoint)
        for endpoint in sorted(remote - covered):
            issue('missing_cross_controller_link', source, f'{requirement}: declare an explicit directed link to {endpoint}.')

    for resource_id, members in memberships.items():
        for member in sorted(members & instances.keys() - covered_members[resource_id]):
            issue('missing_resource_dependency', member, resource_id)
    for source, needed in requirements.items():
        for requirement in sorted(needed):
            if (source, requirement) not in assigned:
                issue('missing_dependency', source, requirement)

    ready = deque(node for node, degree in indegree.items() if degree == 0)
    while ready:
        for target in routes[ready.popleft()]:
            indegree[target] -= 1
            if indegree[target] == 0:
                ready.append(target)
    if any(indegree.values()):
        issue('route_cycle', plan['project_id'], 'Route graph contains a cycle.')

    if generation_controller is not None:
        issues.extend(local_dependency_issues(plan, generation_controller))

    pins = Counter(tuple(row['pin'][k] for k in ('family', 'variant', 'revision')) for row in details)
    summary = [dict(family=f, variant=v, revision=r, instances=count)
               for (f, v, r), count in sorted(pins.items())]
    counts = Counter(i['level'] for i in issues)
    return dict(schema_version=1, plan_sha256=_hash(plan), instances=details, io_identities=identities,
                controllers=sorted(controllers), pin_summary=summary, counts=dict(counts), issues=issues, status='blocked' if counts['error'] else 'needs_evidence',
                generation_allowed=False, human_review_required=True, vendor_compile_required=True,
                physical_verification_required=True)


def local_dependency_issues(plan, controller):
    """Check the graph a local generator can honor, after structural review.

    The project review may describe remote transports and resource arbitration;
    neither can be lowered to a local running contact. Only explicit supported
    positive running relationships participate in the cycle graph. A stop
    cascade has the opposite prerequisite direction from requires_running.
    """
    scope = controller.lower()
    owners = {row['id'].lower(): row['controller'].lower() for row in plan['instances']}
    waiting = {mid: set() for mid, owner in owners.items() if owner == scope}
    issues = []

    def issue(code, subject, message):
        issues.append(dict(code=code, subject=subject, message=message, level='error'))

    if scope not in {row['controller'].lower() for row in plan['controllers']}:
        issue('unknown_controller', controller, 'Select a declared controller.')
        return issues
    for edge in plan['dependencies']:
        source, target = edge['source'].lower(), edge['target'].lower()
        if source not in waiting and (edge['kind'] == 'shared_resource' or target not in waiting):
            continue
        direction = edge['kind'], edge['relationship']
        if direction[0] == 'shared_resource':
            issue('unsupported_local_dependency', source, 'Resource arbitration cannot become a running contact.')
            continue
        if source not in waiting or target not in waiting:
            issue('nonlocal_dependency', source, f'{source} → {target} is not local to {controller}.')
            continue
        if direction in (('route', 'feeds'), ('interlock', 'requires_running')):
            waiting[source].add(target)
        elif direction == ('interlock', 'stops'):
            waiting[target].add(source)
        else:
            issue('unsupported_local_dependency', source, f'No running semantics for {direction!r}.')
    dependents = defaultdict(list)
    for mid, needs in waiting.items():
        for need in needs:
            dependents[need].append(mid)
    ready = deque(mid for mid, needs in waiting.items() if not needs)
    while ready:
        satisfied = ready.popleft()
        for mid in dependents[satisfied]:
            waiting[mid].remove(satisfied)
            if not waiting[mid]:
                ready.append(mid)
    blocked = sorted(mid for mid, needs in waiting.items() if needs)
    if blocked:
        issue('local_running_cycle', controller, 'Cyclic running prerequisites block: ' + ', '.join(blocked))
    return issues


def save_draft(plan, out_file, *, api=None):
    """Publish a new immutable-name snapshot only after validation and complete write.

    Hard-link publication is atomic and no-clobber. Unsupported filesystems fail
    closed; never fall back to overwriting or copying a partial snapshot.
    """
    result = review(plan, api=api)
    if result['status'] == 'blocked':
        return result
    payload = dict(schema_version=1, status='draft', plan=plan, review=result)
    digest = _hash(payload)
    body = _json({**payload, 'snapshot_sha256': digest}) + b'\n'
    if not isinstance(out_file, str) or not out_file.strip() or '\x00' in out_file:
        raise BindingError('out_file must be a nonempty local destination path.')
    destination = Path(out_file)
    try:
        with tempfile.NamedTemporaryFile(dir=destination.parent, prefix='.plc-draft-', delete=False) as stream:
            temp = Path(stream.name)
            try:
                stream.write(body)
                stream.flush()
                os.fsync(stream.fileno())
                stream.close()
                os.link(temp, destination)
            finally:
                temp.unlink()
    except OSError as exc:
        raise BindingError(f'Cannot publish a new draft snapshot: {exc}') from exc
    return {**result, 'snapshot_sha256': digest, 'snapshot_file': str(destination)}


def program_issues(program, report, controller):
    """Compare one explicitly selected program to its slice of the project plan.

    This checks declarations, not program semantics, runtime I/O, or compilation.
    """
    problems = []

    def add(text, level='error'):
        problems.append(dict(level=level, where='mechanism binding', line=None, text=text))

    if not isinstance(controller, str) or not controller.strip():
        add('Select mechanism_controller explicitly for comparison with this program.')
        return problems
    scope = controller.lower()
    if scope not in report['controllers']:
        add(f'Controller {controller} is not declared in the binding plan.')
        return problems
    actual = defaultdict(set)
    for row in program.addresses()['variables']:
        actual[(row['area'], row['bit_start'], row['bits'])].add(row['type'].strip().upper())
    if program.word_bits:
        add('Program uses word-numbered bits. Verify the mapping separately; byte-numbered binding comparison skipped.', 'warning')
        return problems
    for point in report['io_identities']:
        if point['controller'] == scope:
            key = point['area'], point['bit_offset'], point['bit_width']
            if point['plc_type'] not in actual[key]:
                add(f'{point["point"]}: no declaration at the planned physical address with type {point["plc_type"]}.')
    return problems
