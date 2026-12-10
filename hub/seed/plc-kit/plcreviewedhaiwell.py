"""Native LD draft for the reviewed untimed, clear-on-restart policy.

Private start-delay and feedback experiments use injected elapsed time; no
native clock or public timed route is qualified.

Mode and Restart are caller-provided logical inputs. SM2 marks entry to RUN
and inhibits drives until a coherent explicit warm (1) or cold (2) restart.
SM2 does not classify restarts. No initial memory image or timing is assumed.
"""

from functools import lru_cache
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import re
from struct import error as StructError

import plccontractgen as gen


class HaiwellQualificationError(gen.DraftError):
    """A reviewed requirement has no established native mapping."""


def validate_policy(contract):
    """Fail closed outside the untimed, clear-on-both-restarts proof subset."""
    _validate_policy(contract, offline_start_delay=False)


def _validate_policy(contract, *, offline_start_delay, offline_feedback=False):
    feedback = gen._validate_policy(contract, gen._validator(), 'Haiwell Happy LD')
    policy = contract['policy']
    gaps = []
    if policy['start_delay_ms'] != 0 and not offline_start_delay:
        gaps.append('start delay needs current-scan elapsed time after the accepted start scan')
    if offline_start_delay and policy['start_delay_ms'] > _MAX_OFFLINE_MS:
        gaps.append(f'offline start delay exceeds signed word limit {_MAX_OFFLINE_MS} ms')
    if feedback and not offline_feedback:
        gaps.append('feedback timeout needs current-scan elapsed time with stop/fault/permit priority')
    if feedback and offline_feedback and policy['feedback_timeout_ms'] > _MAX_OFFLINE_MS:
        gaps.append(f'offline feedback timeout exceeds signed word limit {_MAX_OFFLINE_MS} ms')
    if policy['warm_fault'] == 'retain' or policy['cold_fault'] == 'retain':
        gaps.append('retained fault storage before the first logical restart scan is unqualified')
    if gaps:
        raise HaiwellQualificationError('Reviewed Haiwell LD: ' + '; '.join(gaps))


SCRATCH_BITS_PER_INSTANCE = 11
_MAX_OFFLINE_MS = 32767
_OFFLINE_TIMING_SCHEMA = 'haiwell-offline-start-delay-v1'
_OFFLINE_FEEDBACK_SCHEMA = 'sysai.haiwell.offline-feedback.v1'
_DELAY_BINDINGS = {'eligible_bit': 'M', 'remaining_ms_word': 'V'}
_FEEDBACK_BINDINGS = {'monitor_bit': 'M', 'feedback_remaining_ms_word': 'V'}


def _load_native(name):
    path = Path(__file__).resolve().parent.parent / 'haiwell-happy' / f'{name}.py'
    spec = spec_from_file_location(f'_sysai_reviewed_haiwell_{name}', path)
    module = module_from_spec(spec)
    try:
        spec.loader.exec_module(module)
    except (ImportError, OSError) as exc:
        raise HaiwellQualificationError('Native Haiwell GPC tooling is unavailable') from exc
    return module


@lru_cache(maxsize=1)
def _gpcprog():
    return _load_native('gpcprog')


@lru_cache(maxsize=1)
def _gpcaddress():
    return _load_native('gpcaddress')


def _check_target(target, language):
    if (target, language) != ('Haiwell Happy', 'LD'):
        raise gen.DraftError('Supply one exact Haiwell Happy LD controller to reviewed lowering')


