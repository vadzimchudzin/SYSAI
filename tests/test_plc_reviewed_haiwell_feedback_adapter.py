"""Private feedback adapter readback and reference trace checks, not vendor execution."""
import json
from random import Random

import pytest

from test_plc_reviewed_haiwell import _scan
from test_plc_reviewed_haiwell_timing import _apply, _contract, _fixture, _memory
import plccontractgen as gen
import plcreviewedhaiwell as hh


def _feedback_fixture(delay=0, timeout=13):
    project, config, timing = _fixture(delay)
    inst = project['controllers'][0]['tasks'][0]['instances'][0]
    inst['fb_type'] = 'FB_Lift'
    _contract(project).update(family='bucket-elevator', profile='single_drive_feedback')
    _contract(project)['policy']['feedback_timeout_ms'] = timeout
    inst['inputs']['Feedback'] = dict(symbol='BeltFeedback', invert=True)
    config['addresses']['BeltFeedback'] = 'M3'
    timing['schema'] = 'sysai.haiwell.offline-feedback.v1'
    if not delay:
        timing['instances']['Belt'] = {}
    timing['instances']['Belt'].update(monitor_bit='M112', feedback_remaining_ms_word='V5')
    return project, config, timing


def _render(project, config, timing):
    return hh._render_offline_feedback(project, native_config=config, offline_timing=timing)


def _decoded(project, config, timing):
    files = _render(project, config, timing)
    assert set(files) == {'offline-feedback.gpc', 'offline-feedback.json'}
    manifest = json.loads(files['offline-feedback.json'])
    assert manifest['status'] == 'offline_proof'
    assert manifest['offline_timing'] == timing
    assert manifest['elapsed_ms_range'] == [1, 32767]
    assert manifest['requires_coherent_injected_elapsed'] is True
    for key in ('compiled', 'engineering_qualified', 'deployment_approved', 'native_clock_qualified'):
        assert manifest[key] is False
    reopened = hh._gpcprog().read(files['offline-feedback.gpc'])
    assert reopened['complete']
    block, = reopened['blocks']
    assert (block['kind'], block['language']) == ('main', 'LD')
    assert block['networks'][0] == ['LD SM0', 'MOV V2, V3']
    return block['networks']


def _step(networks, mem, feedback=False, sm2=False, **inputs):
    mem['M3'] = not feedback
    return _apply(networks, mem, _scan(**inputs), sm2=sm2)[:2]


@pytest.mark.parametrize('delay,timeout', [(0, 1), (0, 13), (7, 13), (32767, 32767)])
def test_exact_deadlines_dropout_and_reset_hold(delay, timeout):
    project, config, timing = _feedback_fixture(delay, timeout)
    networks = _decoded(project, config, timing)
    mem = _memory(config) | {'V5': 32767}
    assert _step(networks, mem, restart='cold', sm2=True) == (False, False)
    assert mem['V5'] == 0
    assert _step(networks, mem, manual=True, duration_ms=32767) == (not delay, False)
    if delay:
        assert _step(networks, mem, duration_ms=delay) == (True, False)
    assert mem['V5'] == 0
    if timeout > 1:
        assert _step(networks, mem, duration_ms=timeout - 1) == (True, False)
        assert mem['V5'] == 1
    assert _step(networks, mem, feedback=True, duration_ms=1) == (True, False)
    assert mem['V5'] == 0
    if timeout > 1:
        assert _step(networks, mem, duration_ms=timeout - 1) == (True, False)
    assert _step(networks, mem, reset=True, duration_ms=1) == (False, True)
    assert mem['V5'] == 0
    assert _step(networks, mem, reset=True, manual=True, feedback=True) == (False, True)
    assert _step(networks, mem, manual=True) == (False, True)
    assert _step(networks, mem, reset=True, manual=True) == (False, False)
    assert _step(networks, mem, manual=True) == (False, False)
    assert _step(networks, mem, manual=True) == (False, False)
    assert _step(networks, mem) == (False, False)
    assert _step(networks, mem, manual=True) == (not delay, False)


