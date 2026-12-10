"""Fault-retention scan vectors; not qualification of native retained memory."""
import json
from itertools import product

import pytest

from test_hub_seed_plc_contract_gen import _instance
from test_plc_haiwell_feedback_independent import _project, _scan_gpc, _timing
from test_plc_haiwell_timer_independent import _decoded
from test_plc_reviewed_haiwell import _scan, gen, hh


_POLICIES = tuple(product(('clear', 'retain'), repeat=2))


def _row(drive=False, alarm=False, *, feedback=None, **inputs):
    return dict(_scan(**inputs), feedback=feedback), (drive, alarm)


def _instance_for(warm, cold, *, name='Lift', timed=False):
    inst = _instance(name, feedback=timed)
    inst['contract']['policy'].update(warm_fault=warm, cold_fault=cold,
                                      start_delay_ms=7 if timed else 0)
    if timed:
        inst['contract']['policy']['feedback_timeout_ms'] = 11
    return inst


def _restart_rows(restart, expected_alarm, *, saved, physical, automatic):
    mode = 'auto' if automatic else 'manual'
    start = {'auto' if automatic else 'manual': True}

    def row(drive=False, alarm=False, **kw):
        return _row(drive, alarm, mode=mode, **kw)

    return [
        row(restart='cold'),
        row(not saved, saved, fault=saved, **start),
        row(alarm=expected_alarm, restart=restart, reset=True, fault=physical, **start),
        row(alarm=expected_alarm, reset=True, **start),  # held reset does not clear
        row(alarm=expected_alarm, **start),
        row(reset=True, **start),  # fresh reset after physical fault disappears
        row(),  # ready again, and both commands released
        row(True, **start),
    ]


def _check_reference(inst, rows):
    reference = gen._validator().__globals__['run_trace']
    result = reference(inst['contract'], [scan for scan, _ in rows])
    assert result['validation']['runnable'], result['validation']
    assert not result['scan_errors'], result['scan_errors']
    for (scan, expected), frame in zip(rows, result['frames'], strict=True):
        actual = frame['outputs']['drive_command'], frame['outputs']['fault_latched']
        assert actual == expected, (scan, frame)
        if scan['restart'] != 'none':
            assert frame['state']['start_elapsed_ms'] == 0
            assert frame['state']['feedback_elapsed_ms'] == 0


@pytest.mark.parametrize('warm,cold', _POLICIES)
@pytest.mark.parametrize('restart', ('warm', 'cold'))
@pytest.mark.parametrize('saved,physical', tuple(product((False, True), repeat=2)))
@pytest.mark.parametrize('automatic', (False, True), ids=('manual', 'auto'))
def test_reference_fault_restart_matrix(warm, cold, restart, saved, physical, automatic):
    # Independent truth table: a standing physical fault latches on either restart;
    # otherwise only a true retained snapshot under the selected retain policy latches.
    selected = {'warm': warm, 'cold': cold}[restart]
    expected_alarm = physical or (saved and selected == 'retain')
    _check_reference(_instance_for(warm, cold), _restart_rows(
        restart, expected_alarm, saved=saved, physical=physical, automatic=automatic))


_READY_ROWS = [
    _row(restart='cold'),
    _row(alarm=True, fault=True),
    _row(alarm=True, restart='warm', reset=True, manual=True),
    _row(alarm=True, reset=True, manual=True),
    _row(alarm=True),
    _row(reset=True),
    _row(manual=True),  # new edge, but preceding reset image was not ready
    _row(manual=True),  # readiness cannot retroactively accept a held start
    _row(),
    _row(True, manual=True),
]


def test_reference_fresh_start_requires_preceding_ready_image():
    _check_reference(_instance_for('retain', 'clear'), _READY_ROWS)