def _hardware(native, cpu, modules):
    models = []
    if type(modules) is not list or len(modules) > 254:
        raise gen.DraftError('Haiwell modules must be an ordered expansion model list')
    for index, model in enumerate([cpu, *modules]):
        if type(model) is not str or not re.fullmatch('[A-Z0-9]+', model):
            raise gen.DraftError(f'Invalid canonical Haiwell model: {model!r}')
        found = native.gpchw.find_models(model)
        if len(found) != 1 or found[0]['name'] != model or (found[0]['kind'] == 'cpu') != (index == 0):
            raise gen.DraftError(f'Unexpected Haiwell CPU or expansion model: {model!r}')
        models.extend(found)
    planned = native.gpchw.plan(models)
    try:
        s1 = native.gpchw.build_s1(planned)
    except (ValueError, OverflowError, StructError) as exc:
        raise HaiwellQualificationError(f'Haiwell hardware configuration is not writable: {exc}') from exc
    map_fields = ('name', 'di', 'first_x', 'do', 'first_y', 'ai', 'first_ai', 'aq', 'first_aq')
    if not s1 or [[row[k] for k in map_fields] for row in native.gpchw.modules(s1)] != [
            [row[k] for k in map_fields] for row in planned]:
        raise HaiwellQualificationError('Haiwell encoded hardware does not match the requested channel map')
    return s1, planned


def _address_map(native, ir, config, s1, offline_timing=None):
    addresses, scratch = config['addresses'], config['scratch_bits']
    symbols = ir['inputs'].keys() | ir['outputs'].keys()
    if type(addresses) is not dict or addresses.keys() != symbols:
        raise gen.DraftError('Haiwell addresses must cover every validated input and output symbol exactly')
    if type(scratch) is not list or len(scratch) != SCRATCH_BITS_PER_INSTANCE * len(ir['audit']):
        raise gen.DraftError(f'Haiwell scratch_bits requires {SCRATCH_BITS_PER_INSTANCE} M bits per instance')
    address_tools = _gpcaddress()
    try:
        reservations = address_tools.AddressReservations(native, s1)
        for access, fields in [('input', ir['inputs']), ('output', ir['outputs'])]:
            for symbol, typ in fields.items():
                areas = 'V' if typ == 'USINT' else ('XM' if access == 'input' else 'YM')
                reservations.claim(symbol, addresses[symbol], areas=areas)
        for index, address in enumerate(scratch):
            reservations.claim(f'scratch_bits[{index}]', address, areas='M')
        if offline_timing is not None:
            for key in ('elapsed_ms_input', 'elapsed_ms_snapshot'):
                reservations.claim(f'offline_timing.{key}', offline_timing[key], areas='V')
            for instance, binding in offline_timing['instances'].items():
                for key, area in (_DELAY_BINDINGS | _FEEDBACK_BINDINGS).items():
                    if key in binding:
                        reservations.claim(f'{instance}.{key}', binding[key], areas=area)
    except address_tools.AddressError as exc:
        raise gen.DraftError(str(exc)) from exc
    return addresses, scratch


def _bool_network(expr, addresses):
    kind, value = expr
    if kind in ('var', 'not'):
        return [('LDI ' if kind == 'not' else 'LD ') + addresses[value.split('.', 1)[1]]]
    if kind not in ('and', 'or'):
        raise HaiwellQualificationError(f'Unsupported native Boolean expression: {kind}')
    if not value:
        return ['LD SM0 // contact' if kind == 'and' else 'LDI SM0']
    lines = _bool_network(value[0], addresses)
    for child in value[1:]:
        lines.extend(_bool_network(child, addresses))
        lines.append('ANDB' if kind == 'and' else 'ORB')
    return lines


def render(project, *, reviewed_running_permits=(), native_config=None):
    """Return only native LD draft artifacts plus audit metadata, without writes.

    `native_config` has exact keys: canonical CPU `cpu`, ordered `modules`,
    `addresses` keyed by validated bare logical symbols, and `scratch_bits`
    with eleven exclusive M bits per instance in execution order. Approved point
    identity and mapping to the physical addresses are verified by the caller
    (the exact reviewed route), not established by this low-level renderer.
    """
    return _render(project, reviewed_running_permits=reviewed_running_permits,
                   native_config=native_config, offline_timing=None)


