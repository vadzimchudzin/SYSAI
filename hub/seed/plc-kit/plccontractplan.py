"""Opt-in, in-memory bridge from plan I/O to an explicit PLC policy draft.

Executable specification v1 (closed objects):
  {schema_version: 1, project_id, controllers: [
    {id, target, language, tasks: [{name, program, period_ms, priority}]}],
   instances: [{id, task, fb_type, contract, inputs, results}]}

Instance IDs and controller IDs are exact plan IDs. The instance's owner is
always taken from the plan. ``inputs`` and ``results`` have the generator's
pin/group shape, but leaves are either {role: <plan binding role>} or
{offline: <symbol>}. Offline ports have no producer, consumer, or transport
configured by this bridge. DriveCommand, Feedback (when present), and at
least one member of each stop/permit/fault group must resolve to actual
plan roles. Mode/Restart are offline USINT images. Every plan binding must
be accounted for. By default role leaves denote already-asserted logical values, as in the
legacy API. Optional ``source_semantics`` maps exact point IDs for every
bound BOOL input to {kind: 'logical_asserted'} or {kind: 'electrical_level',
active_when: 'active_high' | 'active_low'}. Electrical declarations must
agree with known point polarity. Active means the policy pin's assertion
is true: for example, permit means healthy/allowed, stop means stop
requested, fault means fault present. NC/NO alone does not establish that
meaning. Optional ``binding_semantics`` is a list of closed objects
{instance, role, assertion: 'active' | 'inactive'}. The exact instance
and role must bind to an electrical BOOL input above. Absent overrides
assert on the point's active level. An inactive override asserts on the
opposite level without changing the point metadata. Physical channel mapping and output polarity remain unresolved.

``build_draft`` returns qualification_review and a separate draft review
(issues, purpose and status), plus candidate or None. It never writes files
or changes the mandatory mechanism qualification result. Malformed plans
raise the same BindingError as plcmechanisms.review.
"""
from copy import deepcopy
from hashlib import sha256
import re

import plccontractgen as gen
import plcmechanisms as mechanisms


# These qualification gaps are not facts about the I/O graph. Keep them in
# the original review, but do not treat them as approval or suppress them.
_EVIDENCE_ONLY = {'project_evidence_unverified', 'contract_blocker',
                  'style_unverified', 'style_blocker'}


def _unique(rows, field, *, iec=True):
    result = {}
    for row in gen._sequence(rows):
        key = row[field]
        if iec:
            gen._identifier(key)
        if key.lower() in result:
            raise gen.DraftError(f'Duplicate executable {field}: {key}')
        result[key.lower()] = row
    return list(result.values())


def build_draft(plan, executable=None, *, api=None):
    """Translate only an explicitly supplied project-wide executable spec."""
    qualification = mechanisms.review(plan, api=api)
    review = dict(purpose='draft_generation_only', status='not_requested', issues=[],
                  project_id=plan['project_id'], generation_allowed=False,
                  engineering_qualified=False, deployment_approved=False,
                  human_review_required=True, vendor_compile_required=True,
                  physical_verification_required=True)
    result = dict(qualification_review=qualification, review=review, candidate=None)
    if executable is None:
        return deepcopy(result)
    review['status'] = 'blocked'
    missing_catalog = {r['instance'] for r in qualification['instances'] if not r['contract_sha256']}
    review['issues'].extend(i for i in qualification['issues']
                            if i['level'] == 'error' and i['code'] not in _EVIDENCE_ONLY
                            and not (i['code'] == 'undeclared_role' and i['subject'] in missing_catalog))
    if plan['dependencies'] or plan['resources'] or plan['links']:
        review['issues'].append(dict(code='unsupported_transport_or_coordination', subject=plan['project_id'],
                                     message='Links, dependencies and shared-resource arbitration are not implemented.',
                                     level='error'))
    if not review['issues']:
        try:
            result['candidate'] = _translate(plan, executable, qualification)
        except (gen.DraftError, KeyError, TypeError) as exc:
            review['issues'].append(dict(code='invalid_executable_specification', subject=plan['project_id'],
                                         message=str(exc), level='error'))
        else:
            review['status'] = 'draft_candidate'
    return deepcopy(result)


def _artifact_id(source_id, prefix):
    """Keep source identities out of IEC names and filesystem path syntax."""
    try:
        return gen._identifier(source_id)
    except gen.DraftError:
        return f'{prefix}_' + sha256(source_id.encode('ascii')).hexdigest()[:40]


def _point_symbol(point_id):
    """Stable symbol for one case-insensitive source point identity."""
    encoded = point_id.lower().encode('ascii')
    symbol = 'Point_' + encoded.hex()
    return symbol if len(symbol) <= 63 else 'Point_' + sha256(encoded).hexdigest()[:56]


