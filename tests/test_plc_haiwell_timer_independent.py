"""Hand-authored startup-delay expectations for the reviewed Haiwell LD stage.

Elapsed time belongs to the current input image; these are offline checks,
not claims about a Haiwell clock, vendor execution, or hardware.
"""
import json
import operator
import re

import pytest

from test_hub_seed_plc_contract_gen import _instance
from test_plc_reviewed_haiwell import _configured, _scan, gen, gpcprog, hh
from test_plc_reviewed_haiwell_independent import _write_inputs


SIGNED_MAX = 2**15 - 1


def _row(expected=False, *, alarm=False, **inputs):
    return _scan(**inputs), (expected, alarm)


def _start(dt):
    return [_row(restart='cold'), _row(manual=True, duration_ms=dt)]


_TRACES = [
    pytest.param(11, _start(99) + [
        _row(manual=True, duration_ms=4),
        _row(duration_ms=6),  # Prior phase totals 10, not 11.
        _row(True, duration_ms=1),
        _row(True, duration_ms=12),
    ], id='acceptance-image-excluded-exact-threshold'),
    pytest.param(11, _start(1) + [
        _row(duration_ms=7), _row(True, duration_ms=7),
    ], id='nonmultiple-crosses-without-rounding'),
    pytest.param(11, _start(99) + [
        _row(duration_ms=5),
        _row(manual=True, duration_ms=5),  # New edge must not reload pending delay.
        _row(True, manual=True, duration_ms=1),
    ], id='pending-start-edge-does-not-reload'),
    pytest.param(1, _start(1) + [_row(True, duration_ms=1)], id='minimum-nonzero'),
    pytest.param(0, [_row(restart='cold'), _row(True, manual=True, duration_ms=1),
                     _row(True, duration_ms=1)], id='zero-commands-on-acceptance'),
    pytest.param(SIGNED_MAX, _start(SIGNED_MAX) + [
        _row(duration_ms=SIGNED_MAX - 1), _row(True, duration_ms=1),
    ], id='signed-max-exact'),
    pytest.param(SIGNED_MAX, _start(SIGNED_MAX) + [
        _row(duration_ms=SIGNED_MAX - 1), _row(True, duration_ms=SIGNED_MAX),
    ], id='signed-max-overflow-if-added-before-threshold-test'),
]


def _expiry_case(block, *, auto=False):
    mode = 'auto' if auto else 'manual'
    start = {mode: True, 'mode': mode}
    has_fault = block.get('fault', False)
    return _start(50) + [
        _row(manual=True, duration_ms=9),
        _row(alarm=has_fault, **(start | block), duration_ms=1),
        _row(alarm=has_fault, **start, duration_ms=100),
        *([_row(reset=True, **start), _row(**start)] if has_fault else []),
        _row(mode=mode),
        _row(**start, duration_ms=100),
        _row(**start, duration_ms=9),
        _row(True, **start, duration_ms=1),
    ]


_TRACES.extend([
    pytest.param(10, _start(99) + [
        _row(auto=True, duration_ms=9),  # Auto asserted while manual owns the drive.
        _row(mode='auto', auto=True, duration_ms=1),
        _row(mode='auto', auto=True, duration_ms=100),
        _row(mode='auto', manual=True),  # Inactive manual edge cannot start.
        _row(mode='auto', auto=True, manual=True, duration_ms=100),
        _row(True, mode='auto', auto=True, manual=True, duration_ms=10),
        _row(manual=True, duration_ms=100),  # Manual is held through selection.
        _row(manual=True, duration_ms=100),
        _row(),
        _row(manual=True, duration_ms=100),
        _row(True, duration_ms=10),
    ], id='inactive-mode-start-held-across-selection-in-both-directions'),
    pytest.param(10, _start(99) + [
        _row(True, manual=True, duration_ms=10),
        _row(mode='off', manual=True),
        _row(mode='off', manual=True, duration_ms=100),
        _row(manual=True, duration_ms=100),
        _row(manual=True, duration_ms=100),
        _row(),
        _row(manual=True, duration_ms=100),
        _row(True, duration_ms=10),
    ], id='off-mode-drops-running-and-does-not-queue-held-start'),
    pytest.param(10, _start(99) + [
        _row(manual=True, duration_ms=9),
        _row(manual=True, fault=True, alarm=True, duration_ms=1),
        _row(manual=True, reset=True),  # Clears latch but cannot start.
        _row(reset=True),
        _row(manual=True, reset=True, duration_ms=100),
        _row(manual=True, duration_ms=100),  # Reset release is not a start edge.
        _row(manual=True, duration_ms=100),
        _row(),
        _row(manual=True, duration_ms=100),
        _row(True, duration_ms=10),
    ], id='held-reset-blocks-new-edges-after-successful-fault-clear'),
])

