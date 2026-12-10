"""Offline Haiwell native-byte checks; these do not execute the generated ladder."""
import importlib.util
from pathlib import Path

import pytest

KIT = Path(__file__).resolve().parents[1] / 'hub/seed/haiwell-happy'
spec = importlib.util.spec_from_file_location('haiwell_native_policy_prog', KIT / 'gpcprog.py')
prog = importlib.util.module_from_spec(spec)
spec.loader.exec_module(prog)
ops = prog.gpcops


def check_network(lines, expected):
    expected = bytes.fromhex(expected)
    data = prog.build([lines])
    raw = prog.gpc.loads(data).section('program')
    assert raw == b'\xfe\xf8\x01' + expected + b'\xf9\xff'
    result = prog.read(data)
    assert result['complete'], result.get('problem')
    assert prog.compile_network(result['blocks'][0]['networks'][0], 0)[0] == expected
    return result['blocks'][0]['networks'][0]


@pytest.mark.parametrize('op, opcode', [('TON', '0b'), ('TOF', '0c'), ('TP', '0d')])
@pytest.mark.parametrize('base, flag', [('1s', '08'), ('100ms', '48'), ('10ms', '88')])
def test_timer_preset_and_base_are_separate_bit_fields(op, opcode, base, flag):
    line = f'{op} T7, K257, {base}'
    assert check_network(['LD X0', line], f'd9 00 00 {opcode} {flag} 06 42 01 01 07 3c')[1] == line
    instruction = bytes.fromhex(f'{opcode} {flag} 06 42 01 01 07 3c')
    assert ops.encode(op, ['K257', 'T7', base], prog.encode_address) == instruction
    assert ops.decode(instruction, 0, prog._fmt) == (op, ['K257', 'T7', base], 8, False)


def test_timer_address_preset_and_legacy_ld_default():
    lines = check_network(['LD X0', 'TON T9, V10'], 'd9 00 00 0b 40 06 42 0a 82 09 3c')
    assert lines[1] == 'TON T9, V10, 100ms'


@pytest.mark.parametrize('line', ['TON T0, K1, 10ms, 1s', 'CTU C0, K1, 10ms'])
def test_timer_counter_cannot_discard_extra_operands(line):
    with pytest.raises(prog.ProgramError, match='takes a target and a preset'):
        prog.compile_network(['LD X0', line], 0)


def test_d_arithmetic_and_compare_choose_widths_without_moving_following_instruction():
    check_network(['LDD>= V10, K32768', 'D.SUB V10, K-32768, V12', 'OUT M10'],
                  '0a 8c 0c 0a 82 00 80 00 00 5c 01 20 06 42 0a 82 00 80 0c 82 f3 34 45 06 00 06 42 0a 0c')
    check_network(['LD X0', 'D.ADD V0, K50000, V2'],
                  'd9 00 00 5b 01 30 06 42 00 82 50 c3 00 00 02 82 f3 34 45')
    for name in ('MOV', 'ADD', 'SUB', 'TON'):
        args = ['K65536'] + (['K0'] if name in ('ADD', 'SUB') else []) + ['T0' if name == 'TON' else 'V0']
        with pytest.raises(ops.DecodeError, match='does not fit 16 bits'):
            ops.encode(name, args, prog.encode_address)


def test_flagged_input_width_is_respected_when_reading_raw_arithmetic():
    # The generic decoder must consume all four flagged bytes even if the writer
    # would require D.ADD for a constant of this size. The next coil is independent.
    raw = bytes.fromhex('5b 00 30 06 42 00 82 00 00 01 00 02 82 f3 34 45 06 00 06 42 00 0c')
    assert prog._disassemble(raw, 0) == ('ADD V0, K65536, V2', 16, True)
    assert prog._disassemble(raw, 16) == ('OUT M0', 22, True)


def test_float_compare_can_reassemble_a_literal_requiring_more_than_six_digits():
    check_network(['LDF= 1.2345678, V0', 'OUT M0'],
                  '0a a0 03 51 06 9e 3f 00 82 06 00 06 42 00 0c')


def test_float_compare_preserves_binary32_and_positive_exponent():
    check_network(['LDF= 1.2345678, 1e+10', 'OUT M0'],
                  '0a a0 0f 51 06 9e 3f f9 02 15 50 06 00 06 42 00 0c')


@pytest.mark.parametrize('constant', ['K65536', 'K-32769'])
def test_call_rejects_literals_that_would_wrap(constant):
    with pytest.raises(prog.ProgramError, match='does not fit 16 bits'):
        prog.compile_network(['LD X0', f'CALL P2, {constant}, LV1=V9'], 0)


def test_named_call_and_mains_preserve_program_order_and_indexed_comments():
    blocks = [
        {'name': 'First', 'index': 4, 'networks': [['LD X0', 'CALL Copy, K-32768, Dest=V9'],
                                                   ['LD X1', 'OUT M0']], 'network_comments': {2: 'first'}},
        {'name': 'Copy', 'index': 1, 'kind': 'subroutine',
         'params': [{'name': 'Source'}, {'name': 'Dest', 'dir': 'out'}],
         'networks': [['LD SM0', 'MOV LV0, LV1']], 'network_comments': {1: 'copy'}},
        {'name': 'Second', 'index': 3, 'networks': [['LD M0', 'OUT Y0']], 'network_comments': {1: 'second'}},
    ]
    data = prog.build_project(blocks)
    raw = prog.gpc.loads(data).section('program')
    assert raw == bytes.fromhex(
        'fa 01 d9 00 42 2e 00 00 06 42 40 f7 41 f7 f3 34 45 fb '
        'fe f8 04 d9 00 00 9c 00 06 42 01 01 23 00 80 f5 01 22 41 f7 09 82 f3 35 45 '
        'd9 01 00 06 00 06 42 00 0c f9 f8 03 d9 00 0c 06 00 06 42 00 06 f9 ff')
    result = prog.read(data)
    assert result['complete'], result.get('problem')
    assert [(b['name'], b['network_comments']) for b in result['blocks']] == [
        ('Copy', {1: 'copy'}), ('First', {2: 'first'}), ('Second', {1: 'second'})]
    assert result['blocks'][1]['networks'][0] == ['LD X0', 'CALL P1, K-32768, LV1=V9']
    assert prog.gpc.loads(prog.build_project(result['blocks'])).section('program') == raw
