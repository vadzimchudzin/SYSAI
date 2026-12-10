"""Native LD draft for the reviewed untimed, clear-on-restart policy.

Mode and Restart are caller-provided logical inputs. The first logical scan
must assert warm (1) or cold (2) restart; this is not inferred from vendor
state. No initial memory image, retained range or scan duration is assumed.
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
    feedback = gen._validate_policy(contract, gen._validator(), 'Haiwell Happy LD')
    policy = contract['policy']
    gaps = []
    if policy['start_delay_ms'] != 0:
        gaps.append('start delay needs current-scan elapsed time after the accepted start scan')
    if feedback:
        gaps.append('feedback timeout needs current-scan elapsed time with stop/fault/permit priority')
    if policy['warm_fault'] == 'retain' or policy['cold_fault'] == 'retain':
        gaps.append('retained fault storage before the first logical restart scan is unqualified')
    if gaps:
        raise HaiwellQualificationError('Reviewed Haiwell LD: ' + '; '.join(gaps))


SCRATCH_BITS_PER_INSTANCE = 10


@lru_cache(maxsize=1)
def _gpcprog():
    path = Path(__file__).resolve().parent.parent / 'haiwell-happy' / 'gpcprog.py'
    spec = spec_from_file_location('_sysai_reviewed_haiwell_gpcprog', path)
    module = module_from_spec(spec)
    try:
        spec.loader.exec_module(module)
    except (ImportError, OSError) as exc:
        raise HaiwellQualificationError('Native Haiwell GPC tooling is unavailable') from exc
    return module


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


def _address_map(native, ir, config, planned):
    addresses, scratch = config['addresses'], config['scratch_bits']
    symbols = ir['inputs'].keys() | ir['outputs'].keys()
    if type(addresses) is not dict or addresses.keys() != symbols:
        raise gen.DraftError('Haiwell addresses must cover every validated input and output symbol exactly')
    if type(scratch) is not list or len(scratch) != SCRATCH_BITS_PER_INSTANCE * len(ir['audit']):
        raise gen.DraftError(f'Haiwell scratch_bits requires {SCRATCH_BITS_PER_INSTANCE} M bits per instance')
    owned = set()
    def claim(label, address, areas):
        if type(address) is not str or not re.fullmatch(f'[{areas}](0|[1-9][0-9]{{0,4}})', address):
            raise gen.DraftError(f'{label}: expected a canonical Haiwell address in {areas}')
        area, index = address[0], int(address[1:])
        try:
            encoded = native.encode_address(address)
        except ValueError as exc:
            raise gen.DraftError(f'{label}: {exc}') from exc
        if area in 'XY':
            offset, count = ('first_x', 'di') if area == 'X' else ('first_y', 'do')
            if not any(row[offset] <= index < row[offset] + row[count] for row in planned):
                raise gen.DraftError(f'{label}: {address} is not a configured physical channel')
        if encoded in owned:
            raise gen.DraftError(f'{label}: overlapping Haiwell allocation {address}')
        owned.add(encoded)
    for access, fields in [('input', ir['inputs']), ('output', ir['outputs'])]:
        for symbol, typ in fields.items():
            areas = 'V' if typ == 'USINT' else ('XM' if access == 'input' else 'YM')
            claim(symbol, addresses[symbol], areas)
    for index, address in enumerate(scratch):
        claim(f'scratch_bits[{index}]', address, 'M')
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
    with ten exclusive M bits per instance in execution order. Approved point
    identity and mapping to the physical addresses are verified by the caller
    (the exact reviewed route), not established by this low-level renderer.
    """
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
    for row in ir['audit']:
        validate_policy(row['contract'])
    if native_config is None:
        raise HaiwellQualificationError('Reviewed Haiwell LD requires exact native binding and hardware configuration')
    config = gen._object(native_config, 'cpu', 'modules', 'addresses', 'scratch_bits')
    native = _gpcprog()
    s1, planned = _hardware(native, config['cpu'], config['modules'])
    addresses, scratch = _address_map(native, ir, config, planned)
    (program, _, calls), = ir['programs']
    if len(program) > 60:
        raise gen.DraftError('Haiwell main LD block name must be at most 60 characters')
    task, = controller['tasks']
    networks, audit = [], []
    for i, ((kind, name, _, args, _, outputs), row) in enumerate(zip(calls, ir['audit'], strict=True)):
        assert kind == 'call' and name == row['name']
        first = i * SCRATCH_BITS_PER_INSTANCE
        group = ('StopAsserted', 'Permitted', 'PhysicalFault')
        pins = dict(zip(group, scratch[first:first + 3]))
        for pin in group:
            networks.append([*_bool_network(args[pin], addresses), f'OUT {pins[pin]}'])
        for pin in gen._FIXED:
            expr = args[pin]
            symbol = expr[1].split('.', 1)[1]
            # Inverted fixed Boolean inputs are encoded as negated contacts.
            pins[pin] = (addresses[symbol], True) if expr[0] == 'not' else addresses[symbol]
        pins.update({pin: addresses[ref.split('.', 1)[1]] for pin, ref in outputs.items()})
        state_bits = scratch[first + 3:first + SCRATCH_BITS_PER_INSTANCE]
        networks.extend(_clear_untimed_networks(pins, state_bits))
        audit.append(row | {'native_scratch_bits': scratch[first:first + SCRATCH_BITS_PER_INSTANCE],
                            'timing': {'kind': 'untimed_scan', 'requested_period_ms': task['period_ms'],
                                       'requested_priority': task['priority'], 'schedule_programmed': False}})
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
                first_logical_scan_requires_explicit_restart=True, vendor_detection=False),
            qualification_gaps=[
                'GPC readback only; no vendor compilation, runtime execution or commissioning',
                'Caller must provide coherent logical Mode and explicit warm/cold Restart on the first scan',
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
    mode, restart = pins['Mode'], pins['Restart']
    manual, auto = pins['ManualStart'], pins['AutoStart']
    reset, stop, permit = pins['Reset'], pins['StopAsserted'], pins['Permitted']
    physical, fault, drive = pins['PhysicalFault'], pins['FaultLatched'], pins['DriveCommand']
    def contact(op, port, negate=False):
        addr, invert = port if isinstance(port, tuple) else (port, False)
        return f"{op}{'I' if negate ^ invert else ''} {addr}"

    pmode, amode, pmanual, pauto, preset, pready, old_fault = scratch
    return [
        [f'LD {fault}', f'OUT {old_fault}'],
        # Physical fault wins over both explicit restart and reset edge.
        [f'LD {physical}', f'LD {old_fault}', f'AND<> {restart}, K1', f'AND<> {restart}, K2',
         contact('LD', reset, True), f'OR {preset}', f'OR<> {restart}, K0', 'ANDB', 'ORB', f'OUT {fault}'],
        # Selected stable mode, no current inhibition, and either run hold
        # or previous readiness plus a fresh selected start edge.
        [f'LD= {mode}, K1', f'AND {pmode}', f'LD= {mode}, K2', f'AND {amode}', 'ORB',
         f'AND= {restart}, K0', f'ANDI {stop}', f'AND {permit}', f'ANDI {fault}',
         contact('AND', reset, True), f'ANDI {old_fault}',
         f'LD= {mode}, K1', contact('AND', manual), f'ANDI {pmanual}',
         f'LD= {mode}, K2', contact('AND', auto), f'ANDI {pauto}', 'ORB',
         f'AND {pready}', f'OR {drive}', 'ANDB', f'OUT {drive}'],
        [f'LD= {mode}, K1', f'OR= {mode}, K2', f'ANDI {stop}', f'AND {permit}',
         f'ANDI {fault}', contact('AND', reset, True), f'OUT {pready}'],
        [f'LD= {mode}, K1', f'OUT {pmode}'],
        [f'LD= {mode}, K2', f'OUT {amode}'],
        [contact('LD', manual), f'OUT {pmanual}'],
        [contact('LD', auto), f'OUT {pauto}'],
        [contact('LD', reset), f'OUT {preset}'],
    ]