def _timer_rows(restart):
    def row(drive=False, alarm=False, **kw):
        return _row(drive, alarm, mode='auto', feedback=False, **kw)

    return [
        row(restart='cold'),
        row(auto=True, duration_ms=99),  # accepting image does not credit time
        row(duration_ms=6),
        row(restart=restart, auto=True, duration_ms=1),  # restart beats delay expiry
        row(auto=True, duration_ms=99),
        row(),
        row(auto=True, duration_ms=99),
        row(duration_ms=6),  # entire delay must run again
        row(True, duration_ms=1),
        row(True, duration_ms=10),
        row(restart=restart, auto=True, duration_ms=1),  # restart beats feedback timeout
        row(auto=True, duration_ms=99),
        row(),
        row(auto=True),
        row(True, duration_ms=7),
        row(True, duration_ms=10),  # no elapsed time carried from discarded command
        row(alarm=True, duration_ms=1),
        row(alarm=True, restart=restart, auto=True),  # retain an actual feedback trip
        row(alarm=True, auto=True),
        row(alarm=True), row(reset=True), row(), row(auto=True), row(True, duration_ms=7),
    ]


@pytest.mark.parametrize('restart', ('warm', 'cold'))
def test_reference_restart_discards_timing_and_retains_feedback_fault(restart):
    _check_reference(_instance_for('retain', 'retain', timed=True), _timer_rows(restart))


@pytest.mark.parametrize('warm,cold', _POLICIES[1:])
def test_retention_policies_remain_closed_to_public_native_render(warm, cold):
    project, config = _project(_instance_for(warm, cold))
    with pytest.raises(hh.HaiwellQualificationError, match='retained fault'):
        hh.render(project, native_config=config)


def _initial_restore_rows(restart, expected_alarm):
    return [
        _row(alarm=expected_alarm, restart=restart, mode='auto', auto=True, reset=True),
        _row(alarm=expected_alarm, mode='auto', auto=True, reset=True),
        _row(alarm=expected_alarm, mode='auto', auto=True),
        _row(mode='auto', reset=True),
        _row(mode='auto', auto=True),  # reset release plus early start
        _row(mode='auto', auto=True),
        _row(mode='auto'),
        _row(True, mode='auto', auto=True),
    ]


@pytest.mark.parametrize('warm,cold', _POLICIES)
@pytest.mark.parametrize('restart,saved', tuple(product(('warm', 'cold'), (False, True))))
def test_private_seeded_reference_oracle(warm, cold, restart, saved):
    # Public run_trace requires an initial cold scan and cannot seed a latch.
    # The private oracle starts with just the supplied latch, then executes the
    # contract's transition rule; all command and timer state remains at default.
    reference = gen._validator().__globals__['run_trace'].__globals__
    state = reference['_State'](fault_latched=saved)
    contract = _instance_for(warm, cold)['contract']
    expected_alarm = saved and {'warm': warm, 'cold': cold}[restart] == 'retain'
    for scan, expected in _initial_restore_rows(restart, expected_alarm):
        state, frame = reference['_step'](contract, state, scan)
        assert (frame['outputs']['drive_command'], frame['outputs']['fault_latched']) == expected, scan


def _retention_model(*instances):
    project, config = _project(*instances)
    bindings = {
        inst['name']: dict(retained_fault_input=f'V{40 + 2*i}',
                           retained_fault_snapshot=f'V{41 + 2*i}', fault_state_bit=f'M{180 + i}',
                           restore_pending_bit=f'M{190 + i}')
        for i, inst in enumerate(instances)
    }
    retention = dict(schema='sysai.haiwell.offline-retention.v1', instances=bindings)
    timing = _timing(instances)
    if not timing['instances']:
        timing = None
    elif not any('Feedback' in inst['inputs'] for inst in instances):
        timing['schema'] = 'haiwell-offline-start-delay-v1'
    files = hh._render_offline_retention(project, native_config=config, offline_retention=retention,
                                         offline_timing=timing)
    assert set(files) == {'offline-retention.json', 'offline-retention.gpc'}
    audit = json.loads(files['offline-retention.json'])
    assert audit['status'] == 'offline_proof'
    assert audit['retained_fault_word_range'] == [0, 1]
    for flag in ('compiled', 'engineering_qualified', 'deployment_approved', 'native_clock_qualified',
                 'native_retention_qualified'):
        assert audit[flag] is False
    memory = dict.fromkeys(config['scratch_bits'], True)
    return _decoded(files['offline-retention.gpc']), memory, config, bindings, timing


