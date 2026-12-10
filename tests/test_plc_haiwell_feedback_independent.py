"""Hand-authored feedback traces, independent of the LD lowering.

The injected scan images are not evidence about a native Haiwell clock.
"""
import json

import pytest

from test_hub_seed_plc_contract_gen import _controller, _instance
from test_plc_haiwell_timer_independent import _decoded, _execute
from test_plc_reviewed_haiwell import _scan, gen, hh
from test_plc_reviewed_haiwell_independent import _write_inputs


SIGNED_MAX = 32767


def _row(drive=False, alarm=False, *, feedback=False, **inputs):
    return dict(_scan(**inputs), feedback=feedback), (drive, alarm)


_COLD = _row(restart='cold')
_START = _row(True, manual=True, duration_ms=99)
_TRACES = [
    pytest.param(0, 11, [_COLD, _START,
        _row(True, duration_ms=4), _row(True, duration_ms=6),
        _row(False, True, duration_ms=1), _row(False, True, feedback=True),
    ], id='no-feedback-expires-exactly-after-command-image'),
    pytest.param(0, 11, [_COLD, _START,
        _row(True, duration_ms=10), _row(True, duration_ms=1, feedback=True),
        _row(True, duration_ms=600, feedback=True),
        _row(True, duration_ms=9), _row(True, duration_ms=2, feedback=True),
        _row(True, duration_ms=10), _row(False, True, duration_ms=2),
    ], id='feedback-wins-deadline-and-recovery-reloads-full-window'),
    pytest.param(0, 11, [_COLD, _row(True, manual=True, feedback=True),
        _row(True, feedback=True, duration_ms=999),
        _row(False, True, duration_ms=11),
    ], id='first-loss-image-gets-whole-elapsed-interval'),
    pytest.param(0, 11, [_COLD, _START,
        _row(True, manual=True, duration_ms=10),
        _row(False, True, manual=True, reset=True, duration_ms=1),
        _row(False, True, manual=True, reset=True, feedback=True),
        _row(False, True, manual=True, feedback=True),
        _row(False, True, manual=True, reset=True, feedback=True, fault=True),
        _row(False, True, manual=True, reset=True, feedback=True),
        _row(False, True, manual=True),
        _row(manual=True, reset=True), _row(manual=True), _row(manual=True),
        _row(), _row(True, manual=True), _row(False, True, duration_ms=11),
    ], id='deadline-rejects-reset-edge-held-reset-and-start-do-not-queue'),
    pytest.param(7, 11, [_COLD, _row(manual=True, duration_ms=99),
        _row(duration_ms=6), _row(True, duration_ms=10),
        _row(True, duration_ms=10), _row(False, True, duration_ms=1),
    ], id='delay-completion-does-not-credit-feedback-even-on-overshoot'),
    pytest.param(0, 1, [_COLD, _START, _row(False, True, duration_ms=1)],
                 id='minimum-timeout'),
    pytest.param(0, SIGNED_MAX, [_COLD, _START,
        _row(True, duration_ms=SIGNED_MAX - 1),
        _row(False, True, duration_ms=SIGNED_MAX),
    ], id='signed-max-overshoot-without-wrap'),
]
_TRACES.extend(
    pytest.param(0, 11, [_COLD, _START, _row(True, duration_ms=10),
        _row(False, alarm, duration_ms=1, **image),
    ], id=name)
    for name, alarm, image in [
        ('local-stop-wins-timeout', False, {'stop': True}),
        ('permit-loss-wins-timeout', False, {'permit': False}),
        ('physical-fault-latches-before-reset', True, {'fault': True, 'reset': True}),
        ('warm-restart-wins-timeout', False, {'restart': 'warm'}),
        ('cold-restart-wins-timeout', False, {'restart': 'cold'}),
        ('off-mode-wins-timeout', False, {'mode': 'off'}),
    ]
)
_TRACES.append(pytest.param(0, 11, [_COLD, _START, _row(True, duration_ms=10),
    _row(mode='auto', auto=True, duration_ms=1),
    _row(mode='auto', auto=True, duration_ms=99),
    _row(mode='auto'), _row(True, mode='auto', auto=True, duration_ms=99),
    _row(True, mode='auto', duration_ms=10), _row(False, True, mode='auto', duration_ms=1),
], id='mode-switch-discards-window-and-synchronizes-new-start'))


