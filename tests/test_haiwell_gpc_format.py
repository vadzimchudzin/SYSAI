"""Haiwell Happy `.gpc` container (docs/opo/HAIWELL_GPC_FORMAT.md).

The fixture is an official Haiwell example ("Calculate the time gap of X1", haiwell.com, programming cases).
"""
import importlib.util
import struct
import sys
import zlib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
KIT = ROOT / "hub" / "seed" / "haiwell-happy"
SAMPLE = ROOT / "tests" / "fixtures" / "haiwell" / "time_gap_x1.gpc"

spec = importlib.util.spec_from_file_location("haiwell_gpc", KIT / "gpc.py")
gpc = importlib.util.module_from_spec(spec)
sys.modules["haiwell_gpc"] = gpc
spec.loader.exec_module(gpc)


def test_crc16_modbus_reference_value():
    assert gpc.crc16_modbus(b"123456789") == 0x4B37


def test_sample_round_trips_byte_for_byte():
    raw = SAMPLE.read_bytes()
    assert gpc.dumps(gpc.loads(raw)) == raw


def test_sections_are_found_and_zlib_ones_decompress():
    g = gpc.loads(SAMPLE.read_bytes())
    s = gpc.summary(g)
    assert s["version"].startswith("02 02")
    assert s["sections"]["project_info"]["compressed"] is True
    assert s["sections"]["symbols"]["compressed"] is True
    info = g.decoded("project_info")[1:].decode("utf-16-le", "replace")
    assert "Haiwell PLC" in info


def test_edited_section_is_rewritten_with_valid_crcs_and_table(tmp_path):
    g = gpc.loads(SAMPLE.read_bytes())
    info = g.decoded("project_info")
    longer = info + "SYSAI".encode("utf-16-le") * 40
    g.set_section("project_info", longer)
    out = gpc.dumps(g)
    assert struct.unpack_from("<I", out, 9)[0] == len(out)
    again = gpc.loads(out)
    assert again.decoded("project_info") == longer
    assert again.section("program") == g.section("program")
    assert zlib.decompress(again.section("symbols")) == g.decoded("symbols")


def test_a_damaged_block_is_reported():
    raw = bytearray(SAMPLE.read_bytes())
    raw[gpc.DATA_OFF + 5] ^= 0xFF
    with pytest.raises(gpc.GpcError, match="CRC"):
        gpc.loads(bytes(raw))


def test_not_a_haiwell_file():
    with pytest.raises(gpc.GpcError, match="not a Haiwell"):
        gpc.loads(b"PK\x03\x04" + b"\0" * 600)


# ------------------------------------------------------------------------------------------------ program layer
pspec = importlib.util.spec_from_file_location("haiwell_gpcprog", KIT / "gpcprog.py")
gpcprog = importlib.util.module_from_spec(pspec)
pspec.loader.exec_module(gpcprog)

# Bytes of the official examples from the HaiwellHappy help (x/s1/program/*.gpc): what Happy itself saves.
OFFICIAL_S2 = {
    "ctu": ([["LD X0", "CTU C0, K10"], ["LD C0", "OUT Y0"], ["LD M0", "RST C0"]],
            "fe f8 01 d9 00 00 10 00 08 06 42 0a 00 00 40 d9 00 40 06 00 06 42 00 06 d9 00 0c 08 00 06 42 00 40 f9 ff"),
    "ctud": ([["LD X0", "CTUD C0, K10, X1"], ["LD C0", "OUT Y0"], ["LD M0", "RST C0"]],
             "fe f8 01 d9 00 00 12 00 20 06 42 01 00 0a 00 00 40 d9 00 40 06 00 06 42 00 06 d9 00 0c 08 00 06 42 00 40 "
             "f9 ff"),
    "tof": ([["LD SM2", "MOV K1000, V1000"], ["LD X0", "TOF T0, V1000, 10ms"], ["LD T0", "OUT Y0"], ["LD M0", "RST T0"]],
            "fe f8 01 d9 02 42 2e 00 08 06 42 e8 03 e8 85 f3 34 45 d9 00 00 0c 80 06 42 e8 85 00 3c d9 00 3c 06 00 06 42 "
            "00 06 d9 00 0c 08 00 06 42 00 3c f9 ff"),
    "tp": ([["LD X0", "TP T0, K100, 100ms"], ["LD T0", "OUT Y0"], ["LD M0", "RST T0"]],
           "fe f8 01 d9 00 00 0d 48 06 42 64 00 00 3c d9 00 3c 06 00 06 42 00 06 d9 00 0c 08 00 06 42 00 3c f9 ff"),
}


