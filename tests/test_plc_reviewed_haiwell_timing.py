"""Decoded LD versus the reviewed reference; never vendor timing qualification."""
import json
import operator
from random import Random
import re

import pytest

from test_plc_reviewed_haiwell import _configured, _scan
from test_hub_seed_plc_contract_gen import _instance
import plccontractgen as gen
import plcreviewedhaiwell as hh


COMPARE = {'=': operator.eq, '<>': operator.ne, '>': operator.gt, '>=': operator.ge}


def _fixture(delay=13):
    project, config = _configured()
    _contract(project)['policy']['start_delay_ms'] = delay
    timing = dict(schema='haiwell-offline-start-delay-v1', elapsed_ms_input='V2', elapsed_ms_snapshot='V3',
                  instances={'Belt': dict(eligible_bit='M111', remaining_ms_word='V4')})
    return project, config, timing


def _contract(project):
    return project['controllers'][0]['tasks'][0]['instances'][0]['contract']


def _render(project, config, timing):
    return hh._render_offline_start_delay(project, native_config=config, offline_timing=timing)


def _decoded(project, config, timing):
    files = _render(project, config, timing)
    assert set(files) == {'offline-start-delay.gpc', 'offline-start-delay.json'}
    manifest = json.loads(files['offline-start-delay.json'])
    assert manifest['status'] == 'offline_proof'
    for key in ('compiled', 'deployment_approved', 'engineering_qualified', 'native_clock_qualified'):
        assert manifest[key] is False
    assert manifest['offline_timing'] == timing
    reopened = hh._gpcprog().read(files['offline-start-delay.gpc'])
    assert reopened['complete']
    block, = reopened['blocks']
    assert (block['kind'], block['language']) == ('main', 'LD')
    networks = block['networks']
    assert networks[0] == ['LD SM0', 'MOV V2, V3']
    assert sum('V2' in line.replace(',', '').split() for rung in networks for line in rung) == 1
    assert sum(line == 'OUT Y0' for rung in networks for line in rung) == 1
    return networks


def _word(val):
    # Interpret an encoded raw V word as signed 16-bit.
    assert -32768 <= val <= 65535
    return val if val < 32768 else val - 65536


def _simulate(networks, mem):
    """Evaluate only the operators in decoded proof bytes; assert safe arithmetic."""
    def value(operand):
        return int(operand[1:]) if operand.startswith('K') else _word(mem[operand])

    for rung in networks:
        stack = []
        for instr in rung:
            op, *args = instr.replace(',', '').split()
            if op in ('ANDB', 'ORB'):
                right, left = stack.pop(), stack.pop()
                stack.append((left and right) if op == 'ANDB' else (left or right))
            elif op in ('MOV', 'SUB', 'OUT'):
                assert len(stack) == 1
                condition = stack.pop()
                if op == 'OUT':
                    mem[args[0]] = condition
                elif condition:
                    result = value(args[0]) if op == 'MOV' else value(args[0]) - value(args[1])
                    assert -32768 <= result <= 32767
                    if op == 'SUB':
                        assert 0 < result < value(args[0])
                    mem[args[-1]] = result
            else:
                branch, suffix = re.fullmatch(r'(LD|AND|OR)(I|<>|>=|=|>)?', op).groups()
                if suffix in COMPARE:
                    bit = COMPARE[suffix](*map(value, args))
                else:
                    bit = bool(mem[args[0]]) != (suffix == 'I')
                if branch == 'LD':
                    stack.append(bit)
                elif branch == 'AND':
                    stack[-1] = stack[-1] and bit
                else:
                    stack[-1] = stack[-1] or bit
        assert stack == []
    return mem['Y0'], mem['M2'], mem['V4']


def _memory(config):
    return dict.fromkeys(config['scratch_bits'], True) | dict(SM0=True, Y0=True, M2=True, V4=32767)


def _apply(networks, mem, scan, *, sm2=False):
    mem.update(SM2=sm2, V0={'off': 0, 'manual': 1, 'auto': 2}[scan['mode']],
               V1={'none': 0, 'warm': 1, 'cold': 2}[scan['restart']], V2=scan['duration_ms'],
               X0=not scan['manual_start'], X1=scan['auto_start'], X2=not scan['reset'],
               X3=not scan['stops']['local'], X4=scan['stops']['remote'],
               X5=scan['faults']['trip'], M1=scan['permits']['enable'])
    return _simulate(networks, mem)


