"""Private restart injection proof over decoded LD, not PLC persistence evidence."""
import json
from itertools import product
from random import Random

import pytest

from test_plc_reviewed_haiwell import _configured, _scan
from test_plc_reviewed_haiwell_feedback_adapter import _feedback_fixture
from test_plc_reviewed_haiwell_timing import _apply, _contract, _fixture, _memory, _simulate
import plccontractgen as gen
import plcreviewedhaiwell as hh


POLICIES = list(product(('clear', 'retain'), repeat=2))


def _binding():
    return dict(schema='sysai.haiwell.offline-retention.v1', instances={
        'Belt': dict(retained_fault_input='V6', retained_fault_snapshot='V7', fault_state_bit='M113',
                     restore_pending_bit='M115')})


def _render(project, config, binding=None, timing=None):
    return hh._render_offline_retention(project, native_config=config,
        offline_retention=_binding() if binding is None else binding, offline_timing=timing)


def _decode(project, config, timing=None):
    files = _render(project, config, timing=timing)
    assert set(files) == {'offline-retention.gpc', 'offline-retention.json'}
    manifest = json.loads(files['offline-retention.json'])
    assert manifest['status'] == 'offline_proof'
    for key in ('compiled', 'engineering_qualified', 'deployment_approved', 'native_clock_qualified',
                'native_retention_qualified'):
        assert manifest[key] is False
    assert manifest['offline_retention'] == _binding()
    assert manifest['retained_fault_word_range'] == [0, 1]
    assert manifest.get('offline_timing') == timing
    reopened = hh._gpcprog().read(files['offline-retention.gpc'])
    assert reopened['complete']
    block, = reopened['blocks']
    assert (block['kind'], block['language']) == ('main', 'LD')
    networks = block['networks']
    assert networks[int(timing is not None)] == _snapshot('V6', 'V7')
    assert sum('V6' in line.replace(',', '').split() for rung in networks for line in rung) == 1
    assert [line for rung in networks for line in rung if 'M2' in line.split()] == ['OUT M2']
    return networks


def _snapshot(source, snapshot):
    return ['LD= V1, K1', 'OR= V1, K2', 'LD= V0, K0', 'OR= V0, K1', 'OR= V0, K2',
            'ANDB', f'MOV {source}, {snapshot}']


def _mem(config):
    return _memory(config) | {'M113': True, 'M115': False, 'V6': 42, 'V7': -1, 'V5': 32767, 'M3': True}


@pytest.mark.parametrize('warm,cold', POLICIES)
@pytest.mark.parametrize('restart', ['warm', 'cold'])
@pytest.mark.parametrize('sample', [0, 1])
def test_restart_uses_snapshot_not_dirty_coils_or_scratch(warm, cold, restart, sample):
    project, config = _configured()
    _contract(project)['policy'].update(warm_fault=warm, cold_fault=cold)
    networks = _decode(project, config)
    mem = _mem(config) | {'V6': sample, 'M2': not sample, 'M113': not sample}
    expected = bool(sample and {'warm': warm, 'cold': cold}[restart] == 'retain')
    assert _apply(networks, mem, _scan(restart=restart, manual=True, reset=True), sm2=True)[:2] == (False, expected)
    assert (mem['V6'], mem['V7'], mem['M113']) == (sample, sample, expected)
    mem['V6'] = 42  # ordinary scans neither consume nor validate the external word
    mem['M2'] = not expected  # public output is a mirror, never a fault-state input
    assert _apply(networks, mem, _scan(manual=True, reset=True))[:2] == (False, expected)
    assert mem['V7'] == sample
    assert _apply(networks, mem, _scan(manual=True))[:2] == (False, expected)
    if expected:
        assert _apply(networks, mem, _scan(manual=True, reset=True))[:2] == (False, False)
    assert _apply(networks, mem, _scan())[:2] == (False, False)
    assert _apply(networks, mem, _scan(manual=True))[:2] == (True, False)


@pytest.mark.parametrize('word', [2, -1, 32767, 0x8000, 0xffff])
@pytest.mark.parametrize('restart', ['warm', 'cold'])
def test_invalid_sample_faults_disarms_and_requires_new_explicit_restart(word, restart):
    project, config = _configured()
    networks = _decode(project, config)
    mem = _mem(config) | {'V6': word}
    assert _apply(networks, mem, _scan(restart='warm'), sm2=True)[:2] == (False, False)
    assert mem['M115'] and not mem['M113']
    assert _apply(networks, mem, _scan(restart=restart))[:2] == (False, False)
    mem['V6'] = 0
    for scan in [_scan(), _scan(reset=True), _scan(), _scan(manual=True)]:
        assert _apply(networks, mem, scan)[:2] == (False, False)
        assert mem['M115'] and not mem['M113']
    assert _apply(networks, mem, _scan(restart=restart, manual=True))[:2] == (False, False)
    assert not mem['M115']
    assert _apply(networks, mem, _scan(manual=True))[:2] == (False, False)
    assert _apply(networks, mem, _scan())[:2] == (False, False)
    assert _apply(networks, mem, _scan(manual=True))[:2] == (True, False)


