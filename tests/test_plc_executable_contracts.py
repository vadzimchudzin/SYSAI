"""Offline contract semantics only: no donor equivalence or target execution."""
from copy import deepcopy
import importlib.util
from pathlib import Path

import pytest

PATH = Path(__file__).resolve().parents[1] / 'hub/seed/plc-mechanisms/executable_contracts.py'
SPEC = importlib.util.spec_from_file_location('executable_contracts', PATH)
EXEC = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(EXEC)


def contract(feedback=False, delay=0, timeout=20, **policy):
    return {
        'schema_version': '1.0.0', 'contract_id': 'spec-01', 'revision': 1,
        'family': 'bucket-elevator' if feedback else 'conveyor',
        'profile': 'single_drive_feedback' if feedback else 'single_drive',
        'origin': {'kind': 'specified_policy', 'style': None, 'evidence': [], 'gaps': []},
        'signals': {'stops': ['head', 'tail', 'remote'], 'permits': ['route', 'downstream'], 'faults': ['overload']},
        'policy': dict(authority='selected_start_all_stop', startup='fresh_edge_after_ready', stop='immediate',
                       fault='latch_until_reset', reset='clear_only_when_inactive',
                       permit_loss='drop_and_require_fresh_edge', mode_change='drop_and_require_fresh_edge',
                       warm_fault='retain', cold_fault='clear', run_retention='never', start_delay_ms=delay,
                       feedback_timeout_ms=timeout if feedback else None) | policy,
    }


def scan(**updates):
    return dict(duration_ms=10, restart='none', mode='manual', manual_start=False, auto_start=False,
                reset=False, stops={'head': False, 'tail': False, 'remote': False},
                permits={'route': True, 'downstream': True}, faults={'overload': False}, feedback=None) | updates


def execute(spec, *scans):
    result = EXEC.run_trace(spec, list(scans))
    assert result['validation']['runnable'], result
    assert not result['scan_errors'], result
    return result['frames']


def commands(frames):
    return [frame['outputs']['drive_command'] for frame in frames]


@pytest.mark.parametrize('stop', ['head', 'tail', 'remote'])
def test_stop_wins_over_simultaneous_start_and_held_start_is_not_queued(stop):
    asserted = dict.fromkeys(('head', 'tail', 'remote'), False) | {stop: True}
    frames = execute(contract(), scan(restart='cold'), scan(manual_start=True, stops=asserted),
                     scan(manual_start=True), scan(), scan(manual_start=True), scan(stops=asserted))
    assert commands(frames) == [False, False, False, False, True, False]
    assert frames[1]['effects'] == ['stop_asserted']
    assert frames[4]['effects'] == ['accept_start', 'drive_on']
    assert frames[5]['effects'] == ['stop_asserted', 'drive_off']


def test_fault_wins_over_reset_and_start_then_requires_reset_edge_and_fresh_start():
    frames = execute(contract(), scan(restart='cold'), scan(manual_start=True),
                     scan(reset=True, faults={'overload': True}), scan(reset=True), scan(),
                     scan(reset=True, manual_start=True), scan(manual_start=True), scan(), scan(manual_start=True))
    assert commands(frames) == [False, True, False, False, False, False, False, False, True]
    assert frames[2]['effects'] == ['latch_fault', 'reject_reset_standing_fault', 'drive_off']
    assert [f['outputs']['fault_latched'] for f in frames] == [False, False, True, True, True, False, False, False, False]
    assert frames[5]['effects'] == ['clear_fault']


def test_mode_switch_drops_drive_and_only_selected_authority_can_rearm():
    frames = execute(contract(), scan(restart='cold'), scan(auto_start=True), scan(manual_start=True),
                     scan(mode='auto', auto_start=True), scan(mode='auto', auto_start=True),
                     scan(mode='auto', manual_start=True), scan(mode='auto', auto_start=True),
                     scan(mode='off', manual_start=True, auto_start=True))
    assert commands(frames) == [False, False, True, False, False, False, True, False]
    assert frames[3]['effects'] == ['mode_changed', 'drive_off']


def test_permit_recovery_consumes_edge_and_does_not_resume():
    bad = {'route': True, 'downstream': False}
    frames = execute(contract(), scan(restart='cold'), scan(manual_start=True), scan(permits=bad),
                     scan(manual_start=True), scan(manual_start=True), scan(), scan(manual_start=True))
    assert commands(frames) == [False, True, False, False, False, False, True]
    assert frames[2]['effects'] == ['permit_missing', 'drive_off']


def test_nonuniform_start_delay_boundary_and_stop_precedence():
    spec = contract(delay=15)
    begin = [scan(restart='cold'), scan(manual_start=True, duration_ms=100), scan(duration_ms=14)]
    frames = execute(spec, *begin, scan(duration_ms=1))
    assert commands(frames) == [False, False, False, True]
    assert [f['state']['start_elapsed_ms'] for f in frames] == [0, 0, 14, 15]
    assert frames[-1]['effects'] == ['start_delay_complete', 'drive_on']
    stopped = execute(spec, *begin, scan(duration_ms=1, stops={'head': True, 'tail': False, 'remote': False}))
    assert not stopped[-1]['outputs']['drive_command']
    assert stopped[-1]['state']['start_elapsed_ms'] == 0