@pytest.mark.parametrize('limit', [1, 13, 32767])
def test_decoded_countdown_matches_reference_on_exact_and_overshot_deadlines(limit):
    project, config, timing = _fixture(limit)
    networks = _decoded(project, config, timing)
    scans = [_scan(restart='cold'), _scan(manual=True, duration_ms=32767)]
    if limit > 1:
        scans.append(_scan(duration_ms=limit - 1))
    scans.extend([_scan(duration_ms=1), _scan(stop=True), _scan(), _scan(manual=True),
                  _scan(duration_ms=32767), _scan(restart='warm'),
                  _scan(manual=True), _scan(fault=True, reset=True, duration_ms=32767),
                  _scan(reset=True), _scan(), _scan(reset=True)])
    rng = Random(3401)
    for _ in range(750):
        scans.append(_scan(mode=rng.choice(['manual'] * 7 + ['auto', 'off']),
                           restart=rng.choice(['none'] * 40 + ['cold', 'warm']),
                           duration_ms=rng.choice([1, 4, 8, 17, 32766, 32767]),
                           manual=rng.random() < .45, auto=rng.random() < .45,
                           reset=rng.random() < .06, stop=rng.random() < .05,
                           permit=rng.random() > .03, fault=rng.random() < .025))
    ref = gen._validator().__globals__['run_trace'](_contract(project), scans)
    assert ref['scan_errors'] == []
    memory = _memory(config)
    for i, (scan, frame) in enumerate(zip(scans, ref['frames'], strict=True)):
        drive, fault, remaining = _apply(networks, memory, scan, sm2=i == 0)
        assert (drive, fault) == (frame['outputs']['drive_command'], frame['outputs']['fault_latched']), i
        state = frame['state']
        assert remaining == (limit - state['start_elapsed_ms'] if state['phase'] == 'start_delay' else 0), i


@pytest.mark.parametrize('inhibit', [dict(stop=True), dict(fault=True), dict(permit=False), dict(reset=True),
                                     dict(mode='auto'), dict(restart='warm')])
def test_current_inhibit_wins_on_deadline(inhibit):
    project, config, timing = _fixture()
    networks = _decoded(project, config, timing)
    mem = _memory(config)
    assert _apply(networks, mem, _scan(restart='cold'), sm2=True) == (False, False, 0)
    assert _apply(networks, mem, _scan(manual=True, duration_ms=32767)) == (False, False, 13)
    assert _apply(networks, mem, _scan(duration_ms=13, **inhibit)) == (False, bool(inhibit.get('fault')), 0)


@pytest.mark.parametrize('raw_invalid', [0, -1, 0x8000, 0xFFFF])
def test_invalid_elapsed_cancels_and_needs_valid_readiness_and_fresh_start(raw_invalid):
    project, config, timing = _fixture()
    networks = _decoded(project, config, timing)
    mem = _memory(config)
    _apply(networks, mem, _scan(restart='warm'), sm2=True)
    assert _apply(networks, mem, _scan(manual=True)) == (False, False, 13)
    assert _apply(networks, mem, _scan(duration_ms=raw_invalid)) == (False, False, 0)
    assert _apply(networks, mem, _scan(manual=True)) == (False, False, 0)
    assert _apply(networks, mem, _scan()) == (False, False, 0)
    assert _apply(networks, mem, _scan(manual=True)) == (False, False, 13)
    assert _apply(networks, mem, _scan(duration_ms=13)) == (True, False, 0)
    assert _apply(networks, mem, _scan(duration_ms=raw_invalid, fault=True)) == (False, True, 0)


def test_enter_run_cancels_pending_and_cannot_arm_from_start_or_elapsed():
    project, config, timing = _fixture()
    networks = _decoded(project, config, timing)
    mem = _memory(config)
    _apply(networks, mem, _scan(restart='warm'), sm2=True)
    assert _apply(networks, mem, _scan(manual=True)) == (False, False, 13)
    assert _apply(networks, mem, _scan(manual=True, duration_ms=13), sm2=True) == (False, False, 0)
    assert _apply(networks, mem, _scan(duration_ms=32767)) == (False, False, 0)
    assert _apply(networks, mem, _scan(restart='cold', manual=True)) == (False, False, 0)
    assert _apply(networks, mem, _scan(manual=True)) == (False, False, 0)
    assert _apply(networks, mem, _scan()) == (False, False, 0)
    assert _apply(networks, mem, _scan(manual=True)) == (False, False, 13)


@pytest.mark.parametrize(('key', 'address'), [('elapsed_ms_input', 'V0'), ('elapsed_ms_input', 'V4'),
                                             ('elapsed_ms_snapshot', 'V2'), ('elapsed_ms_snapshot', 'V4'),
                                             ('eligible_bit', 'M100'), ('remaining_ms_word', 'V1')])
def test_reserves_all_new_memory_against_existing_and_timing_bindings(key, address):
    project, config, timing = _fixture()
    target = timing if key in timing else timing['instances']['Belt']
    target[key] = address
    with pytest.raises(gen.DraftError, match='overlapping'):
        _render(project, config, timing)