@pytest.mark.parametrize('warm,cold', POLICIES)
@pytest.mark.parametrize('restart', ['warm', 'cold'])
def test_physical_fault_wins_on_restart_and_sm2_requires_new_arming(warm, cold, restart):
    project, config = _configured()
    _contract(project)['policy'].update(warm_fault=warm, cold_fault=cold)
    networks = _decode(project, config)
    mem = _mem(config) | {'V6': 0}
    assert _apply(networks, mem, _scan(restart=restart, fault=True, reset=True), sm2=True)[:2] == (False, True)
    assert _apply(networks, mem, _scan(reset=True))[:2] == (False, True)
    assert _apply(networks, mem, _scan())[:2] == (False, True)
    assert _apply(networks, mem, _scan(reset=True))[:2] == (False, False)
    _apply(networks, mem, _scan())
    assert _apply(networks, mem, _scan(manual=True))[:2] == (True, False)
    assert _apply(networks, mem, _scan(manual=True), sm2=True)[:2] == (False, False)
    _apply(networks, mem, _scan())
    assert _apply(networks, mem, _scan(manual=True))[:2] == (False, False)
    assert _apply(networks, mem, _scan(restart=restart))[:2] == (False, False)
    assert _apply(networks, mem, _scan(manual=True))[:2] == (True, False)


@pytest.mark.parametrize('warm,cold', POLICIES)
@pytest.mark.parametrize('timed', ['none', 'delay', 'feedback', 'both'])
def test_reference_trace_and_timers_do_not_cross_restarts(warm, cold, timed):
    delay = 6 if timed in ('delay', 'both') else 0
    timeout = 13 if timed in ('feedback', 'both') else 0
    if timeout:
        project, config, timing = _feedback_fixture(delay, timeout)
    elif delay:
        project, config, timing = _fixture(delay)
    else:
        project, config = _configured()
        timing = None
    _contract(project)['policy'].update(warm_fault=warm, cold_fault=cold)
    networks = _decode(project, config, timing)
    scans = [_scan(restart='cold'), _scan(manual=True), _scan(restart='warm', manual=True, duration_ms=32767),
             _scan(), _scan(manual=True), _scan(duration_ms=6), _scan(duration_ms=3),
             _scan(restart='cold', duration_ms=32767)]
    rng = Random(92083)
    for _ in range(350):
        scans.append(_scan(mode=rng.choice(['manual'] * 12 + ['auto', 'off']),
                           restart=rng.choice(['none'] * 23 + ['warm', 'cold']),
                           duration_ms=rng.choice([1, 2, 6, 12, 13, 32767]),
                           manual=rng.random() < .4, auto=rng.random() < .5,
                           reset=rng.random() < .1, stop=rng.random() < .05,
                           permit=rng.random() > .05, fault=rng.random() < .03))
    if timeout:
        scans = [scan | {'feedback': rng.random() < .4} for scan in scans]
    ref = gen._validator().__globals__['run_trace'](_contract(project), scans)
    assert not ref['scan_errors']
    mem = _mem(config)
    prior_fault = False
    for idx, (scan, frame) in enumerate(zip(scans, ref['frames'], strict=True)):
        mem['V6'] = int(prior_fault) if scan['restart'] != 'none' else -17
        mem['M3'] = not scan.get('feedback', False)
        drive, fault, remaining = _apply(networks, mem, scan, sm2=idx == 0)
        assert (drive, fault) == (frame['outputs']['drive_command'], frame['outputs']['fault_latched']), idx
        prior_fault = fault
        if delay:
            state = frame['state']
            assert remaining == (delay - state['start_elapsed_ms'] if state['phase'] == 'start_delay' else 0), idx
        if timeout:
            absent = frame['state']['feedback_elapsed_ms']
            assert mem['V5'] == (timeout - absent if absent else 0), idx


@pytest.mark.parametrize('key,address', [('retained_fault_input', 'V0'), ('retained_fault_input', 'V2'),
                                        ('retained_fault_snapshot', 'V6'), ('retained_fault_snapshot', 'V4'),
                                        ('fault_state_bit', 'M2'), ('fault_state_bit', 'M100'),
                                        ('fault_state_bit', 'M111'),
                                        ('restore_pending_bit', 'M113')])
def test_reservations_exclude_ports_scratch_and_timing_aliases(key, address):
    project, config, timing = _fixture()
    binding = _binding()
    binding['instances']['Belt'][key] = address
    with pytest.raises(gen.DraftError, match='overlapping'):
        _render(project, config, binding, timing)


