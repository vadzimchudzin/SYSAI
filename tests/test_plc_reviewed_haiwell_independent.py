"""Review native multi-instance lowering offline, not in the vendor runtime."""
import re
from itertools import product
from random import Random

import pytest

from test_plc_reviewed_haiwell import _configured, _scan, gen, gpcprog, hh


# Independently interpret decoded instructions; never obtain networks from a
# lowering helper. Missing memory and unknown instructions are errors.
_INSTRUCTION = re.compile(r'(LD|AND|OR)(<>|=|I)? ((?:SM|[MVXY])\d+)(?:, K(\d+))?')


def _decode(networks):
    program = []
    for rung in networks:
        ops = []
        for line in rung:
            if line in ('ANDB', 'ORB'):
                ops.append((line, None, None, None))
            elif line.startswith('OUT '):
                ops.append(('OUT', line[4:], None, None))
            else:
                match = _INSTRUCTION.fullmatch(line)
                assert match, line
                op, modifier, addr, constant = match.groups()
                assert (constant is not None) == (modifier in ('=', '<>')), line
                ops.append((op, addr, modifier, None if constant is None else int(constant)))
        program.append(ops)
    return program


def _execute(program, memory):
    for rung in program:
        stack = []
        for op, addr, modifier, constant in rung:
            if op == 'OUT':
                assert len(stack) == 1
                memory[addr] = stack.pop()
            elif op in ('ORB', 'ANDB'):
                a, b = stack.pop(), stack.pop()
                stack.append(a or b if op == 'ORB' else a and b)
            else:
                value = memory[addr]
                bit = (bool(value) if modifier is None else not value if modifier == 'I'
                       else value == constant if modifier == '=' else value != constant)
                if op == 'LD':
                    stack.append(bit)
                elif op == 'AND':
                    stack[-1] &= bit
                else:
                    stack[-1] |= bit
        assert not stack


def _fixture(reverse, tmp_path):
    from test_hub_seed_plc_contract_gen import _instance

    project, cfg = _configured()
    original, = project['controllers'][0]['tasks'][0]['instances']
    second = _instance('Feed')
    second['contract']['policy'].update(start_delay_ms=0, warm_fault='clear')
    second['inputs']['AutoStart'] = dict(symbol='FeedAuto', invert=True)
    second['inputs']['permits']['enable'] = dict(symbol='FeedEnable', invert=True)
    second['inputs']['faults']['trip'] = dict(symbol='FeedTrip', invert=True)
    instances = [second, original] if reverse else [original, second]
    project['controllers'][0]['tasks'][0]['instances'] = instances
    cfg['addresses'].update(FeedManual='M10', FeedAuto='M11', FeedReset='M12', FeedLocal='M13',
                            FeedRemote='M14', FeedEnable='M15', FeedTrip='M16', FeedDrive='M17', FeedAlarm='M18')
    cfg['scratch_bits'] += [f'M{i}' for i in range(200, 211)]
    files = hh.render(project, native_config=cfg)
    path = tmp_path / 'Main.gpc'
    path.write_bytes(files['Cabinet/Main.gpc'])
    data = gpcprog.read(path)
    assert data['complete']
    block, = data['blocks']
    assert block['language'] == 'LD'
    program = _decode(block['networks'])
    output_map = {i['name']: tuple(cfg['addresses'][i['results'][key]]
                  for key in ('DriveCommand', 'FaultLatched')) for i in instances}
    real_output_addresses = set(sum(output_map.values(), ()))
    assert [addr for rung in program for op, addr, _, _ in rung
            if op == 'OUT' and addr in real_output_addresses] == [
                addr for i in instances for addr in output_map[i['name']][::-1]]
    return program, instances, cfg, output_map


def _write_inputs(memory, scan, inst, addresses):
    def write(binding, value):
        if isinstance(binding, dict):
            value ^= binding['invert']
            binding = binding['symbol']
        memory[addresses[binding]] = value

    for pin, key in [('ManualStart', 'manual_start'), ('AutoStart', 'auto_start'), ('Reset', 'reset')]:
        write(inst['inputs'][pin], scan[key])
    for group in ('stops', 'permits', 'faults'):
        for label, binding in inst['inputs'][group].items():
            write(binding, scan[group][label])