@pytest.mark.parametrize('inhibit', [dict(stop=True), dict(permit=False), dict(fault=True),
                                     dict(mode='auto'), dict(restart='warm'), dict(sm2=True)])
def test_inhibit_precedes_feedback_timeout(inhibit):
    project, config, timing = _feedback_fixture()
    networks = _decoded(project, config, timing)
    mem = _memory(config) | {'V5': 0}
    _step(networks, mem, restart='warm', sm2=True)
    _step(networks, mem, manual=True)
    assert _step(networks, mem, duration_ms=13, **inhibit) == (False, inhibit.get('fault', False))
    assert mem['V5'] == 0


@pytest.mark.parametrize('duration', [0, 0x8000, 0xffff])
def test_invalid_elapsed_decommands_and_does_not_latch_a_guessed_timeout(duration):
    project, config, timing = _feedback_fixture()
    networks = _decoded(project, config, timing)
    mem = _memory(config) | {'V5': 0}
    _step(networks, mem, restart='warm', sm2=True)
    _step(networks, mem, manual=True)
    _step(networks, mem, duration_ms=12)
    assert _step(networks, mem, duration_ms=duration) == (False, False)
    assert mem['V5'] == 0
    assert _step(networks, mem, manual=True) == (False, False)
    assert _step(networks, mem) == (False, False)
    assert _step(networks, mem, manual=True) == (True, False)
    assert _step(networks, mem, duration_ms=duration, fault=True) == (False, True)


def test_decoded_combined_policy_matches_randomized_reference_trace():
    delay, timeout = 6, 13
    project, config, timing = _feedback_fixture(delay, timeout)
    networks = _decoded(project, config, timing)
    rng = Random(805)
    scans = [_scan(restart='cold') | {'feedback': False}]
    for _ in range(1200):
        scans.append(_scan(mode=rng.choice(['manual'] * 20 + ['auto', 'off']),
                           restart=rng.choice(['none'] * 70 + ['warm', 'cold']),
                           duration_ms=rng.choice([1, 2, 6, 12, 13, 32767]),
                           manual=rng.random() < .4, auto=rng.random() < .5,
                           reset=rng.random() < .1, stop=rng.random() < .05,
                           permit=rng.random() > .05, fault=rng.random() < .03)
                     | {'feedback': rng.random() < .4})
    ref = gen._validator().__globals__['run_trace'](_contract(project), scans)
    assert not ref['scan_errors']
    mem = _memory(config) | {'V5': 32767}
    for i, (scan, frame) in enumerate(zip(scans, ref['frames'], strict=True)):
        mem['M3'] = not scan['feedback']
        drive, fault, delay_left = _apply(networks, mem, scan, sm2=i == 0)
        assert (drive, fault) == (frame['outputs']['drive_command'], frame['outputs']['fault_latched']), i
        state = frame['state']
        assert delay_left == (delay - state['start_elapsed_ms'] if state['phase'] == 'start_delay' else 0), i
        absent = state['feedback_elapsed_ms']
        assert mem['V5'] == (timeout - absent if absent else 0), i


@pytest.mark.parametrize('field,address', [('monitor_bit', 'M100'), ('monitor_bit', 'M111'),
                                          ('feedback_remaining_ms_word', 'V2'),
                                          ('feedback_remaining_ms_word', 'V3'),
                                          ('feedback_remaining_ms_word', 'V4'),
                                          ('feedback_remaining_ms_word', 'V1')])
def test_exclusive_scratch(field, address):
    project, config, timing = _feedback_fixture(delay=7)
    timing['instances']['Belt'][field] = address
    with pytest.raises(gen.DraftError, match='overlapping'):
        _render(project, config, timing)