@pytest.mark.parametrize('delay, timeout, rows', _TRACES)
def test_reference_feedback_agrees_with_hand_authored_vectors(delay, timeout, rows):
    contract = _instance('Lift', feedback=True)['contract']
    contract['policy'].update(start_delay_ms=delay, feedback_timeout_ms=timeout, warm_fault='clear')
    reference = gen._validator().__globals__['run_trace']
    result = reference(contract, [scan for scan, _ in rows])
    assert result['validation']['runnable'], result['validation']
    assert not result['scan_errors'], result['scan_errors']
    assert [(f['outputs']['drive_command'], f['outputs']['fault_latched'])
            for f in result['frames']] == [expected for _, expected in rows]


def _project(*instances):
    """Bind distinct PLC addresses without assuming expansion I/O."""
    ctl = _controller('Cabinet', *instances)
    ctl.update(target='Haiwell Happy', language='LD')
    config = dict(cpu='AC10S0R', modules=[], addresses=dict(OperatingMode='V0', RestartImage='V1'),
                  scratch_bits=[f'M{i}' for i in range(100, 100 + 11 * len(instances))])
    keys = ('Manual', 'Auto', 'Reset', 'Local', 'Remote', 'Enable', 'Trip', 'Drive', 'Alarm', 'Feedback')
    for j, inst in enumerate(instances):
        pins = ('X0', 'X1', 'X2', 'X3', 'X4', 'M1', 'X5', 'Y0', 'M2', 'M3') if j == 0 else (
            tuple(f'M{20 + j * 10 + i}' for i in range(len(keys)))
        )
        config['addresses'].update({inst['name'] + key: pin for key, pin in zip(keys, pins)
                                    if key != 'Feedback' or 'Feedback' in inst['inputs']})
    return {'controllers': [ctl]}, config


def _feedback_instance(name='Lift', delay=0, timeout=11, *, inverted=False):
    inst = _instance(name, feedback=True)
    inst['contract']['policy'].update(start_delay_ms=delay, feedback_timeout_ms=timeout, warm_fault='clear')
    if inverted:
        inst['inputs']['Feedback'] = dict(symbol=inst['inputs']['Feedback'], invert=True)
    return inst


def _write_feedback(memory, scan, inst, addresses):
    binding = inst['inputs'].get('Feedback')
    if binding is None:
        return
    value = scan['feedback']
    if isinstance(binding, dict):
        value ^= binding['invert']
        binding = binding['symbol']
    memory[addresses[binding]] = value


def _scan_gpc(networks, memory, config, elapsed_input, sm2, instance_rows):
    scan = instance_rows[0][1][0]
    addresses = config['addresses']
    memory[elapsed_input] = scan['duration_ms'] & 0xffff
    memory[addresses['OperatingMode']] = {'off': 0, 'manual': 1, 'auto': 2}[scan['mode']]
    memory[addresses['RestartImage']] = {'none': 0, 'warm': 1, 'cold': 2}[scan['restart']]
    memory.update(SM0=True, SM2=sm2)
    for inst, (image, _) in instance_rows:
        for shared in ('duration_ms', 'mode', 'restart'):
            assert image[shared] == scan[shared], shared
        _write_inputs(memory, image, inst, addresses)
        _write_feedback(memory, image, inst, addresses)
    _execute(networks, memory)
    for inst, (image, expected) in instance_rows:
        actual = tuple(memory[addresses[inst['results'][key]]] for key in ('DriveCommand', 'FaultLatched'))
        assert actual == expected, (inst['name'], sm2, image, actual, expected)


def test_public_native_renderer_still_rejects_feedback_without_qualified_clock():
    project, config = _project(_feedback_instance())
    with pytest.raises(hh.HaiwellQualificationError, match='feedback timeout'):
        hh.render(project, native_config=config)