def _replay(fixture, frames, memory, before_scan=None):
    program, instances, cfg, output_map = fixture
    reference = gen._validator().__globals__['run_trace']
    expected = {}
    for inst in instances:
        name = inst['name']
        trace = reference(inst['contract'], [scans[name] for _, _, scans in frames])
        assert not trace['scan_errors'] and len(trace['frames']) == len(frames)
        expected[name] = [tuple(f['outputs'][k] for k in ('drive_command', 'fault_latched'))
                          for f in trace['frames']]
    for index, (mode_word, restart_word, scans) in enumerate(frames):
        if before_scan is not None:
            before_scan(index, memory)
        memory.update(SM2=index == 0, V0=mode_word, V1=restart_word)
        for inst in instances:
            _write_inputs(memory, scans[inst['name']], inst, cfg['addresses'])
        _execute(program, memory)
        for name, outputs in output_map.items():
            assert tuple(memory[addr] for addr in outputs) == expected[name][index], (index, name, scans[name])


def _frame(mode, restart, belt, feed):
    restart_word = ('none', 'warm', 'cold').index(restart)
    # Unknown native mode words are tested as inhibited/off; the reference
    # trace schema itself rejects anything outside off/manual/auto.
    literal_mode = {1: 'manual', 2: 'auto'}.get(mode, 'off')
    return mode, restart_word, {name: _scan(mode=literal_mode, restart=restart, **kwargs)
                                for name, kwargs in [('Belt', belt), ('Feed', feed)]}


@pytest.mark.parametrize('reverse', [False, True])
def test_decoded_public_render_reference_trace_in_both_orders(tmp_path, reverse):
    fixture = _fixture(reverse, tmp_path)
    _, _, cfg, outputs = fixture
    frames = [_frame(*row) for row in [
        (1, 'cold', {'manual': True}, {}),
        (1, 'none', {'manual': True}, {'manual': True}),
        (1, 'none', {}, {}),
        (1, 'none', {'manual': True}, {'permit': False}),
        (255, 'none', {'manual': True}, {'manual': True}),
        (1, 'none', {'manual': True}, {'manual': True}),
        (1, 'none', {}, {}),
        (1, 'none', {'manual': True}, {}),
        (2, 'none', {'auto': True}, {'auto': True}),
        (2, 'none', {'auto': True}, {}),
        (2, 'none', {'auto': True}, {'auto': True}),
        (2, 'none', {'fault': True, 'reset': True}, {'auto': True}),
        (2, 'none', {'reset': True}, {'stop': True}),
        (2, 'none', {}, {'fault': True}),
        (2, 'none', {'reset': True, 'auto': True}, {'reset': True}),
        (255, 'none', {}, {'auto': True}),
        (1, 'none', {'manual': True}, {'manual': True}),
        (1, 'none', {'manual': True}, {}),
        (1, 'none', {}, {'manual': True}),
        (1, 'none', {'manual': True}, {}),
        (2, 'warm', {'auto': True}, {'reset': True, 'fault': True}),
        (2, 'none', {'auto': True}, {'reset': True}),
        (2, 'cold', {'fault': True}, {'auto': True}),
        (2, 'none', {'reset': True}, {'auto': True}),
    ]]
    rng = Random(782)
    for _ in range(750):
        def inputs():
            return dict(zip(('manual', 'auto', 'reset', 'stop', 'permit', 'fault'),
                            (bool(rng.getrandbits(1)) for _ in range(6))))
        frames.append(_frame(rng.choice([0, 1, 2, 3, 255]),
                             rng.choice(['none'] * 14 + ['warm', 'cold']), inputs(), inputs()))
    _replay(fixture, frames, dict.fromkeys(cfg['scratch_bits'] + list(sum(outputs.values(), ())), True))