def test_feedback_stays_private_and_requires_exact_bindings_and_policy():
    project, config, timing = _feedback_fixture()
    with pytest.raises(hh.HaiwellQualificationError, match='feedback timeout'):
        hh.render(project, native_config=config)
    with pytest.raises(gen.DraftError, match='binding schema'):
        _render(project, config, timing | {'schema': 'haiwell-offline-start-delay-v1'})
    with pytest.raises(gen.DraftError, match='exactly these fields'):
        _render(project, config, timing | {'compiled': True})
    with pytest.raises(gen.DraftError, match='cover exactly'):
        _render(project, config, timing | {'instances': {}})
    with pytest.raises(gen.DraftError, match='exactly these fields'):
        _render(project, config, timing | {'instances': {'Belt': {'monitor_bit': 'M112'}}})
    for key in ('warm_fault', 'cold_fault'):
        _contract(project)['policy'][key] = 'retain'
        with pytest.raises(hh.HaiwellQualificationError, match='retained fault'):
            _render(project, config, timing)
        _contract(project)['policy'][key] = 'clear'
    _contract(project)['policy']['feedback_timeout_ms'] = 32768
    with pytest.raises(hh.HaiwellQualificationError, match='signed word limit'):
        _render(project, config, timing)
    for timeout in (0, None):
        _contract(project)['policy']['feedback_timeout_ms'] = timeout
        with pytest.raises(gen.DraftError, match='feedback_timeout_ms'):
            _render(project, config, timing)


def test_below_deadline_reset_clears_timer_and_physical_fault_wins_on_restart():
    project, config, timing = _feedback_fixture()
    networks = _decoded(project, config, timing)
    mem = _memory(config) | {'V5': 32767}
    _step(networks, mem, restart='cold', sm2=True)
    _step(networks, mem, manual=True)
    assert _step(networks, mem, duration_ms=11) == (True, False)
    assert _step(networks, mem, duration_ms=1, reset=True) == (False, False)
    assert mem['V5'] == 0
    assert _step(networks, mem, manual=True) == (False, False)
    assert _step(networks, mem) == (False, False)
    assert _step(networks, mem, manual=True) == (True, False)
    assert _step(networks, mem, duration_ms=32767, restart='warm', reset=True, fault=True) == (False, True)
    assert mem['V5'] == 0
    assert _step(networks, mem, restart='cold', manual=True) == (False, False)
    assert _step(networks, mem, manual=True) == (False, False)


def test_binding_schema_requires_feedback_but_allows_delay_only_and_untimed_peers():
    from test_hub_seed_plc_contract_gen import _instance

    project, config, timing = _feedback_fixture()
    task = project['controllers'][0]['tasks'][0]
    for name, delay, offset in [('Auger', 7, 200), ('Gate', 0, 300)]:
        inst = _instance(name)
        inst['contract']['policy'].update(warm_fault='clear', start_delay_ms=delay)
        task['instances'].append(inst)
        config['scratch_bits'].extend(f'M{i}' for i in range(offset, offset + 11))
        for i, pin in enumerate(('Manual', 'Auto', 'Reset', 'Local', 'Remote', 'Enable', 'Trip', 'Drive', 'Alarm')):
            config['addresses'][name + pin] = f'M{offset + 20 + i}'
    timing['instances']['Auger'] = dict(eligible_bit='M211', remaining_ms_word='V6')
    networks = _decoded(project, config, timing)
    assert sum('V2' in line.replace(',', '').split() for rung in networks for line in rung) == 1
    memory = _memory(config) | {'V5': 32767, 'V6': 32767}
    for label, addr in config['addresses'].items():
        if label.startswith(('Auger', 'Gate')):
            memory[addr] = label.endswith('Enable')
    _step(networks, memory, restart='cold', sm2=True)
    memory.update(M220=True, M320=True)
    assert _step(networks, memory, manual=True) == (True, False)
    assert [memory['M227'], memory['M327'], memory['V6']] == [False, True, 7]
    assert _step(networks, memory, duration_ms=7) == (True, False)
    assert [memory['M227'], memory['M327'], memory['V6']] == [True, True, 0]
    assert _step(networks, memory, duration_ms=0) == (False, False)
    assert [memory['M227'], memory['M327']] == [False, True]
    timing['instances']['Gate'] = {}
    with pytest.raises(gen.DraftError, match='cover exactly'):
        _render(project, config, timing)
    task['instances'].pop(0)
    with pytest.raises(gen.DraftError, match='requires at least one feedback'):
        _render(project, config, timing)


