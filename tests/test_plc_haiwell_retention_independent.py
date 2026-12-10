"""Fault-retention scan vectors; not qualification of native retained memory."""
from itertools import product

import pytest

from test_hub_seed_plc_contract_gen import _instance
from test_plc_haiwell_feedback_independent import _project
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