def _render_offline_start_delay(project, *, native_config, offline_timing):
    """Encode a local proof only, not a reviewed route result or deployable package.

    Separate strict binding: schema, elapsed_ms_input (V), elapsed_ms_snapshot
    (V), instances keyed by each nonzero-delay instance name, each with an
    eligible_bit (M) and remaining_ms_word (V). Input must be injected as one
    stable signed word per logical image (1..32767 ms). A signed nonpositive
    sample inhibits timed drives; a stale positive sample cannot be detected
    here. No producer, scheduler, freshness or clock proof is implied.
    """
    gen._object(offline_timing, 'schema', 'elapsed_ms_input', 'elapsed_ms_snapshot', 'instances')
    if offline_timing['schema'] != _OFFLINE_TIMING_SCHEMA:
        raise gen.DraftError('Expected Haiwell offline start-delay binding schema')
    return _render(project, reviewed_running_permits=(), native_config=native_config,
                   offline_timing=offline_timing)


def _render_offline_feedback(project, *, native_config, offline_timing):
    """Encode a private proof with the same injected signed elapsed as start delay.

    The separate v1 binding covers exactly the union of feedback drives and
    drives with nonzero start delay, with at least one feedback drive. Bind
    monitor_bit (M) and feedback_remaining_ms_word (V) for feedback and the
    existing eligible_bit (M) and remaining_ms_word (V) for delay. Each address
    is exclusive. Inject one coherent signed elapsed word (1..32767 ms) per
    logical image, with an explicit initial warm/cold restart. Nonpositive
    elapsed inhibits timed drives but does not mask physical faults. The
    elapsed source is not proved and stale positive values cannot be detected.
    """
    gen._object(offline_timing, 'schema', 'elapsed_ms_input', 'elapsed_ms_snapshot', 'instances')
    if offline_timing['schema'] != _OFFLINE_FEEDBACK_SCHEMA:
        raise gen.DraftError('Expected Haiwell offline feedback binding schema')
    return _render(project, reviewed_running_permits=(), native_config=native_config,
                   offline_timing=offline_timing, offline_feedback=True)