@pytest.mark.parametrize('stale', [1, 32767, 0x8000, 0xffff])
def test_entry_guard_discards_dirty_feedback_state_until_explicit_restart(stale):
    project, config, timing = _feedback_fixture(timeout=13)
    networks = _decoded(project, config, timing)
    # Model a dirty previous command and armed bit, but no standing fault.
    mem = _memory(config) | {'V5': stale, 'M2': False, 'M112': True}
    assert _step(networks, mem, sm2=True, duration_ms=32767) == (False, False)
    assert (mem['V5'], mem['M112']) == (0, False)
    assert _step(networks, mem, manual=True, duration_ms=32767) == (False, False)
    assert _step(networks, mem, restart='warm') == (False, False)
    # The start image sets the command but does not count toward timeout.
    assert _step(networks, mem, manual=True, duration_ms=32767) == (True, False)
    assert (mem['V5'], mem['M112']) == (0, False)
    assert _step(networks, mem, duration_ms=12) == (True, False)
    assert (mem['V5'], mem['M112']) == (1, True)
    assert _step(networks, mem, duration_ms=1) == (False, True)


@pytest.mark.parametrize('port', ['V0', 'V1'], ids=['mode', 'restart'])
@pytest.mark.parametrize('raw', [3, 32767, 0x8000, 0xffff])
def test_invalid_control_words_decommand_without_running_feedback_timer(port, raw):
    from test_plc_reviewed_haiwell_timing import _simulate

    project, config, timing = _feedback_fixture(timeout=13)
    networks = _decoded(project, config, timing)
    mem = _memory(config) | {'V5': 0}
    _step(networks, mem, restart='warm', sm2=True)
    _step(networks, mem, manual=True)
    assert _step(networks, mem, duration_ms=12) == (True, False)
    mem.update({port: raw, 'V2': 1})
    assert _simulate(networks, mem)[:2] == (False, False)
    assert (mem['V5'], mem['M112']) == (0, False)


@pytest.mark.parametrize('field,address,error', [
    ('monitor_bit', 'M3', 'overlapping'),  # alias the feedback input itself
    ('monitor_bit', 'V5', 'canonical'),
    ('feedback_remaining_ms_word', 'M112', 'canonical'),
    ('feedback_remaining_ms_word', 'V5.0', 'canonical'),
])
def test_feedback_storage_rejects_input_alias_and_wrong_address_kind(field, address, error):
    project, config, timing = _feedback_fixture()
    timing['instances']['Belt'][field] = address
    with pytest.raises(gen.DraftError, match=error):
        _render(project, config, timing)


@pytest.mark.parametrize('inverted', [False, True])
def test_feedback_contact_polarity_determines_presence_at_deadline(inverted):
    project, config, timing = _feedback_fixture(timeout=1)
    inst = project['controllers'][0]['tasks'][0]['instances'][0]
    inst['inputs']['Feedback']['invert'] = inverted
    networks = _decoded(project, config, timing)
    mem = _memory(config) | {'V5': 32767, 'M3': inverted}
    assert _apply(networks, mem, _scan(restart='warm'), sm2=True)[:2] == (False, False)
    assert _apply(networks, mem, _scan(manual=True))[:2] == (True, False)
    mem['M3'] = not inverted
    assert _apply(networks, mem, _scan(duration_ms=1))[:2] == (True, False)
    mem['M3'] = inverted
    assert _apply(networks, mem, _scan(duration_ms=1))[:2] == (False, True)
