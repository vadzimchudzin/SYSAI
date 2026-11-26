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