def _render(project, *, reviewed_running_permits, native_config, offline_timing, offline_feedback=False):
    gen._object(project, 'controllers')
    controllers = gen._sequence(project['controllers'])
    if len(controllers) != 1:
        raise gen.DraftError('Supply one exact Haiwell Happy LD controller to reviewed lowering')
    controller = gen._object(controllers[0], 'id', 'target', 'language', 'tasks')
    _check_target(controller['target'], controller['language'])
    if len(gen._sequence(controller['tasks'])) != 1:
        raise HaiwellQualificationError('Reviewed Haiwell LD requires one logical cyclic task')
    if reviewed_running_permits:
        raise HaiwellQualificationError(
            'Reviewed Haiwell LD current-scan running permits require a qualified feedback producer')
    ir, = gen._binding_schedule(project, (), _check_target)
    expected_bindings = {}
    has_feedback = False
    for row in ir['audit']:
        contract = row['contract']
        _validate_policy(contract, offline_start_delay=offline_timing is not None,
                         offline_feedback=offline_feedback)
        fields = dict(_DELAY_BINDINGS) if contract['policy']['start_delay_ms'] else {}
        if contract['profile'] == 'single_drive_feedback':
            has_feedback = True
            fields.update(_FEEDBACK_BINDINGS)
        if fields:
            expected_bindings[row['name']] = fields
    if offline_feedback and not has_feedback:
        raise gen.DraftError('Offline feedback requires at least one feedback instance')
    if offline_timing is not None:
        bindings = offline_timing['instances']
        if not expected_bindings or type(bindings) is not dict or bindings.keys() != expected_bindings.keys():
            scope = 'feedback instances and nonzero start delays' if offline_feedback else 'nonzero start delays'
            raise gen.DraftError(f'Offline timing instances must cover exactly the {scope}')
        for name, fields in expected_bindings.items():
            gen._object(bindings[name], *fields)
    if native_config is None:
        raise HaiwellQualificationError('Reviewed Haiwell LD requires exact native binding and hardware configuration')
    config = gen._object(native_config, 'cpu', 'modules', 'addresses', 'scratch_bits')
    native = _gpcprog()
    s1, planned = _hardware(native, config['cpu'], config['modules'])
    addresses, scratch = _address_map(native, ir, config, s1, offline_timing)
    (program, _, calls), = ir['programs']
    if len(program) > 60:
        raise gen.DraftError('Haiwell main LD block name must be at most 60 characters')
    task, = controller['tasks']
    networks, audit = [], []
    if offline_timing is not None:
        elapsed = offline_timing['elapsed_ms_snapshot']
        networks.append(['LD SM0', f'MOV {offline_timing["elapsed_ms_input"]}, {elapsed}'])
    for i, ((kind, name, _, args, _, outputs), row) in enumerate(zip(calls, ir['audit'], strict=True)):
        assert kind == 'call' and name == row['name']
        first = i * SCRATCH_BITS_PER_INSTANCE
        group = ('StopAsserted', 'Permitted', 'PhysicalFault')
        pins = dict(zip(group, scratch[first:first + 3]))
        for pin in group:
            networks.append([*_bool_network(args[pin], addresses), f'OUT {pins[pin]}'])
        fixed = (*gen._FIXED, 'Feedback') if 'Feedback' in args else gen._FIXED
        for pin in fixed:
            expr = args[pin]
            symbol = expr[1].split('.', 1)[1]
            # Inverted fixed Boolean inputs are encoded as negated contacts.
            pins[pin] = (addresses[symbol], True) if expr[0] == 'not' else addresses[symbol]
        pins.update({pin: addresses[ref.split('.', 1)[1]] for pin, ref in outputs.items()})
        state_bits = scratch[first + 3:first + SCRATCH_BITS_PER_INSTANCE]
        delay = row['contract']['policy']['start_delay_ms']
        timing = dict(kind='untimed_scan', requested_period_ms=task['period_ms'],
                      requested_priority=task['priority'], schedule_programmed=False)
        timeout = row['contract']['policy']['feedback_timeout_ms']
        if delay or timeout:
            binding = offline_timing['instances'][name]
            countdown = (delay, elapsed, binding) if delay else None
            monitor = (timeout, elapsed, binding) if timeout else None
            networks.extend(_clear_networks(pins, state_bits, countdown=countdown, monitor=monitor))
            timing.update(kind='offline_injected_feedback' if timeout else 'offline_injected_start_delay',
                          **binding)
            if delay:
                timing.update(delay_ms=delay)
            if timeout:
                timing.update(feedback_timeout_ms=timeout)
        else:
            networks.extend(_clear_untimed_networks(pins, state_bits))
        audit.append(row | {'native_scratch_bits': scratch[first:first + SCRATCH_BITS_PER_INSTANCE],
                            'timing': timing})
    cid = ir['id']
    try:
        program_bytes = native.build(networks, project=cid, block=program, s1=s1)
        reopened = native.read(program_bytes)
    except (ValueError, OSError, OverflowError, StructError) as exc:
        raise HaiwellQualificationError(f'Native Haiwell GPC encoding failed: {exc}') from exc
    expected = [[line.replace(' // contact', ' // контакт') for line in rung] for rung in networks]
    blocks = reopened['blocks']
    if (not reopened['complete'] or reopened['project'] != cid or len(blocks) != 1 or
            blocks[0]['name'] != program or blocks[0]['kind'] != 'main' or blocks[0]['language'] != 'LD' or
            blocks[0]['networks'] != expected or reopened['modules'] != native.gpchw.modules(s1)):
        raise HaiwellQualificationError('Native Haiwell GPC readback did not preserve the reviewed program and hardware')
    if offline_timing is not None:
        # Deliberately not the package/project naming consumed by the public route.
        stem = 'offline-feedback' if offline_feedback else 'offline-start-delay'
        return {
            f'{stem}.gpc': program_bytes,
            f'{stem}.json': gen._json(dict(status='offline_proof', compiled=False,
                engineering_qualified=False, deployment_approved=False, native_clock_qualified=False,
                native_config=config, offline_timing=offline_timing, instances=audit,
                elapsed_ms_range=[1, _MAX_OFFLINE_MS], requires_coherent_injected_elapsed=True)),
        }
    return {
        f'{cid}/{program}.gpc': program_bytes,
        f'{cid}/project.json': gen._json(dict(name=cid, controller=config['cpu'], generated=True,
                                            target=ir['target'], language=ir['language'],
                                            native_project=f'{program}.gpc', hardware=planned)),
        f'{cid}/draft.json': gen._json(dict(generated=True, status='draft', origin='specified_policy',
            target=ir['target'], language=ir['language'], compiled=False, engineering_qualified=False,
            deployment_approved=False, donor_equivalence='not_established', reviewed_running_permits=[],
            native_config=config, instances=audit, restart_input=dict(
                source='external_logical_port', codes=dict(none=0, warm=1, cold=2),
                first_logical_scan_requires_explicit_restart=True, vendor_detection=False,
                enter_run_guard=dict(signal='SM2', inhibits_drive_until_explicit_restart=True,
                                     requires_valid_mode_word=True, classifies_restart=False)),
            qualification_gaps=[
                'GPC readback only; no vendor compilation, runtime execution or commissioning',
                'Caller must provide coherent logical Mode and explicit warm/cold Restart before drive commands can arm',
                'SM2 is an entry-to-RUN guard only; pre-scan output behavior is not established',
                'Native task period and priority are not programmed; the policy uses no elapsed time',
                'Offline logical ports are not connected; verify physical channel binding and polarity before use',
                'No donor replay or equivalence established'])),
    }