_TRACES.extend(pytest.param(10, _expiry_case(block, auto=auto), id=name)
               for name, block, auto in [
                   ('stop-wins-at-expiry', {'stop': True}, False),
                   ('fault-wins-at-expiry', {'fault': True}, False),
                   ('permit-loss-wins-at-expiry', {'permit': False}, False),
                   ('reset-wins-at-expiry', {'reset': True}, False),
                   ('mode-change-wins-at-expiry', {}, True),
                   ('warm-restart-wins-at-expiry', {'restart': 'warm'}, False),
                   ('cold-restart-wins-at-expiry', {'restart': 'cold'}, False),
               ])


@pytest.mark.parametrize('preset, rows', _TRACES)
def test_reviewed_contract_matches_hand_authored_delay_trace(preset, rows):
    project, _ = _configured()
    inst, = project['controllers'][0]['tasks'][0]['instances']
    contract = inst['contract']
    contract['policy']['start_delay_ms'] = preset
    run_trace = gen._validator().__globals__['run_trace']
    result = run_trace(contract, [scan for scan, _ in rows])
    assert not result['scan_errors']
    assert result['validation']['runnable'], result['validation']
    actual = [(frame['outputs']['drive_command'], frame['outputs']['fault_latched'])
              for frame in result['frames']]
    assert actual == [expected for _, expected in rows]


# A small executor for the reviewed IL subset read back from GPC bytes. No
# implicit word initialization, unknown instructions or native clocks.
_COMPARE = re.compile(r'(LD|AND|OR)(D)?(<>|>=|<=|=|>|<)')
_WORD = re.compile(r'(V)(\d+)')
_CONTACT = re.compile(r'(LD|AND|OR)(I)?')
_COMPARISONS = {'=': operator.eq, '<>': operator.ne, '>=': operator.ge,
                '<=': operator.le, '>': operator.gt, '<': operator.lt}


def _next_word(addr):
    match = _WORD.fullmatch(addr)
    assert match, addr
    return f'{match[1]}{int(match[2]) + 1}'


def _signed(value, bits):
    value &= (1 << bits) - 1
    return value - (1 << bits) if value >> (bits - 1) else value


def _read_operand(memory, arg, wide):
    if arg.startswith('K'):
        return _signed(int(arg[1:]), 32 if wide else 16)
    value = memory[arg]
    assert type(value) is int and 0 <= value <= 0xffff, (arg, value)
    if wide:
        high = memory[_next_word(arg)]
        assert type(high) is int and 0 <= high <= 0xffff, (arg, high)
        value |= high << 16
    return _signed(value, 32 if wide else 16)


def _write_pair(memory, addr, value):
    memory[addr] = value & 0xffff
    memory[_next_word(addr)] = (value >> 16) & 0xffff


def _logic(stack, op, value):
    if op == 'LD':
        stack.append(value)
    elif op == 'AND':
        stack[-1] &= value
    else:
        assert op == 'OR'
        stack[-1] |= value