@pytest.mark.parametrize('restart', ['warm', 'cold'])
def test_decoded_restart_discards_arbitrary_old_instance_images(tmp_path, restart):
    fixture = _fixture(restart == 'warm', tmp_path)
    _, instances, cfg, output_map = fixture
    frames = [_frame(*row) for row in [
        (1, 'cold', {}, {}),
        (2, restart, {'auto': True, 'reset': True, 'fault': True}, {'auto': True}),
        (2, 'none', {'reset': True}, {'auto': True}),
        (2, 'none', {}, {}),
        (2, 'none', {'reset': True}, {'auto': True}),
        (2, 'none', {}, {}),
        (2, 'none', {'auto': True}, {'stop': True}),
    ]]
    # Poison each eight-bit prior state and its two outputs independently
    # of the policy trace. Per-instance complements catch cross-instance reads.
    pair = []
    for i, inst in enumerate(instances):
        pair.append(cfg['scratch_bits'][i * 11 + 3:(i + 1) * 11] + list(output_map[inst['name']]))
    # Use the same comparison as the normal trace, injecting just before the
    # second scan, so warm can be compared to the cold-initialized reference.
    for bits in product((False, True), repeat=10):
        mem = dict.fromkeys(cfg['scratch_bits'] + list(sum(output_map.values(), ())), False)
        poison = dict(zip(pair[0] + pair[1], bits + tuple(not bit for bit in bits)))

        def before_scan(index, memory):
            if index == 1:
                memory.update(poison)

        _replay(fixture, frames, mem, before_scan=before_scan)


@pytest.mark.parametrize('stale_command', [True, False], ids=['stale-command', 'stale-ready'])
def test_missing_initial_restart_would_keep_drive_commands_off_with_dirty_memory(tmp_path, stale_command):
    program, instances, cfg, output_map = _fixture(False, tmp_path)
    memory = dict.fromkeys(cfg['scratch_bits'] + list(sum(output_map.values(), ())), False)
    # Deliberately violate the external restart precondition. Exercise both
    # keeping a stale command and producing a new command from stale readiness.
    memory.update(SM2=True, V0=1, V1=0, M103=True, M108=not stale_command,
                  M110=True, M210=True, Y0=stale_command)
    for inst in instances:
        _write_inputs(memory, _scan(manual=not stale_command and inst['name'] == 'Belt'),
                      inst, cfg['addresses'])
    _execute(program, memory)
    observed = {name: memory[outputs[0]] for name, outputs in output_map.items()}
    assert observed == {'Belt': False, 'Feed': False}, observed


@pytest.mark.parametrize('restart_word', [1, 2], ids=['warm', 'cold'])
def test_enter_run_waits_for_coherent_restart_and_fresh_start(tmp_path, restart_word):
    program, instances, cfg, outputs = _fixture(True, tmp_path)
    memory = dict.fromkeys(cfg['scratch_bits'] + list(sum(outputs.values(), ())), True)
    for index, (first_run, mode, restart, start, expected) in enumerate([
        (True, 1, 0, True, False),            # Dirty arming and output bits.
        (False, 1, 3, False, False),         # Unknown restart is not accepted.
        (False, 1, 0, True, False),
        (False, 255, restart_word, True, False),  # Invalid Mode cannot arm.
        (False, 1, 0, False, False),
        (False, 1, 0, True, False),          # A fresh edge alone is not enough.
        (False, 1, restart_word, True, False),
        (False, 1, 0, True, False),          # Held through restart.
        (False, 1, 0, False, False),
        (False, 1, 0, True, True),
        (True, 1, 0, True, False),           # A second RUN clears arming again.
        (False, 1, 0, False, False),
        (False, 1, 0, True, False),
        (True, 1, restart_word, True, False), # Explicit restart on first RUN scan.
        (False, 1, 0, True, False),
        (False, 1, 0, False, False),
        (False, 1, 0, True, True),
    ]):
        memory.update(SM2=first_run, V0=mode, V1=restart)
        for inst in instances:
            _write_inputs(memory, _scan(manual=start), inst, cfg['addresses'])
        _execute(program, memory)
        assert {name: memory[drive] for name, (drive, _) in outputs.items()} == {
            'Belt': expected, 'Feed': expected,
        }, index


def test_native_arming_requires_its_own_reserved_bit():
    project, cfg = _configured()
    cfg['scratch_bits'].pop()
    with pytest.raises(gen.DraftError, match='11 M bits per instance'):
        hh.render(project, native_config=cfg)