def _dirty(model, instances, *, old_fault=True):
    _, memory, config, bindings, timing = model
    memory.update(dict.fromkeys(config['scratch_bits'], True))
    for inst in instances:
        memory[bindings[inst['name']]['retained_fault_snapshot']] = 0x8000
        memory[bindings[inst['name']]['fault_state_bit']] = old_fault
        memory[bindings[inst['name']]['restore_pending_bit']] = True
        memory[config['addresses'][inst['results']['DriveCommand']]] = True
        memory[config['addresses'][inst['results']['FaultLatched']]] = old_fault
        if timing:
            for addr in timing['instances'].get(inst['name'], {}).values():
                memory[addr] = 1 if addr.startswith('V') else True


def _scan_retention(model, instances, rows, seeds, *, sm2=False, pending=False):
    networks, memory, config, bindings, timing = model
    restart = rows[0][0]['restart'] != 'none'
    prior_samples = []
    for inst, seed in zip(instances, seeds, strict=True):
        binding = bindings[inst['name']]
        prior_samples.append(memory[binding['retained_fault_snapshot']])
        memory[binding['retained_fault_input']] = seed
    elapsed_input = timing['elapsed_ms_input'] if timing else 'V20'
    _scan_gpc(networks, memory, config, elapsed_input, sm2, list(zip(instances, rows, strict=True)))
    for inst, seed, prior in zip(instances, seeds, prior_samples, strict=True):
        binding = bindings[inst['name']]
        assert memory[binding['retained_fault_input']] == seed, 'source must remain read-only'
        assert memory[binding['retained_fault_snapshot']] == (seed if restart else prior)
        blocked = pending if isinstance(pending, bool) else inst['name'] in pending
        assert memory[binding['restore_pending_bit']] is blocked, inst['name']
        if timing and (sm2 or restart or blocked):
            for key, addr in timing['instances'].get(inst['name'], {}).items():
                if key.endswith('_word'):
                    assert memory[addr] == 0, (inst['name'], key)


def _replay_retention(inst, rows, seeds, *, dirty_fault=True):
    model = _retention_model(inst)
    _dirty(model, [inst], old_fault=dirty_fault)
    for i, (row, seed) in enumerate(zip(rows, seeds, strict=True)):
        _scan_retention(model, [inst], [row], [seed], sm2=i == 0)


@pytest.mark.parametrize('warm,cold', _POLICIES)
@pytest.mark.parametrize('restart,saved,physical', tuple(product(('warm', 'cold'), (False, True), (False, True))))
def test_decoded_later_restart_matches_reference(warm, cold, restart, saved, physical):
    inst = _instance_for(warm, cold)
    expected_alarm = physical or (saved and {'warm': warm, 'cold': cold}[restart] == 'retain')
    rows = _restart_rows(restart, expected_alarm, saved=saved, physical=physical, automatic=False)
    _check_reference(inst, rows)
    _replay_retention(inst, rows, [0, 0xffff, int(saved)] + [0xffff] * 5)


@pytest.mark.parametrize('warm,cold', _POLICIES)
@pytest.mark.parametrize('restart,saved', tuple(product(('warm', 'cold'), (False, True))))
def test_decoded_initial_restart_uses_injected_snapshot_not_dirty_state(warm, cold, restart, saved):
    inst = _instance_for(warm, cold)
    expected_alarm = saved and {'warm': warm, 'cold': cold}[restart] == 'retain'
    rows = _initial_restore_rows(restart, expected_alarm)
    _replay_retention(inst, rows, [int(saved)] + [1 - int(saved)] * (len(rows) - 1), dirty_fault=not saved)