def test_binding_is_strict_and_existing_apis_do_not_accept_retention():
    project, config, timing = _fixture(0)
    _contract(project)['policy']['warm_fault'] = 'retain'
    for prior in (hh.render, hh._render_offline_start_delay, hh._render_offline_feedback):
        extra = {} if prior is hh.render else {'offline_timing': timing}
        with pytest.raises(TypeError):
            prior(project, native_config=config, offline_retention=_binding(), **extra)
    with pytest.raises(hh.HaiwellQualificationError, match='retained fault storage'):
        hh.render(project, native_config=config)
    with pytest.raises(hh.HaiwellQualificationError, match='retained fault storage'):
        hh._render_offline_start_delay(project, native_config=config, offline_timing=timing)
    project, config, timing = _feedback_fixture()
    _contract(project)['policy']['warm_fault'] = 'retain'
    with pytest.raises(hh.HaiwellQualificationError, match='retained fault storage'):
        hh._render_offline_feedback(project, native_config=config, offline_timing=timing)
    for invalid in ({}, _binding() | {'schema': 'v2'}, _binding() | {'instances': {}},
                    _binding() | {'instances': {'Belt': {}}}, _binding() | {'unknown': 42}):
        with pytest.raises(gen.DraftError):
            _render(project, config, invalid, timing)


def test_two_drives_snapshot_before_scratch_and_do_not_share_retained_state():
    from test_hub_seed_plc_contract_gen import _instance

    project, config = _configured()
    _contract(project)['policy'].update(warm_fault='retain', cold_fault='retain')
    other = _instance('Other')
    other['contract']['policy'].update(start_delay_ms=0, warm_fault='retain', cold_fault='retain')
    project['controllers'][0]['tasks'][0]['instances'].append(other)
    config['addresses'].update(OtherManual='M20', OtherAuto='M21', OtherReset='M22', OtherLocal='M23',
                               OtherRemote='M24', OtherEnable='M25', OtherTrip='M26', OtherDrive='M27',
                               OtherAlarm='M28')
    config['scratch_bits'].extend(f'M{i}' for i in range(120, 131))
    binding = _binding()
    binding['instances']['Other'] = dict(retained_fault_input='V8', retained_fault_snapshot='V9',
                                         fault_state_bit='M114', restore_pending_bit='M116')
    files = _render(project, config, binding)
    block, = hh._gpcprog().read(files['offline-retention.gpc'])['blocks']
    networks = block['networks']
    assert networks[:2] == [
        _snapshot('V6', 'V7'), _snapshot('V8', 'V9'),
    ]
    mem = _mem(config) | dict(M20=False, M21=False, M22=False, M23=False, M24=False, M25=True,
                              M26=False, M27=True, M28=True, M114=True, M116=False, V6=1, V8=0, V9=-1)
    assert _apply(networks, mem, _scan(restart='warm'), sm2=True)[:2] == (False, True)
    assert (mem['M27'], mem['M28'], mem['M114'], mem['V9']) == (False, False, False, 0)
    mem.update(V6=0, V8=1)
    assert _apply(networks, mem, _scan(restart='cold'))[:2] == (False, True)
    assert (mem['M27'], mem['M28'], mem['M114'], mem['V9']) == (False, True, True, 1)
    binding['instances']['Other']['retained_fault_input'] = 'V6'
    with pytest.raises(gen.DraftError, match='overlapping'):
        _render(project, config, binding)


@pytest.mark.parametrize('bad_mode', [False, True])
@pytest.mark.parametrize('policy', ['clear', 'retain'])
@pytest.mark.parametrize('origin', ['committed', 'standing', 'pending'])
def test_later_failed_handoff_preserves_known_fault_without_accepting_reset(bad_mode, policy, origin):
    project, config, timing = _feedback_fixture(delay=6)
    _contract(project)['policy'].update(warm_fault=policy, cold_fault='retain')
    networks = _decode(project, config, timing)
    mem = _mem(config) | {'V6': 0}
    assert _apply(networks, mem, _scan(restart='cold'), sm2=True)[:2] == (False, False)
    assert not mem['M115']
    if origin == 'committed':
        assert _apply(networks, mem, _scan(fault=True))[:2] == (False, True)
    else:
        _apply(networks, mem, _scan(manual=True))
        assert _apply(networks, mem, _scan(duration_ms=6))[:2] == (True, False)
        assert _apply(networks, mem, _scan(duration_ms=1))[:2] == (True, False)
        assert mem['V5'] == 12

    # Hand-fill the invalid mode image because the ordinary trace fixture
    # intentionally admits only off/manual/auto. A bad mode cannot consume V6.
    mem.update(SM2=False, V0=3 if bad_mode else 1, V1=1, V2=13, V6=1 if bad_mode else -3,
               X0=False, X2=False, X5=origin == 'standing')
    assert _simulate(networks, mem) == (False, origin != 'pending', 0)
    assert mem['V5'] == 0 and mem['M115']
    assert mem['V7'] == (0 if bad_mode else -3)
    assert _apply(networks, mem, _scan(fault=origin == 'pending', reset=True, manual=True))[:2] == (False, True)
    for scan in [_scan(), _scan(reset=True), _scan(), _scan(manual=True)]:
        assert _apply(networks, mem, scan)[:2] == (False, True)
        assert mem['M115'] and mem['M113']

    mem['V6'] = 0
    expected = policy == 'retain'
    assert _apply(networks, mem, _scan(restart='warm', reset=True, manual=True))[:2] == (False, expected)
    assert not mem['M115'] and mem['M113'] == expected
    assert _apply(networks, mem, _scan(reset=True, manual=True))[:2] == (False, expected)
    assert _apply(networks, mem, _scan(manual=True))[:2] == (False, expected)