def _haiwell_native_config(provenance, config):
    """Join exact source point IDs to translated symbols, without guessing addresses.

    IEC source addresses remain provenance, not a numerical conversion to X/Y.
    The reviewed route supplies a separately pinned point map. The renderer
    still validates electrical address ownership, hardware and scratch ranges.
    """
    signals = provenance['signals'].values()
    physical, logical = config['physical_points'], config['offline_ports']
    actual = {s['point_id'] for s in signals if s['kind'] == 'actual_plan_point'}
    offline = {s['symbol'] for s in signals if s['kind'] == 'offline_logical_port'}
    if type(physical) is not dict or physical.keys() != actual:
        raise gen.DraftError('Haiwell physical_points must cover the exact bound source point IDs')
    if type(logical) is not dict or logical.keys() != offline:
        raise gen.DraftError('Haiwell offline_ports must cover the exact logical port names')
    addresses = {}
    for s in signals:
        symbol = s['symbol']
        if s['kind'] == 'actual_plan_point':
            point = s['point_id']
            address = physical[point]
            read = s['access'] == 'read'
            prefix = 'X' if read else 'Y'
            if (s['plc_type'] != 'BOOL' or type(address) is not str
                    or not re.fullmatch(prefix + r'(?:0|[1-9][0-9]{0,4})', address)):
                raise gen.DraftError(f'{point}: expected a canonical Haiwell physical {prefix} bit')
            if read and s['source_semantics']['kind'] != 'electrical_level':
                raise gen.DraftError(f'{point}: native Haiwell inputs need explicit electrical semantics')
            if not read and s['polarity'] != 'high':
                raise gen.DraftError(f'{point}: native Haiwell outputs must be active-high')
        else:
            address = logical[symbol]
            prefix = {'BOOL': 'M', 'USINT': 'V'}.get(s['plc_type'])
            if (not prefix or type(address) is not str
                    or not re.fullmatch(prefix + r'(?:0|[1-9][0-9]{0,4})', address)):
                raise gen.DraftError(f'{symbol}: expected a canonical Haiwell logical {prefix} address')
        addresses[symbol] = address
    return dict(cpu=config['cpu'], modules=config['modules'], addresses=addresses,
                scratch_bits=config['scratch_bits'])