def test_timing_binding_is_explicit_and_does_not_unlock_public_renderer():
    project, config, timing = _fixture()
    with pytest.raises(hh.HaiwellQualificationError, match='current-scan elapsed'):
        hh.render(project, native_config=config)
    with pytest.raises(gen.DraftError, match='exactly these fields'):
        _render(project, config, timing | {'native_clock_qualified': True})
    with pytest.raises(gen.DraftError, match='exactly the nonzero start delays'):
        _render(project, config, timing | {'instances': {}})
    with pytest.raises(gen.DraftError, match='binding schema'):
        _render(project, config, timing | {'schema': 'haiwell-binding-v1'})
    _contract(project)['policy']['start_delay_ms'] = 32768
    with pytest.raises(hh.HaiwellQualificationError, match='signed word limit'):
        _render(project, config, timing)
    _contract(project)['policy'].update(start_delay_ms=10, cold_fault='retain')
    with pytest.raises(hh.HaiwellQualificationError, match='retained fault'):
        _render(project, config, timing)
    inst = _instance('Belt', feedback=True)
    inst['contract']['policy']['warm_fault'] = 'clear'
    project['controllers'][0]['tasks'][0]['instances'][0] = inst
    with pytest.raises(hh.HaiwellQualificationError, match='feedback timeout'):
        _render(project, config, timing)


def test_mixed_instances_share_only_one_elapsed_snapshot():
    project, config, timing = _fixture()
    task = project['controllers'][0]['tasks'][0]
    for name, delay, offset in [('Lift', 5, 120), ('AuxDriveUnit', 0, 140)]:
        inst = _instance(name)
        inst['contract']['policy'].update(warm_fault='clear', start_delay_ms=delay)
        task['instances'].append(inst)
        config['scratch_bits'].extend(f'M{i}' for i in range(offset, offset + 11))
        for n, pin in enumerate(('Manual', 'Auto', 'Reset', 'Local', 'Remote', 'Enable', 'Trip', 'Drive', 'Alarm')):
            config['addresses'][name + pin] = f'M{offset + 100 + n * 100}'
    timing['instances']['Lift'] = dict(eligible_bit='M131', remaining_ms_word='V5')
    networks = _decoded(project, config, timing)
    mem = _memory(config)
    mem['V5'] = 32767
    for label, address in config['addresses'].items():
        if label.startswith(('Lift', 'AuxDriveUnit')):
            mem[address] = label.endswith('Enable')
    _apply(networks, mem, _scan(restart='warm'), sm2=True)
    for name in ('Lift', 'AuxDriveUnit'):
        mem[config['addresses'][name + 'Manual']] = True
    assert _apply(networks, mem, _scan(manual=True, duration_ms=32767)) == (False, False, 13)
    assert (mem[config['addresses']['LiftDrive']], mem['V5']) == (False, 5)
    assert mem[config['addresses']['AuxDriveUnitDrive']] is True
    assert _apply(networks, mem, _scan(duration_ms=5)) == (False, False, 8)
    assert (mem[config['addresses']['LiftDrive']], mem['V5']) == (True, 0)
    assert _apply(networks, mem, _scan(duration_ms=8)) == (True, False, 0)
    assert mem[config['addresses']['LiftDrive']] is True
    assert mem[config['addresses']['AuxDriveUnitDrive']] is True

    assert _apply(networks, mem, _scan(duration_ms=0)) == (False, False, 0)
    assert (mem[config['addresses']['LiftDrive']], mem['V5']) == (False, 0)
    assert mem[config['addresses']['AuxDriveUnitDrive']] is True

    timing['instances']['Lift']['remaining_ms_word'] = timing['instances']['Belt']['remaining_ms_word']
    with pytest.raises(gen.DraftError, match='overlapping'):
        _render(project, config, timing)


@pytest.mark.parametrize('binding', [None, {'eligible_bit': 'M111'},
                                   {'eligible_bit': 'M111', 'remaining_ms_word': 'V4', 'extra': True}])
def test_private_timing_rejects_malformed_instance_bindings(binding):
    project, config, timing = _fixture()
    timing['instances']['Belt'] = binding
    with pytest.raises(gen.DraftError, match='exactly these fields'):
        _render(project, config, timing)


def test_inverted_auto_start_requires_a_fresh_edge_in_selected_mode():
    project, config, timing = _fixture()
    inst = project['controllers'][0]['tasks'][0]['instances'][0]
    inst['inputs']['AutoStart'] = dict(symbol='BeltAuto', invert=True)
    networks = _decoded(project, config, timing)
    mem = _memory(config)

    def step(*, asserted, **kwargs):
        return _apply(networks, mem, _scan(mode='auto', auto=not asserted, **kwargs))

    assert step(asserted=True, restart='warm') == (False, False, 0)
    assert step(asserted=True, duration_ms=13) == (False, False, 0)
    assert step(asserted=False) == (False, False, 0)
    assert step(asserted=True, duration_ms=13) == (False, False, 13)
    assert step(asserted=True, duration_ms=13) == (True, False, 0)