def _execute(networks, memory, *, allow_wrap=False):
    for rung in networks:
        stack = []
        for line in rung:
            op, *operands = line.split('//', 1)[0].replace(',', ' ').split()
            cmp = _COMPARE.fullmatch(op)
            contact = _CONTACT.fullmatch(op)
            if cmp:
                a, b = (_read_operand(memory, arg, bool(cmp[2])) for arg in operands)
                _logic(stack, cmp[1], _COMPARISONS[cmp[3]](a, b))
            elif contact:
                addr, = operands
                value = memory[addr]
                assert type(value) is bool, (addr, value)
                _logic(stack, contact[1], value ^ bool(contact[2]))
            elif op in ('ANDB', 'ORB'):
                assert not operands
                right = stack.pop()
                _logic(stack, op[:-1], right)
            elif op == 'OUT':
                dest, = operands
                assert len(stack) == 1
                memory[dest] = stack.pop()
            elif op in ('D.MOV', 'D.ADD', 'D.SUB', 'MOV', 'ADD', 'SUB'):
                assert len(stack) == 1
                if stack.pop():
                    args, dest = operands[:-1], operands[-1]
                    wide = op.startswith('D.')
                    if wide:
                        op = op[2:]
                    values = [_read_operand(memory, arg, wide) for arg in args]
                    if op == 'MOV':
                        value, = values
                    else:
                        a, b = values
                        value = a + b if op == 'ADD' else a - b
                        if not allow_wrap:
                            assert value == _signed(value, 32 if wide else 16), (line, a, b, value)
                    if wide:
                        _write_pair(memory, dest, value)
                    else:
                        memory[dest] = value & 0xffff
            else:
                raise AssertionError(f'Unmodeled decoded instruction: {line}')
        assert not stack, rung


@pytest.mark.parametrize('gate, message', [
    ('elapsed', 'current-scan elapsed time'),
    ('warm-retain', 'retained fault'),
    ('cold-retain', 'retained fault'),
    ('feedback', 'feedback timeout'),
    ('dependency', 'qualified feedback producer'),
])
def test_public_renderer_still_rejects_unqualified_policies(gate, message):
    project, config = _configured()
    instances = project['controllers'][0]['tasks'][0]['instances']
    inst, = instances
    policy = inst['contract']['policy']
    dependencies = ()
    if gate == 'elapsed':
        policy['start_delay_ms'] = 10
    elif gate in ('warm-retain', 'cold-retain'):
        policy[gate.replace('-retain', '_fault')] = 'retain'
    elif gate == 'feedback':
        instances[:] = [_instance('Belt', feedback=True)]
        instances[0]['contract']['policy'].update(start_delay_ms=0, warm_fault='clear')
        config['addresses']['BeltFeedback'] = 'X6'
    else:
        dependencies = [('Belt', 'Feed', 'enable')]
    with pytest.raises(hh.HaiwellQualificationError, match=message):
        hh.render(project, native_config=config, reviewed_running_permits=dependencies)


# Invalid signed elapsed words are outside the executable trace schema. The
# offline safety extension must discard pending/running authority, not queue a
# held start or credit time from an invalid image. Check invalid images both
# before and after the normal expiry transition.
def _invalid_elapsed_case(dt, *, running):
    return _start(50) + [
        _row(running, manual=True, duration_ms=10 if running else 9),
        _row(manual=True, duration_ms=dt),
        _row(manual=True, duration_ms=100),
        _row(duration_ms=100),
        _row(manual=True, duration_ms=100),
        _row(manual=True, duration_ms=9),
        _row(True, manual=True, duration_ms=1),
    ]


def _decoded(gpc_bytes):
    project = gpcprog.read(gpc_bytes)
    assert project['complete'], project
    block, = project['blocks']
    assert block['kind'] == 'main' and block['language'] == 'LD', block
    return block['networks']


def test_executor_decodes_signed_dword_operations_and_word_pair_width():
    # A test of the interpreter used by the trace tests, not an attempt to
    # infer vendor arithmetic from this synthetic program.
    networks = _decoded(gpcprog.build([
        ['LD SM0', 'D.MOV K2147483647, V2'],
        ['LDD>= V2, K2147483647', 'D.ADD V2, K1, V4'],
        ['LDD< V4, K0', 'D.SUB V4, K1, V6'],
        ['LDD= V6, K2147483647', 'OUT M0'],
    ]))
    memory = {'SM0': True}
    _execute(networks, memory, allow_wrap=True)
    assert memory == {'SM0': True, 'V2': 0xffff, 'V3': 0x7fff, 'V4': 0,
                      'V5': 0x8000, 'V6': 0xffff, 'V7': 0x7fff, 'M0': True}