def _translate(plan, spec, qualification, *, reviewed=False, _renderer=gen.render, _native_config=None):
    fields = ('schema_version', 'project_id', 'controllers', 'instances')
    if isinstance(spec, dict):
        fields += tuple(k for k in ('source_semantics', 'binding_semantics') if k in spec)
    gen._object(spec, *fields)
    if type(spec['schema_version']) is not int or spec['schema_version'] != 1 or spec['project_id'] != plan['project_id']:
        raise gen.DraftError('Executable specification must pin this project and schema_version 1')
    points = {p['id'].lower(): p for p in plan['points']}
    semantics = spec.get('source_semantics')
    if 'source_semantics' in spec:
        required = {p['id'] for i in plan['instances'] for b in i['bindings']
                    if (p := points[b['point'].lower()])['direction'] == 'input'
                    and p['plc_type'] == 'BOOL'}
        if type(semantics) is not dict or semantics.keys() != required:
            raise gen.DraftError('source_semantics must cover exactly the bound BOOL input point IDs')
        for pid, declaration in semantics.items():
            kind = declaration.get('kind') if type(declaration) is dict else None
            if kind == 'logical_asserted':
                gen._object(declaration, 'kind')
            elif kind == 'electrical_level':
                gen._object(declaration, 'kind', 'active_when')
                polarity = points[pid.lower()].get('polarity', 'unknown')
                if polarity not in ('high', 'low'):
                    raise gen.DraftError(f'{pid}: electrical adaptation requires known point polarity')
                if declaration['active_when'] != 'active_' + polarity:
                    raise gen.DraftError(f'{pid}: active_when must agree with documented point polarity')
            else:
                raise gen.DraftError(f'{pid}: unsupported source_semantics kind')
    identities = {p['point']: p for p in qualification['io_identities']}
    scopes = {c['controller']: c for c in plan['controllers']}
    controller_ids = {key.lower(): key for key in scopes}
    source = {i['id']: i for i in plan['instances']}
    overrides = {}
    if 'binding_semantics' in spec:
        entries = spec['binding_semantics']
        if type(entries) is not list:
            raise gen.DraftError('binding_semantics must be a list')
        bound = {(i['id'], b['role']): b for i in plan['instances'] for b in i['bindings']}
        for entry in entries:
            gen._object(entry, 'instance', 'role', 'assertion')
            iid, role, assertion = (entry[k] for k in ('instance', 'role', 'assertion'))
            if not isinstance(iid, str) or not isinstance(role, str) or assertion not in ('active', 'inactive'):
                raise gen.DraftError('binding_semantics requires exact instance/role strings and active or inactive assertion')
            key = iid, role
            if key in overrides:
                raise gen.DraftError(f'{iid}/{role}: duplicate binding_semantics override')
            binding = bound.get(key)
            if binding is None:
                raise gen.DraftError(f'{iid}/{role}: unknown exact plan binding')
            point = points[binding['point'].lower()]
            declaration = (semantics or {}).get(point['id'], {})
            if (binding['access'], point['direction'], point['plc_type'], declaration.get('kind')) != (
                    'read', 'input', 'BOOL', 'electrical_level'):
                raise gen.DraftError(f'{iid}/{role}: binding_semantics requires an electrical BOOL input')
            overrides[key] = assertion
    project = {'controllers': []}
    controllers, tasks, provenance = {}, {}, {}
    for c in _unique(spec['controllers'], 'id', iec=not reviewed):
        gen._object(c, 'id', 'target', 'language', 'tasks')
        cid = c['id']
        if cid not in scopes:
            raise gen.DraftError(f'Unknown exact controller ID: {cid}')
        controller = dict(id=_artifact_id(cid, 'Unit') if reviewed else cid, target=c['target'], language=c['language'], tasks=[])
        project['controllers'].append(controller)
        controllers[cid] = controller
        tasks[cid] = {}
        provenance[cid] = dict(scope=scopes[cid], signals={})
        for t in _unique(c['tasks'], 'name'):
            gen._object(t, 'name', 'program', 'period_ms', 'priority')
            task = dict(**t, instances=[])
            controller['tasks'].append(task)
            tasks[cid][t['name']] = task
    if controllers.keys() != scopes.keys():
        raise gen.DraftError('Executable specification must cover every plan controller exactly')

    instance_rows = _unique(spec['instances'], 'id', iec=not reviewed)
    if {i['id'] for i in instance_rows} != source.keys():
        raise gen.DraftError('Executable specification must cover every plan instance exactly')
    used_writers = set()
    for row in instance_rows:
        gen._object(row, 'id', 'task', 'fb_type', 'contract', 'inputs', 'results')
        iid = row['id']
        original = source[iid]
        # Base review checks owner IDs case-insensitively. Canonicalize only
        # references; never allow the specification to override the owner.
        cid = controller_ids[original['controller'].lower()]
        task = tasks[cid].get(row['task'])
        if task is None:
            raise gen.DraftError(f'{iid}: task is not declared on its owning controller {cid}')
        style = original.get('style')
        target = controllers[cid]
        if style and (style['environment'], style['language']) != (target['target'], target['language']):
            raise gen.DraftError(f'{iid}: target/language disagrees with the selected plan style')
        contract = row['contract']
        checked = gen._validator()(contract)
        if not checked['runnable'] or contract['origin']['kind'] != 'specified_policy':
            issues = checked['errors'] + checked['blockers']
            summary = ', '.join(f'{i["path"]}: {i["code"]}: {i["message"]}' for i in issues)
            raise gen.DraftError(f'{iid}: an explicit runnable specified_policy is required ({summary})')
        family = original['contract']['family']
        if reviewed and family == 'noria':
            family = 'bucket-elevator'  # resolver's catalog-to-policy namespace mapping
        if contract['family'] != family:
            raise gen.DraftError(f'{iid}: policy family disagrees with mandatory mechanism pin')
        bindings = {b['role']: b for b in original['bindings']}
        used_roles = set()
        signals = provenance[cid]['signals']

        def port(ref, pin, typ, access='read', *, physical=False, offline=False):
            if type(ref) is not dict or ref.keys() not in ({'role'}, {'offline'}):
                raise gen.DraftError(f'{iid}/{pin}: expected exactly one role or offline reference')
            invert = None
            use = dict(instance=iid, pin=pin, **ref)
            if 'role' in ref:
                role = ref['role']
                b = bindings.get(role)
                if offline or not b:
                    raise gen.DraftError(f'{iid}/{pin}: no suitable actual binding for {role!r}')
                point_id = b['point'].lower()
                p = points[point_id]
                expected_direction = 'input' if access == 'read' else 'output'
                if p['controller'].lower() != cid.lower():
                    raise gen.DraftError(f'{iid}/{pin}: remote physical I/O is unsupported')
                if (p['direction'], p['plc_type'], b['access']) != (expected_direction, typ, access):
                    raise gen.DraftError(f'{iid}/{pin}: point type, direction or access mismatch for {role}')
                if access == 'write':
                    if point_id in used_writers:
                        raise gen.DraftError(f'{iid}/{pin}: duplicate output writer for {p["id"]}')
                    used_writers.add(point_id)
                used_roles.add(role)
                # Stable across input ordering, and never address-derived.
                symbol = _point_symbol(point_id)
                image = dict(kind='actual_plan_point', identity=identities[point_id], point_id=p['id'],
                             source_address=p['address'], polarity=p.get('polarity', 'unknown'),
                             physical_mapping='unresolved')
                if access == 'read':
                    declaration = semantics[p['id']] if semantics is not None else None
                    electrical = declaration is not None and declaration['kind'] == 'electrical_level'
                    image.update(source_semantics=declaration or {'kind': 'logical_asserted'},
                                 semantics_explicit=declaration is not None,
                                 effective_polarity=declaration['active_when'] if electrical else 'logical_asserted')
                    if electrical:
                        point_invert = declaration['active_when'] == 'active_low'
                        assertion = overrides.get((iid, role), 'active')
                        invert = point_invert ^ (assertion == 'inactive')
                        use.update(assertion=assertion, assertion_explicit=(iid, role) in overrides,
                                   effective_polarity='active_low' if invert else 'active_high', inverted=invert)
                    # Signal-level fields describe the point default, not its uses.
                    image['inverted'] = electrical and point_invert
                else:
                    image['polarity_mapping'] = 'not_implemented'
            else:
                if physical:
                    raise gen.DraftError(f'{iid}/{pin}: critical pin requires an actual plan binding')
                symbol = gen._identifier(ref['offline'])
                if symbol.lower().startswith('point_'):
                    raise gen.DraftError(f'{iid}/{pin}: Point_ prefix is reserved')
                image = dict(kind='offline_logical_port', transport='not_implemented')
            signal = dict(symbol=symbol, plc_type=typ, access=access, **image)
            previous = signals.setdefault(symbol.lower(), dict(**signal, uses=[]))
            if any(previous[k] != v for k, v in signal.items()):
                raise gen.DraftError(f'{iid}/{pin}: conflicting logical port {symbol}')
            previous['uses'].append(use)
            return dict(symbol=symbol, invert=invert) if invert is not None else symbol

        fixed = dict(gen._FIXED)
        if contract['profile'] == 'single_drive_feedback':
            fixed['Feedback'] = 'BOOL'
        inputs = gen._object(row['inputs'], *fixed, 'stops', 'permits', 'faults')
        translated = {pin: port(inputs[pin], pin, typ, physical=pin == 'Feedback',
                                offline=pin in ('Mode', 'Restart')) for pin, typ in fixed.items()}
        for group in ('stops', 'permits', 'faults'):
            ids = contract['signals'][group]
            refs = gen._object(inputs[group], *ids)
            translated[group] = {pin: port(refs[pin], f'{group}.{pin}', 'BOOL') for pin in ids}
            if not any('role' in refs[pin] for pin in ids):
                raise gen.DraftError(f'{iid}/{group}: requires an actual plan binding')
        results = gen._object(row['results'], *gen._RESULTS)
        outcomes = {pin: port(results[pin], pin, typ, 'write', physical=pin == 'DriveCommand')
                    for pin, typ in gen._RESULTS.items()}
        unused = bindings.keys() - used_roles
        if unused:
            raise gen.DraftError(f'{iid}: unmapped plan roles: {", ".join(sorted(unused))}')
        task['instances'].append(dict(name=_artifact_id(iid, 'Mechanism') if reviewed else iid, fb_type=row['fb_type'], contract=contract,
                                      inputs=translated, results=outcomes))
    # Single source of truth for generator support, pin contradictions, IEC
    # naming collisions, scheduling, policy semantics. No output is written.
    unresolved = ['No physical channel assignment or output polarity adaptation',
                  'Offline ports require explicit producer/consumer and restart integration',
                  'No vendor compilation, donor-equivalence proof or physical verification']
    if _native_config is not None:
        if not reviewed or len(controllers) != 1 or any(
                (c['target'], c['language']) != mechanisms._REVIEWED_HAIWELL_LD for c in controllers.values()):
            raise gen.DraftError('Native configuration applies only to an exact reviewed Haiwell Happy LD slice')
        metadata, = provenance.values()
        native = _haiwell_native_config(metadata, _native_config)
        _renderer(project, native_config=native)
        for signal in metadata['signals'].values():
            signal['native_address'] = native['addresses'][signal['symbol']]
            if signal['kind'] == 'actual_plan_point':
                signal['physical_mapping'] = 'operator_pinned_draft'
                if signal['access'] == 'write':
                    signal['polarity_mapping'] = 'active_high'
        unresolved[0] = 'Pinned physical channel assignment is not verified on a controller'
    else:
        _renderer(project)
    return dict(project=project, provenance=provenance, draft_generation_only=True,
                plan_sha256=qualification['plan_sha256'], deployment_approved=False,
                unresolved=unresolved)