@pytest.mark.parametrize('restart', ('warm', 'cold'))
def test_decoded_retention_composes_with_delay_and_feedback(restart):
    inst = _instance_for('retain', 'retain', timed=True)
    rows = _timer_rows(restart)
    _check_reference(inst, rows)
    seeds = [int(rows[i - 1][1][1]) if i and scan['restart'] != 'none' else 0
             for i, (scan, _) in enumerate(rows)]
    _replay_retention(inst, rows, seeds)


def test_decoded_fault_reset_and_restart_policy_are_instance_local():
    lift = _instance_for('retain', 'clear')
    feed = _instance_for('clear', 'retain', name='Feed')
    instances = [lift, feed]
    model = _retention_model(*instances)
    _dirty(model, instances)
    rows = [
        ([_row(restart='cold'), _row(restart='cold')], [0, 0]),
        ([_row(alarm=True, fault=True), _row(alarm=True, fault=True)], [0, 0]),
        ([_row(alarm=True, restart='warm'), _row(restart='warm')], [1, 1]),
        ([_row(alarm=True, manual=True), _row(True, manual=True)], [0, 1]),
        ([_row(reset=True), _row(True, reset=False, fault=False)], [0, 1]),
        ([_row(restart='cold'), _row(alarm=True, restart='cold', fault=True)], [0, 0]),
        ([_row(True, manual=True), _row(alarm=True, manual=True)], [1, 0]),
        ([_row(True), _row(reset=True)], [1, 1]),
    ]
    for i, (images, seeds) in enumerate(rows):
        _scan_retention(model, instances, images, seeds, sm2=i == 0)
    for inst, images in zip(instances, zip(*(row[0] for row in rows), strict=True), strict=True):
        _check_reference(inst, images)


@pytest.mark.parametrize('word', (2, 0x7fff, 0x8000, 0xffff))
@pytest.mark.parametrize('restart', ('warm', 'cold'))
@pytest.mark.parametrize('sm2', (False, True), ids=('already-armed', 'new-run'))
def test_invalid_restore_disarms_until_valid_explicit_retry(word, restart, sm2):
    inst = _instance_for('retain', 'clear', timed=True)
    model = _retention_model(inst)
    _dirty(model, [inst])

    def step(seed=0, *, first=False, pending=False, **kw):
        _scan_retention(model, [inst], [_row(feedback=False, **kw)], [seed], sm2=first, pending=pending)

    if not sm2:
        step(restart='cold', first=True)
        step(manual=True)
        step(drive=True, duration_ms=7)
    step(word, first=sm2, restart=restart, pending=True, reset=True, manual=True)
    step(pending=True, reset=True, manual=True)
    step(pending=True)
    step(pending=True, reset=True)
    step(pending=True, manual=True)
    step(restart=restart, manual=True)
    step(manual=True)
    step()
    step(manual=True)
    step(drive=True, duration_ms=7)


def test_physical_trip_while_restore_pending_survives_false_retain_retry():
    inst = _instance_for('retain', 'retain')
    model = _retention_model(inst)
    _dirty(model, [inst], old_fault=False)
    rows = [
        (_row(restart='warm'), 2),
        (_row(alarm=True, fault=True, reset=True), 0),  # real fault, not the restore diagnostic
        (_row(alarm=True), 0),  # the trip is no longer standing at retry
        (_row(alarm=True, restart='warm', reset=True, manual=True), 0),
        (_row(alarm=True, reset=True, manual=True), 0),
        (_row(alarm=True), 0),
        (_row(reset=True), 0),
        (_row(), 0),
        (_row(True, manual=True), 0),
    ]
    for i, (row, seed) in enumerate(rows):
        _scan_retention(model, [inst], [row], [seed], sm2=i == 0, pending=i < 3)