def _invalid_rows(elapsed, delay):
    return [_COLD, _row(not delay, manual=True, duration_ms=99),
            _row(not delay, manual=True, duration_ms=6),
            _row(duration_ms=elapsed),  # Release on invalid image cannot arm a new edge.
            _row(manual=True, duration_ms=1),
            _row(manual=True, duration_ms=SIGNED_MAX),  # Rejected start did not queue.
            _row(), _row(not delay, manual=True, duration_ms=99),
            *([_row(True, duration_ms=delay)] if delay else []),
            _row(True, duration_ms=10), _row(False, True, duration_ms=1)]


_INVALID_FAULT_ROWS = [_COLD, _START, _row(True, duration_ms=10),
    _row(False, True, duration_ms=0, fault=True, reset=True),
    _row(False, True, reset=True), _row(False, True),
    # A fresh reset of an inactive fault needs no valid timer sample.
    _row(duration_ms=0, reset=True), _row(reset=True),
    _row(), _START, _row(True, duration_ms=10), _row(False, True, duration_ms=1)]


_RESTART_ROWS = [
    # An unspecified restart class cannot justify clearing a dirty alarm.
    (True, _row(alarm=True, manual=True, duration_ms=99)),
    (False, _row(alarm=True, manual=True, duration_ms=99)),
    (False, _row(restart='cold', manual=True, duration_ms=99)),
    (False, _row(manual=True, duration_ms=99)),
    (False, _row()), (False, _START),
    (False, _row(True, manual=True, duration_ms=10)),
    (True, _row(manual=True, duration_ms=1)),  # SM2 cancels the command, not a timeout.
    (False, _row(manual=True, duration_ms=99)),
    (False, _row(restart='warm', manual=True)),
    (False, _row(manual=True, duration_ms=99)),
    (False, _row()), (False, _START),
    (False, _row(True, duration_ms=10)), (False, _row(False, True, duration_ms=1)),
    (True, _row(restart='cold')),  # A real restart clears the old timeout alarm.
    (False, _START), (False, _row(True, duration_ms=10)),
    (False, _row(False, True, duration_ms=1)),
]


# One shared elapsed word, staggered start acceptance, different presets and
# independent recoveries. On Lift's trip image, Feed is still commanding.
_MULTI_ROWS = [
    (_COLD, _COLD),
    (_START, _row(duration_ms=99)),
    (_row(True, duration_ms=4), _row(manual=True, duration_ms=4)),
    (_row(True, duration_ms=5), _row(True, duration_ms=5)),
    (_row(False, True, duration_ms=2), _row(True, duration_ms=2)),
    (_row(False, True, duration_ms=7), _row(True, duration_ms=7, feedback=True)),
    (_row(reset=True, duration_ms=6), _row(True, duration_ms=6)),
    (_row(duration_ms=1), _row(True, duration_ms=1)),
    (_row(True, manual=True, duration_ms=3), _row(False, True, duration_ms=3)),
    (_row(True, duration_ms=10), _row(False, True, duration_ms=10)),
    (_row(False, True, duration_ms=1), _row(False, True, duration_ms=1)),
]


def _timing(instances):
    bindings = {}
    for i, inst in enumerate(instances):
        private = {}
        if inst['contract']['policy']['start_delay_ms']:
            private.update(eligible_bit=f'M{150 + 2*i}', remaining_ms_word=f'V{22 + 2*i}')
        if 'Feedback' in inst['inputs']:
            private.update(monitor_bit=f'M{151 + 2*i}', feedback_remaining_ms_word=f'V{23 + 2*i}')
        if private:
            bindings[inst['name']] = private
    return dict(schema='sysai.haiwell.offline-feedback.v1', elapsed_ms_input='V20',
                elapsed_ms_snapshot='V21', instances=bindings)


def _decoded_fixture(instances, dirty_word=SIGNED_MAX):
    project, config = _project(*instances)
    timing = _timing(instances)
    files = hh._render_offline_feedback(project, native_config=config, offline_timing=timing)
    assert set(files) == {'offline-feedback.gpc', 'offline-feedback.json'}
    audit = json.loads(files['offline-feedback.json'])
    assert audit['status'] == 'offline_proof'
    assert audit['requires_coherent_injected_elapsed'] is True
    assert audit['elapsed_ms_range'] == [1, SIGNED_MAX]
    for flag in ('compiled', 'engineering_qualified', 'deployment_approved', 'native_clock_qualified'):
        assert audit[flag] is False
    networks = _decoded(files['offline-feedback.gpc'])
    memory = dict.fromkeys(config['scratch_bits'], True)
    memory[timing['elapsed_ms_snapshot']] = 0x8000
    for inst in instances:
        for symbol in inst['results'].values():
            memory[config['addresses'][symbol]] = True
        for address in timing['instances'].get(inst['name'], {}).values():
            memory[address] = dirty_word if address.startswith('V') else True
    return networks, memory, config, timing