# SM2 is an extra native guard, not a substitute for explicit restart.
# Each row supplies the current SM2 image independently of restart inputs.
_SM2_REARM = [
    # Unknown restart class cannot justify clearing a dirty alarm latch.
    (True, _row(alarm=True, manual=True, duration_ms=100)),
    (False, _row(alarm=True)),
    (False, _row(alarm=True, manual=True, duration_ms=100)),
    (False, _row(manual=True, restart='cold', duration_ms=100)),
    (False, _row(manual=True, duration_ms=100)),
    (False, _row()),
    (False, _row(manual=True, duration_ms=100)),
    (False, _row(manual=True, duration_ms=9)),
    (True, _row(manual=True, duration_ms=1)),   # Second RUN at would-be expiry.
    (False, _row()),
    (False, _row(manual=True, duration_ms=100)),
    (False, _row(manual=True, duration_ms=100)),
    (True, _row(manual=True, restart='warm', duration_ms=100)),
    (False, _row(manual=True, duration_ms=100)),
    (False, _row()),
    (False, _row(manual=True, duration_ms=100)),
    (False, _row(manual=True, duration_ms=9)),
    (False, _row(True, manual=True, duration_ms=1)),
    (True, _row(manual=True, duration_ms=100)),  # RUN also drops stale ON.
    (False, _row(manual=True, duration_ms=100)),
]


def _offline_fixture(preset):
    project, config = _configured()
    inst, = project['controllers'][0]['tasks'][0]['instances']
    inst['contract']['policy']['start_delay_ms'] = preset
    timing = {
        'schema': 'haiwell-offline-start-delay-v1',
        'elapsed_ms_input': 'V20',
        'elapsed_ms_snapshot': 'V21',
        'instances': {'Belt': {'eligible_bit': 'M150', 'remaining_ms_word': 'V22'}},
    }
    return project, config, timing, inst


def _render_offline(project, config, timing):
    files = hh._render_offline_start_delay(project, native_config=config, offline_timing=timing)
    assert set(files) == {'offline-start-delay.gpc', 'offline-start-delay.json'}
    audit = json.loads(files['offline-start-delay.json'])
    assert audit['status'] == 'offline_proof'
    for flag in ('compiled', 'engineering_qualified', 'deployment_approved', 'native_clock_qualified'):
        assert audit[flag] is False
    assert audit['requires_coherent_injected_elapsed'] is True
    assert audit['elapsed_ms_range'] == [1, SIGNED_MAX]
    return _decoded(files['offline-start-delay.gpc'])


def _dirty_memory(instances, config, timing):
    addresses = config['addresses']
    outputs = [addresses[symbol] for inst in instances for symbol in inst['results'].values()]
    memory = dict.fromkeys([*config['scratch_bits'], *outputs], True)
    memory[timing['elapsed_ms_snapshot']] = 0xabcd
    for binding in timing['instances'].values():
        memory[binding['remaining_ms_word']] = SIGNED_MAX
        memory[binding['eligible_bit']] = True
    return memory


def _scan_decoded(networks, config, timing, memory, sm2, scans):
    first = scans[0][1]
    addrs = config['addresses']
    memory[addrs['OperatingMode']] = {'off': 0, 'manual': 1, 'auto': 2}[first['mode']]
    memory[addrs['RestartImage']] = {'none': 0, 'warm': 1, 'cold': 2}[first['restart']]
    memory.update(SM0=True, SM2=sm2)
    memory[timing['elapsed_ms_input']] = first['duration_ms'] & 0xffff
    for inst, scan, _ in scans:
        for key in ('mode', 'restart', 'duration_ms'):
            assert scan[key] == first[key], key
        _write_inputs(memory, scan, inst, addrs)
    _execute(networks, memory)
    for inst, scan, expected in scans:
        actual = tuple(memory[addrs[inst['results'][key]]] for key in ('DriveCommand', 'FaultLatched'))
        assert actual == expected, (inst['name'], sm2, scan, actual, expected)