def test_sm2_without_explicit_restart_cannot_use_dirty_run_or_restore_snapshot():
    inst = _instance_for('retain', 'retain')
    model = _retention_model(inst)
    _dirty(model, [inst])
    rows = [
        (_row(manual=True), 1),  # neither ordinary source nor owned memory establishes a restart
        (_row(), 1),
        (_row(manual=True), 1),
        (_row(restart='warm', manual=True), 0),
        (_row(manual=True), 1),
        (_row(), 1),
        (_row(True, manual=True), 1),
    ]
    for i, (row, seed) in enumerate(rows):
        _scan_retention(model, [inst], [row], [seed], sm2=i == 0, pending=i < 3)


@pytest.mark.parametrize('retry', ('warm', 'cold'))
def test_bad_later_restore_preserves_known_trip_until_valid_retry_policy(retry):
    inst = _instance_for('retain', 'clear')
    model = _retention_model(inst)
    _dirty(model, [inst])
    should_retain = retry == 'warm'
    rows = [
        (_row(restart='cold'), 0),
        (_row(alarm=True, fault=True), 0),
        (_row(alarm=True, restart='warm'), 0xffff),
        (_row(alarm=True, reset=True), 0),
        (_row(alarm=True), 0),
        (_row(alarm=should_retain, restart=retry, manual=True), 0),
        (_row(alarm=should_retain, manual=True), 0),
        (_row(reset=True), 0),
        (_row(), 0),
        (_row(True, manual=True), 0),
    ]
    for i, (row, seed) in enumerate(rows):
        _scan_retention(model, [inst], [row], [seed], sm2=i == 0, pending=2 <= i < 5)


def test_each_consecutive_restart_uses_its_own_explicit_snapshot():
    inst = _instance_for('retain', 'clear')
    model = _retention_model(inst)
    _dirty(model, [inst], old_fault=False)
    rows = [
        (_row(alarm=True, restart='warm', manual=True), 1),
        (_row(restart='cold', manual=True), 1),
        (_row(restart='warm', manual=True, reset=True), 0),
        (_row(manual=True, reset=True), 1),
        (_row(), 0),
        (_row(reset=True), 1),
        (_row(), 1),
        (_row(True, manual=True), 1),
    ]
    for i, (row, seed) in enumerate(rows):
        _scan_retention(model, [inst], [row], [seed], sm2=i == 0)


def test_invalid_restore_is_instance_local_with_a_valid_neighbor():
    lift = _instance_for('retain', 'clear')
    feed = _instance_for('clear', 'retain', name='Feed')
    instances = [lift, feed]
    model = _retention_model(*instances)
    _dirty(model, instances)
    rows = [
        ([_row(restart='cold'), _row(restart='cold')], [0, 2]),
        ([_row(True, manual=True), _row(manual=True)], [1, 0]),
        ([_row(True), _row()], [1, 0]),
        ([_row(True), _row(manual=True)], [1, 0]),
        ([_row(restart='warm'), _row(restart='warm', manual=True)], [0, 0]),
        ([_row(True, manual=True), _row(manual=True)], [1, 1]),
        ([_row(True), _row()], [1, 1]),
        ([_row(True), _row(True, manual=True)], [1, 1]),
    ]
    for i, (images, seeds) in enumerate(rows):
        _scan_retention(model, instances, images, seeds, sm2=i == 0,
                        pending={'Feed'} if i < 4 else set())


def test_decoded_retention_composes_with_delay_only_schema():
    inst = _instance_for('retain', 'clear')
    inst['contract']['policy']['start_delay_ms'] = 7
    rows = [
        _row(restart='cold'),
        _row(manual=True),
        _row(duration_ms=6),
        _row(restart='warm', manual=True, duration_ms=1),
        _row(manual=True, duration_ms=99),
        _row(),
        _row(manual=True),
        _row(duration_ms=6),
        _row(True, duration_ms=1),
    ]
    _check_reference(inst, rows)
    _replay_retention(inst, rows, [0] * len(rows))