def test_feedback_exact_boundary_recovery_and_running_feedback_loss():
    def sample(feedback=False, **kwargs):
        return scan(feedback=feedback, **kwargs)
    start = [sample(restart='cold'), sample(manual_start=True), sample(duration_ms=19)]
    timed_out = execute(contract(True), *start, sample(duration_ms=1, reset=True))
    assert timed_out[-1]['effects'] == ['feedback_timeout', 'latch_fault', 'reject_reset_standing_fault', 'drive_off']
    recovered = execute(contract(True), *start, sample(True, duration_ms=1), sample(duration_ms=1), sample(duration_ms=19))
    assert commands(recovered) == [False, True, True, True, True, False]
    assert recovered[3]['state']['feedback_elapsed_ms'] == 0


@pytest.mark.parametrize('warm,cold,expected', [('retain', 'clear', [True, False]), ('clear', 'retain', [False, True])])
def test_restart_only_retains_fault_when_explicit(warm, cold, expected):
    frames = execute(contract(warm_fault=warm, cold_fault=cold), scan(restart='cold', manual_start=True),
                     scan(manual_start=True), scan(), scan(manual_start=True), scan(restart='warm', manual_start=True),
                     scan(faults={'overload': True}), scan(restart='warm', reset=True),
                     scan(faults={'overload': True}), scan(restart='cold', reset=True))
    assert commands(frames) == [False, False, False, True, False, False, False, False, False]
    assert frames[4]['effects'] == ['warm_restart', 'drive_off']
    assert [frames[i]['outputs']['fault_latched'] for i in (6, 8)] == expected


def test_standing_fault_latches_again_on_restart_even_when_fault_retention_cleared():
    fault = {'overload': True}
    frames = execute(contract(), scan(restart='cold', faults=fault), scan(restart='cold', faults=fault))
    assert frames[-1]['effects'] == ['cold_restart', 'clear_retained_fault', 'latch_fault']
    assert frames[-1]['outputs'] == {'drive_command': False, 'fault_latched': True}


def test_donor_candidate_and_unknown_critical_policies_have_no_executable_frames():
    doc = contract(startup='unknown', delay=None)
    doc['origin'] = {'kind': 'donor_candidate', 'style': {'family': 'conveyor', 'variant': 'example', 'revision': 1},
                     'evidence': [{'project_id': 'example', 'mechanism_id': 'drive-1', 'artifact_sha256': 'a' * 64,
                                   'locator': 'POU example', 'evidence_ids': ['e1']}], 'gaps': ['Mode order unknown']}
    result = EXEC.run_trace(doc, [scan(restart='cold')])
    assert result['validation']['valid'] and not result['validation']['runnable']
    assert {b['code'] for b in result['validation']['blockers']} == {
        'donor_unqualified', 'critical_gap', 'unknown_policy', 'unknown_timing'}
    assert result['frames'] == []


def test_invalid_shape_or_signal_never_yields_partial_output():
    doc = contract()
    good = scan(restart='cold')
    bad = scan(duration_ms=True, permits={'route': True}, injected=True)
    result = EXEC.run_trace(doc, [good, bad])
    assert result['frames'] == []
    assert {i['path'] for i in result['scan_errors']} == {
        '$.scans[1].duration_ms', '$.scans[1].permits.downstream', '$.scans[1].injected'}
    assert EXEC.run_trace(doc, [scan()])['scan_errors'][0]['code'] == 'cold_start_required'
    doc['signals']['faults'].append('head')
    assert EXEC.validate_contract(doc)['errors'][0]['code'] == 'duplicate_signal'


def test_repeatable_pure_trace_never_qualifies_or_approves():
    doc = contract()
    scans = [scan(restart='cold'), scan(manual_start=True), scan()]
    original = deepcopy((doc, scans))
    first = EXEC.run_trace(doc, scans)
    assert first == EXEC.run_trace(doc, scans)
    assert (doc, scans) == original
    flags = first['validation']
    assert flags['runnable'] and flags['donor_equivalence'] == 'not_established'
    assert flags['engineering_qualified'] is flags['deployment_approved'] is False


@pytest.mark.parametrize('interruption', [
    {'permits': {'route': False, 'downstream': True}},
    {'mode': 'auto', 'auto_start': True},
    {'faults': {'overload': True}},
    {'restart': 'warm'},
    {'reset': True},
])
def test_interruption_at_delay_expiry_cancels_pending_command(interruption):
    frames = execute(contract(delay=5), scan(restart='cold'), scan(manual_start=True),
                     scan(duration_ms=5, **interruption), scan())
    assert all(not frame['outputs']['drive_command'] for frame in frames)
    assert frames[2]['state']['start_elapsed_ms'] == 0
    assert 'start_delay_complete' not in frames[2]['effects']


@pytest.mark.parametrize('field,value,code', [
    ('schema_version', '2.0.0', 'invalid_value'),
    ('revision', True, 'invalid_type'),
    ('deployment_approved', True, 'unexpected_field'),
])
def test_rejects_other_versions_and_caller_supplied_approval(field, value, code):
    doc = contract()
    doc[field] = value
    result = EXEC.run_trace(doc, [scan(restart='cold')])
    assert result['validation']['errors'][0]['code'] == code
    assert result['frames'] == []