def _replay_decoded(project, config, timing, inst, rows):
    networks = _render_offline(project, config, timing)
    memory = _dirty_memory([inst], config, timing)
    for sm2, (scan, expect) in rows:
        _scan_decoded(networks, config, timing, memory, sm2, [(inst, scan, expect)])


@pytest.mark.parametrize('preset, rows', [param for param in _TRACES if param.values[0]])
def test_private_decoded_delay_matches_hand_authored_trace(preset, rows):
    _replay_decoded(*_offline_fixture(preset), [(i == 0, row) for i, row in enumerate(rows)])


@pytest.mark.parametrize('elapsed', [0, -1, -2**15], ids=['zero', 'negative-one', 'signed-min'])
@pytest.mark.parametrize('running', [False, True], ids=['pending', 'running'])
def test_private_decoded_invalid_elapsed_cancels_and_requires_fresh_start(elapsed, running):
    rows = _invalid_elapsed_case(elapsed, running=running)
    _replay_decoded(*_offline_fixture(10), [(i == 0, row) for i, row in enumerate(rows)])


@pytest.mark.parametrize('dirty_remaining', [0x8000, SIGNED_MAX], ids=['negative', 'positive'])
def test_private_decoded_sm2_at_expiry_drops_countdown_and_requires_rearm(dirty_remaining):
    project, config, timing, inst = _offline_fixture(10)
    networks = _render_offline(project, config, timing)
    memory = _dirty_memory([inst], config, timing)
    remaining = timing['instances']['Belt']['remaining_ms_word']
    memory[remaining] = dirty_remaining
    for sm2, (scan, expect) in _SM2_REARM:
        _scan_decoded(networks, config, timing, memory, sm2, [(inst, scan, expect)])
        if sm2 or scan['restart'] != 'none':
            assert memory[remaining] == 0


def test_private_renderer_rejects_preset_one_past_signed_max():
    project, config, timing, _ = _offline_fixture(SIGNED_MAX + 1)
    with pytest.raises(hh.HaiwellQualificationError, match='signed word limit'):
        hh._render_offline_start_delay(project, native_config=config, offline_timing=timing)


@pytest.mark.parametrize('reverse', [False, True])
@pytest.mark.parametrize('feed_delay', [0, 7], ids=['zero-bypass', 'independent-timed-state'])
def test_decoded_instances_do_not_share_countdowns_or_drive_authority(reverse, feed_delay):
    project, config, timing, belt = _offline_fixture(10)
    feed = _instance('Feed')
    feed['contract']['policy'].update(start_delay_ms=feed_delay, warm_fault='clear')
    config['addresses'].update(FeedManual='M10', FeedAuto='M11', FeedReset='M12', FeedLocal='M13',
                               FeedRemote='M14', FeedEnable='M15', FeedTrip='M16', FeedDrive='M17', FeedAlarm='M18')
    config['scratch_bits'] += [f'M{i}' for i in range(200, 211)]
    if feed_delay:
        timing['instances']['Feed'] = {'eligible_bit': 'M250', 'remaining_ms_word': 'V23'}
    instances = [feed, belt] if reverse else [belt, feed]
    project['controllers'][0]['tasks'][0]['instances'] = instances
    networks = _render_offline(project, config, timing)
    elapsed = timing['elapsed_ms_input']

    class CountElapsedReads(dict):
        reads = 0

        def __getitem__(self, address):
            if address == elapsed:
                self.reads += 1
            return super().__getitem__(address)

    memory = CountElapsedReads(_dirty_memory(instances, config, timing))
    zero = feed_delay == 0
    # Belt accepts a scan before Feed. Elapsed 3+4+3 starts Belt; elapsed
    # 4+3 starts Feed. An invalid duration cancels timed instances only.
    rows = [
        (10, 'cold', False, False, False, False, False),
        (99, 'none', True, False, False, False, False),
        (3, 'none', True, True, False, zero, False),
        (4, 'none', True, True, False, zero, False),
        (3, 'none', True, True, True, True, False),
        (0, 'none', True, True, False, zero, False),
        (20, 'none', True, True, False, zero, False),
        (20, 'none', True, True, False, False, True),
    ]
    for i, (dt, restart, bstart, fstart, bdrive, fdrive, fstop) in enumerate(rows):
        bscan = _scan(manual=bstart, restart=restart, duration_ms=dt)
        fscan = _scan(manual=fstart, restart=restart, duration_ms=dt, stop=fstop)
        _scan_decoded(networks, config, timing, memory, i == 0,
                      [(belt, bscan, (bdrive, False)), (feed, fscan, (fdrive, False))])
        assert memory.reads == i + 1, 'Each logical image should take exactly one shared elapsed snapshot'