def _replay(inst, rows, *, dirty_word=SIGNED_MAX):
    networks, memory, config, timing = _decoded_fixture([inst], dirty_word)
    for sm2, row in rows:
        _scan_gpc(networks, memory, config, timing['elapsed_ms_input'], sm2, [(inst, row)])
        if sm2 or row[0]['restart'] != 'none':
            assert memory[timing['instances'][inst['name']]['feedback_remaining_ms_word']] == 0


@pytest.mark.parametrize('delay, timeout, rows', _TRACES)
@pytest.mark.parametrize('inverted', [False, True], ids=['direct', 'inverted'])
def test_decoded_feedback_matches_hand_authored_vectors(delay, timeout, rows, inverted):
    inst = _feedback_instance(delay=delay, timeout=timeout, inverted=inverted)
    _replay(inst, [(i == 0, row) for i, row in enumerate(rows)])


@pytest.mark.parametrize('elapsed', [0, -1, -32768], ids=['zero', 'minus-one', 'signed-min'])
@pytest.mark.parametrize('delay', [0, 7], ids=['running', 'pending'])
def test_decoded_invalid_elapsed_cancels_and_requires_valid_ready_image(elapsed, delay):
    _replay(_feedback_instance(delay=delay), [(i == 0, row) for i, row in enumerate(_invalid_rows(elapsed, delay))])


def test_decoded_invalid_elapsed_preserves_fault_priority_and_reset_history():
    _replay(_feedback_instance(), [(i == 0, row) for i, row in enumerate(_INVALID_FAULT_ROWS)])


@pytest.mark.parametrize('dirty_word', [0x8000, SIGNED_MAX], ids=['negative', 'positive'])
def test_decoded_sm2_discards_dirty_state_and_awaits_coherent_restart(dirty_word):
    _replay(_feedback_instance(), _RESTART_ROWS, dirty_word=dirty_word)


@pytest.mark.parametrize('reverse', [False, True], ids=['lift-first', 'feed-first'])
def test_decoded_feedback_instances_do_not_share_watchdogs(reverse):
    lift = _feedback_instance()
    feed = _feedback_instance('Feed', delay=5, timeout=10, inverted=True)
    instances = [feed, lift] if reverse else [lift, feed]
    networks, memory, config, timing = _decoded_fixture(instances)
    elapsed = timing['elapsed_ms_input']

    class CountElapsedReads(dict):
        reads = 0

        def __getitem__(self, address):
            if address == elapsed:
                self.reads += 1
            return super().__getitem__(address)

    memory = CountElapsedReads(memory)
    for i, (lift_row, feed_row) in enumerate(_MULTI_ROWS):
        _scan_gpc(networks, memory, config, elapsed, i == 0, [(lift, lift_row), (feed, feed_row)])
        assert memory.reads == i + 1, 'Each logical scan takes one elapsed snapshot across both drives'


def test_decoded_feedback_does_not_make_elapsed_a_gate_for_untimed_neighbor():
    lift = _feedback_instance()
    plain = _instance('Plain')
    plain['contract']['policy'].update(start_delay_ms=0, warm_fault='clear')
    networks, memory, config, timing = _decoded_fixture([lift, plain])
    for i, (lift_row, plain_row) in enumerate([
        (_COLD, _COLD), (_START, _START),
        (_row(True, duration_ms=10), _row(True, duration_ms=10)),
        (_row(duration_ms=0), _row(True, duration_ms=0)),
        (_row(duration_ms=99), _row(duration_ms=99, stop=True)),
    ]):
        _scan_gpc(networks, memory, config, timing['elapsed_ms_input'], i == 0,
                  [(lift, lift_row), (plain, plain_row)])