def _clear_untimed_networks(pins, scratch):
    """Ordered GPC IL for an untimed, clear-on-restart single drive.

    Private proof IR: pins are distinct validated native addresses; group
    inputs are already normalized logical assertions. Only Mode and Restart
    are words (USINT values). The caller owns memory/address assignment and
    must not write the outputs or scratch bits. Old state persists across
    ordinary logical scans. Every scratch bit read on an explicit restart
    either was already assigned this scan or is masked out of the result.
    """
    return _clear_networks(pins, scratch)


def _clear_networks(pins, scratch, *, countdown=None, monitor=None):
    mode, restart = pins['Mode'], pins['Restart']
    manual, auto = pins['ManualStart'], pins['AutoStart']
    reset, stop, permit = pins['Reset'], pins['StopAsserted'], pins['Permitted']
    physical, fault, drive = pins['PhysicalFault'], pins['FaultLatched'], pins['DriveCommand']
    def contact(op, port, negate=False):
        addr, invert = port if isinstance(port, tuple) else (port, False)
        return f"{op}{'I' if negate ^ invert else ''} {addr}"

    pmode, amode, pmanual, pauto, preset, pready, old_fault, armed = scratch
    networks = [
        # Discard stale arming on entry to RUN. A valid explicit restart
        # can arm on this scan, but the drive rung still requires restart=0.
        [f'LD= {restart}, K1', f'OR= {restart}, K2',
         f'LD= {mode}, K0', f'OR= {mode}, K1', f'OR= {mode}, K2', 'ANDB',
         'LDI SM2', f'AND {armed}', 'ORB', f'OUT {armed}'],
        [f'LD {fault}', f'OUT {old_fault}'],
    ]
    stable = [f'LD= {mode}, K1', f'AND {pmode}', f'LD= {mode}, K2', f'AND {amode}', 'ORB',
              f'AND= {restart}, K0', f'AND {armed}', f'ANDI {stop}', f'AND {permit}']
    fault_now = [f'LD {physical}']
    if monitor is not None:
        timeout, elapsed, binding = monitor
        enabled, missing = binding['monitor_bit'], binding['feedback_remaining_ms_word']
        networks.extend([
            # Read the previous drive coil before any drive update. Neither
            # accepting start nor completing a start delay consumes feedback dt.
            # Reset intentionally does not inhibit deadline detection.
            [*stable, f'ANDI {physical}', f'ANDI {old_fault}', f'AND {drive}',
             contact('AND', pins['Feedback'], True), f'AND> {elapsed}, K0', f'OUT {enabled}'],
            # Zero denotes no ongoing absence. Present feedback (including
            # exactly at the deadline) disables monitoring and clears this word.
            [f'LD {enabled}', f'AND= {missing}, K0', f'MOV K{timeout}, {missing}'],
        ])
        fault_now += [f'LD {enabled}', f'AND>= {elapsed}, {missing}', 'ORB']
    # Physical and feedback faults win over both restart clearing and reset.
    networks.append([*fault_now, f'LD {old_fault}', f'AND<> {restart}, K1', f'AND<> {restart}, K2',
                     contact('LD', reset, True), f'OR {preset}', f'OR<> {restart}, K0', 'ANDB', 'ORB',
                     f'OUT {fault}'])
    if monitor is not None:
        networks.extend([
            # No signed wrap: subtraction runs only for 0 < elapsed < missing.
            [f'LD {enabled}', f'ANDI {fault}', contact('AND', reset, True),
             f'AND> {missing}, {elapsed}', f'SUB {missing}, {elapsed}, {missing}'],
            [f'LDI {enabled}', f'OR {fault}', contact('OR', reset), f'MOV K0, {missing}'],
        ])
    eligible = [*stable, f'ANDI {fault}', contact('AND', reset, True), f'ANDI {old_fault}']
    if monitor is not None and countdown is None:
        eligible.append(f'AND> {elapsed}, K0')
    fresh = [f'LD= {mode}, K1', contact('AND', manual), f'ANDI {pmanual}',
             f'LD= {mode}, K2', contact('AND', auto), f'ANDI {pauto}', 'ORB', f'AND {pready}']
    if countdown is None:
        networks.append([*eligible, *fresh, f'OR {drive}', 'ANDB', f'OUT {drive}'])
    else:
        limit, elapsed, binding = countdown
        enable, remaining = binding['eligible_bit'], binding['remaining_ms_word']
        # Work with remaining time rather than summing. A positive previous
        # countdown identifies the delay phase. Only the strict dt < remaining
        # branch subtracts, so the signed result is always in 1..32766.
        networks.extend([
            [*eligible, f'AND> {elapsed}, K0', f'OUT {enable}'],
            [f'LD> {remaining}, K0', f'AND>= {elapsed}, {remaining}', f'OR {drive}',
             f'AND {enable}', f'OUT {drive}'],
            [f'LD {enable}', f'ANDI {drive}', f'AND> {remaining}, {elapsed}',
             f'SUB {remaining}, {elapsed}, {remaining}'],
            # Load last, so the accepting scan never consumes elapsed time.
            [*fresh, f'AND {enable}', f'ANDI {drive}', f'AND= {remaining}, K0',
             f'MOV K{limit}, {remaining}'],
            [f'LDI {enable}', f'OR {drive}', f'MOV K0, {remaining}'],
        ])
    ready = [f'LD= {mode}, K1', f'OR= {mode}, K2', f'ANDI {stop}', f'AND {permit}',
             f'ANDI {fault}', contact('AND', reset, True)]
    if countdown is not None or monitor is not None:
        ready.append(f'AND> {elapsed}, K0')
    return networks + [
        [*ready, f'OUT {pready}'],
        [f'LD= {mode}, K1', f'OUT {pmode}'],
        [f'LD= {mode}, K2', f'OUT {amode}'],
        [contact('LD', manual), f'OUT {pmanual}'],
        [contact('LD', auto), f'OUT {pauto}'],
        [contact('LD', reset), f'OUT {preset}'],
    ]