def test_invalid_elapsed_requires_valid_ready_scan_before_accepting_edge():
    rows = _start(99) + [
        _row(duration_ms=9),
        _row(duration_ms=0),                           # Release, but invalid.
        _row(manual=True, duration_ms=1),               # Fresh edge, not ready.
        _row(manual=True, duration_ms=SIGNED_MAX),      # Must not have queued.
        _row(),                                        # Valid ready/release.
        _row(manual=True, duration_ms=SIGNED_MAX),      # Accept, no time credit.
        _row(manual=True, duration_ms=9),
        _row(True, manual=True, duration_ms=1),
    ]
    _replay_decoded(*_offline_fixture(10), [(i == 0, row) for i, row in enumerate(rows)])


def test_invalid_elapsed_does_not_suppress_physical_fault_or_clear_alarm():
    rows = _start(99) + [
        _row(manual=True, duration_ms=9),
        _row(manual=True, duration_ms=0, fault=True, reset=True, alarm=True),
        _row(manual=True, duration_ms=1, reset=True, alarm=True),
        _row(manual=True, duration_ms=100, alarm=True),
        _row(manual=True, duration_ms=100, reset=True),
        _row(manual=True, duration_ms=100),
        _row(),
        _row(manual=True, duration_ms=99),
        _row(True, duration_ms=10),
    ]
    _replay_decoded(*_offline_fixture(10), [(i == 0, row) for i, row in enumerate(rows)])


@pytest.mark.parametrize('role, colliding_address', [
    ('elapsed_ms_input', 'V0'),            # Logical Mode
    ('elapsed_ms_snapshot', 'V20'),       # Elapsed producer's input
    ('remaining_ms_word', 'V21'),         # Elapsed snapshot
    ('eligible_bit', 'M100'),             # Prior ordinary scratch reservation
    ('eligible_bit', 'M2'),               # Real alarm output
])
def test_offline_clock_bindings_refuse_address_overlap(role, colliding_address):
    project, config, timing, _ = _offline_fixture(10)
    binding = timing if role.startswith('elapsed') else timing['instances']['Belt']
    binding[role] = colliding_address
    with pytest.raises(gen.DraftError, match=colliding_address):
        hh._render_offline_start_delay(project, native_config=config, offline_timing=timing)


@pytest.mark.parametrize('gate', ['warm_fault', 'cold_fault', 'feedback'])
def test_private_elapsed_binding_does_not_qualify_other_unsupported_policies(gate):
    project, config, timing, inst = _offline_fixture(10)
    if gate == 'feedback':
        feedback = _instance('Belt', feedback=True)
        feedback['contract']['policy']['warm_fault'] = 'clear'
        inst.update(feedback)
        config['addresses']['BeltFeedback'] = 'X6'
        message = 'feedback timeout'
    else:
        inst['contract']['policy'][gate] = 'retain'
        message = 'retained fault'
    with pytest.raises(hh.HaiwellQualificationError, match=message):
        hh._render_offline_start_delay(project, native_config=config, offline_timing=timing)


def test_private_binding_cannot_be_passed_through_public_native_config():
    project, config, timing, _ = _offline_fixture(10)
    config['offline_timing'] = timing
    with pytest.raises(hh.HaiwellQualificationError, match='current-scan elapsed time'):
        hh.render(project, native_config=config)
