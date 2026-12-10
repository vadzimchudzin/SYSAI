"""Synthetic instruction-byte regressions, not PLC timing or preset validation."""
import importlib.util
import struct
from pathlib import Path

import pytest


_spec = importlib.util.spec_from_file_location(
    "haiwell_timer_test_gpcprog",
    Path(__file__).resolve().parents[1] / "hub/seed/haiwell-happy/gpcprog.py",
)
gpcprog = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gpcprog)
gpcops = gpcprog.gpcops

TIMERS = [("TON", 0x0B), ("TOF", 0x0C), ("TP", 0x0D)]
BASES = [("1s", 0x00), ("100ms", 0x40), ("10ms", 0x80)]


def _rung(op, target, preset, *extra):
    code, *_ = gpcprog.compile_network(["LD M0", (op, target, preset, *extra)], 0)
    assert code[:3] == bytes.fromhex("d9 00 0c")
    return code[3:]


def _native(op, *operands):
    return gpcops.encode(op, list(operands), gpcprog.encode_address)


@pytest.mark.parametrize("op,opcode", TIMERS)
@pytest.mark.parametrize("base,flags", BASES)
@pytest.mark.parametrize("preset,word,k_flag", [("K257", 257, 8), ("V3", 0x8203, 0)])
def test_timer_bytes_and_decode_for_rung_and_native_enable(op, opcode, base, flags, preset, word, k_flag):
    # Rung IL lists target before preset. Native box syntax lists preset before target.
    rung_bytes = struct.pack("<BBHHH", opcode, flags | k_flag, 0x4206, word, 0x3C07)
    code = _rung(op, "T7", preset, base)
    assert code == rung_bytes
    assert gpcprog._disassemble(code, 0) == (f"{op} T7, {preset}, {base}", 8, True)

    native_bytes = struct.pack("<BBHHH", opcode, flags | k_flag, 0x0C04, word, 0x3C07)
    code = _native(op, "EN=M4", preset, "T7", base)
    assert code == native_bytes
    assert gpcops.decode(code, 0, gpcprog._fmt) == (op, ["EN=M4", preset, "T7", base], 8, False)
    assert gpcprog._disassemble(code, 0) == (f"{op} EN=M4, {preset}, T7, {base}", 8, True)


@pytest.mark.parametrize("op,opcode", TIMERS)
def test_rung_default_is_encoded_100ms(op, opcode):
    code = _rung(op, "T0", "K1")
    assert code == bytes([opcode]) + bytes.fromhex("48 06 42 01 00 00 3c")
    assert gpcprog._disassemble(code, 0)[0] == f"{op} T0, K1, 100ms"


@pytest.mark.parametrize("op,opcode", TIMERS)
@pytest.mark.parametrize("timer", [251, 252, 253, 254, 255, 256])
@pytest.mark.parametrize("base,flags", BASES)
def test_special_timer_address_does_not_change_encoded_base(op, opcode, timer, base, flags):
    # Catalogue p.19 documents a 1 ms effective base for T252–T255.
    # The byte field and decoder still describe the *encoded* selection, even there.
    code = _rung(op, f"T{timer}", "K15", base)
    assert code == struct.pack("<BBHHH", opcode, flags | 8, 0x4206, 15, 0x3C00 + timer)
    assert gpcprog._disassemble(code, 0)[0] == f"{op} T{timer}, K15, {base}"


@pytest.mark.parametrize("op,_opcode", TIMERS)
@pytest.mark.parametrize("target", ["T0", "T252", "T255"])
def test_literal_1ms_is_not_an_encodable_base(op, _opcode, target):
    with pytest.raises(gpcprog.ProgramError, match="time base"):
        _rung(op, target, "K15", "1ms")
    with pytest.raises(gpcops.DecodeError, match="takes 2 operand"):
        _native(op, "EN=M4", "K15", target, "1ms")


@pytest.mark.parametrize("op,_opcode", TIMERS)
@pytest.mark.parametrize("literal,word,signed", [("K-32768", 0x8000, -32768), ("K0", 0, 0),
                                                ("K32767", 0x7FFF, 32767), ("K65535", 0xFFFF, -1)])
def test_constant_word_bounds_and_signed_readback(op, _opcode, literal, word, signed):
    # Accepted raw 16-bit representations are not evidence of valid PLC timer presets.
    rung = _rung(op, "T1023", literal, "1s")
    native = _native(op, "EN=M4", literal, "T1023", "1s")
    assert rung[4:] == native[4:] == struct.pack("<HH", word, 0x3FFF)
    assert gpcprog._disassemble(rung, 0)[0] == f"{op} T1023, K{signed}, 1s"
    assert gpcops.decode(native, 0, gpcprog._fmt)[1] == ["EN=M4", f"K{signed}", "T1023", "1s"]


@pytest.mark.parametrize("op,_opcode", TIMERS)
@pytest.mark.parametrize("literal", ["K-32769", "K65536"])
def test_rejects_constants_outside_format_word(op, _opcode, literal):
    with pytest.raises(gpcprog.ProgramError, match="does not fit 16 bits"):
        _rung(op, "T0", literal, "1s")
    with pytest.raises(gpcops.DecodeError, match="does not fit 16 bits"):
        _native(op, "EN=M4", literal, "T0", "1s")


@pytest.mark.parametrize("op,_opcode", TIMERS)
def test_rejects_missing_and_extra_operands(op, _opcode):
    for operands in [("T0",), ("T0", "K1", "10ms", "TV0")]:
        with pytest.raises(gpcprog.ProgramError, match="takes a target and a preset"):
            gpcprog.compile_network(["LD M0", (op, *operands)], 0)
    for operands in [("K1",), ("K1", "T0", "TV0")]:
        with pytest.raises(gpcops.DecodeError, match="takes 2 operand"):
            _native(op, "EN=M4", *operands, "10ms")


@pytest.mark.parametrize("op,_opcode", TIMERS)
@pytest.mark.parametrize("target,preset,error", [("T1024", "K1", "T1023"), ("T0", "V14848", "V14847")])
def test_rejects_out_of_range_address_operands(op, _opcode, target, preset, error):
    with pytest.raises(gpcprog.ProgramError, match=error):
        _rung(op, target, preset, "1s")
    with pytest.raises(gpcprog.ProgramError, match=error):
        _native(op, "EN=M4", preset, target, "1s")


def test_mixed_timer_project_round_trip_preserves_network_boundaries():
    networks = [
        ["LD M0", "TON T252, K15, 10ms"],
        ["LD T252", "TOF T7, V3, 100ms"],
        ["LD T7", "TP T1023, K257, 1s"],
        ["LD T1023", "OUT M4"],
    ]
    project = gpcprog.read(gpcprog.build(networks))
    assert project["complete"], project["problem"]
    assert project["blocks"][0]["networks"] == networks