@pytest.mark.parametrize("name", sorted(OFFICIAL_S2))
def test_compiled_program_is_byte_for_byte_what_happy_saves(name):
    nets, want = OFFICIAL_S2[name]
    g = gpc.loads(gpcprog.build(nets, project="x", block="T"))
    assert g.section("program") == bytes.fromhex(want)


def test_branch_ld_and_orb_use_the_branch_opcodes():
    code, entry, _ = gpcprog.compile_network(["LD X3", "LDI X4", "AND X5", "ORB", "SET M1"], 0)
    assert code.hex(" ") == "d9 03 00 de 04 00 e1 05 00 ea 07 00 06 42 01 0c"
    assert entry[:6] == bytes.fromhex("02 05 00 01 00 10")


def test_an_unclosed_branch_is_refused():
    with pytest.raises(gpcprog.ProgramError, match="ORB/ANB"):
        gpcprog.compile_network(["LD Y0", "TON T0, K5", "LD T0", "OUT M0"], 0)


def test_timer_bases_and_counter_extra_byte():
    assert gpcprog.compile_network(["LD M0", "TON T0, K50, 100ms"], 0)[0][3:5] == b"\x0b\x48"
    assert gpcprog.compile_network(["LD M0", "TON T0, K50, 1s"], 0)[0][3:5] == b"\x0b\x08"
    assert gpcprog.compile_network(["LD M0", "TON T0, K50, 10ms"], 0)[0][3:5] == b"\x0b\x88"
    assert gpcprog.compile_network(["LD X0", "CTU C0, K10"], 0)[0][3:6] == b"\x10\x00\x08"


def test_symbols_carry_the_network_comment_table():
    """Without the per-network table Happy stops with run-time error 9 when it draws the block."""
    nets = [["LD X0", "OR M0", "ANDI X1", "OUT M0"], ["LD M0", "TON T0, K50, 100ms"], ["LD T0", "OUT Y0"]]
    data = gpcprog.build(nets, project="Пуск", comments={"X0": "Пуск", "Y0": "Мотор"},
                         network_comments={1: "Самоподхват"})
    s4 = gpc.loads(data).decoded("symbols")
    assert s4.endswith(b"\x03\x00\x00\x00" + struct.pack("<HH", len("Самоподхват") * 2 - 1, 1)
                       + "Самоподхват".encode("utf-16-le") + b"\x00\x00\x00\x00")
    back = gpcprog.read(data)
    assert back["project"] == "Пуск"
    assert back["blocks"][0]["networks"] == nets
    assert back["comments"] == {"X0": "Пуск", "Y0": "Мотор"}
    assert back["network_comments"] == {1: "Самоподхват"}


def test_full_program_round_trips():
    nets = [["LD X0", "OR M0", "ANDI X1", "ANDI X2", "OUT M0"], ["LD M0", "TON T0, K50, 100ms"],
            ["LD X3", "LDI X4", "AND X5", "ORB", "SET M1"], ["LD X6", "RST M1"], ["LD SM0", "MOV K123, V10"],
            ["LD M1", "ADD V10, K1, V11"], ["LDU X7", "MPS", "AND X10", "OUT Y1", "MPP", "ANDI X11", "OUT Y2"],
            ["LD M0", "TOF T1, V20, 10ms"], ["LD X12", "CTU C0, K5"], ["LD X1", "CTUD C1, K3, X2"]]
    back = gpcprog.read(gpcprog.build(nets))
    assert back["complete"] and back["blocks"][0]["networks"] == nets


def test_old_format_strings_have_one_byte_lengths():
    back = gpcprog.read(SAMPLE.read_bytes())
    assert back["project"].startswith("Haiwell PLC")
