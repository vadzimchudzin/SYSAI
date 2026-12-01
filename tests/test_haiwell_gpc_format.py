"""Haiwell Happy `.gpc` container (docs/opo/HAIWELL_GPC_FORMAT.md).

The fixture is an official Haiwell example ("Calculate the time gap of X1", haiwell.com, programming cases).
"""
import importlib.util
import os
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


# ------------------------------------------------------------------------------------------------ reading projects
# customer projects stay out of the repository: the object-project test runs on the owner's materials when
# SYSAI_HAIWELL_CORPUS points to them (a folder with 648_03_PLC_VNII_SOI_PROT.gpc), and is skipped otherwise
CORPUS = Path(os.environ.get("SYSAI_HAIWELL_CORPUS", ROOT / ".cache" / "haiwell" / "corpus"))  # tools/re/haiwell_corpus.sh
VNII = next(iter(sorted(CORPUS.glob("*648_03_PLC_VNII_SOI*.gpc"))), None) if CORPUS.is_dir() else None
SWITCH = ROOT / "tests" / "fixtures" / "haiwell" / "switch.gpc"            # help example «Compare switch»
ops = sys.modules["haiwell_happy_gpcops"]
hw = sys.modules["haiwell_happy_gpchw"]


def _fmt(value, kind):
    return gpcprog._fmt(value, kind)


@pytest.mark.skipif(VNII is None, reason="object project ЕФБШ-648.03 is not in the repository (SYSAI_HAIWELL_CORPUS)")
def test_object_project_is_read_whole_with_subroutines_and_modules():
    back = gpcprog.read(VNII.read_bytes())
    assert back["complete"], back.get("problem")
    assert [(b["name"], b["kind"], len(b["networks"])) for b in back["blocks"]] == [
        ("In_PLC", "subroutine", 8), ("IN_A16_1", "subroutine", 17), ("IN_A16_2", "subroutine", 13),
        ("Out_PLC", "subroutine", 6), ("Нория 2", "main", 17), ("Нория 8", "main", 16),
        ("Аспирация АС-7", "main", 11), ("Аварии", "main", 10)]
    assert back["blocks"][1]["networks"][0] == ["LDI X8", "TON T272, K25, 100ms"]
    assert back["blocks"][4]["networks"][0][:9] == ["LD SM0", "MPS", "ANDU SM5", "AND M321", "AND M1020",
                                                    "D.ADD V1258, K1, V1258", "D.ADD V1252, K1, V1252", "MRD",
                                                    "AND>= V1252, V2219"]
    assert [(m["name"], m["di"], m["first_x"], m["do"], m["first_y"]) for m in back["modules"]] == [
        ("AT16S0T", 8, 0, 8, 0), ("A16DI", 16, 8, 0, 8), ("A16DI", 16, 24, 0, 8), ("A16XDT", 8, 40, 8, 8),
        ("A16DI", 16, 48, 0, 16)]


def test_compare_contacts_of_every_type_are_read():
    back = gpcprog.read(SWITCH.read_bytes())
    assert back["complete"]
    nets = back["blocks"][0]["networks"]
    assert nets[0] == ["LD= V1000, K1000", "AND X0", "AND> V1001, K-2000", "ANDI M2", "AND<= V1002, K234", "OUT Y0"]
    assert nets[1][0] == "LDD> V1002, K-2000" and "ANDD= K254, V1010" in nets[1]
    assert nets[4][0] == "LDF= V1100, 1000" and "ORF> V1102, -23.098" in nets[4]


def test_compare_contact_layout():
    # sub = 0x20 * type + 4 * mode + position: 0x2a = word, >, AND; 0xab = float, >, OR (4-byte constant)
    assert ops.compare_contact(bytes.fromhex("0a 2a 08 e9 85 30 f8"), 0, _fmt)[:3] == ("AND>", ["V1001", "K-2000"], 7)
    name, args, end, _ = ops.compare_contact(bytes.fromhex("0a ab 0c 4e 86 b4 c8 b8 c1"), 0, _fmt)
    assert (name, args[0], end) == ("ORF>", "V1102", 9) and args[1].startswith("-23.09")


def test_generic_boxes_from_the_instruction_table():
    # SEL: variant byte, flags, power flow, G and two inputs, the output, ENO
    code = bytes.fromhex("57 00 00 06 42 00 0c 00 80 01 80 00 82 f3 34 45")
    assert ops.decode(code, 0, _fmt) == ("SEL", ["M0", "AI0", "AI1", "V0"], len(code), True)
    # FMOV with a float constant: flags 11 -> four bytes
    name, args, end, _ = ops.decode(bytes.fromhex("68 0c 06 42 66 66 0e 42 00 82 f3 34 45"), 0, _fmt)
    assert (name, args[1], end) == ("FMOV", "V0", 13) and args[0].startswith("35.6")
    # a box fed from another box's output: En is that bit instead of the power flow 06 42
    assert ops.decode(bytes.fromhex("5b 00 20 00 0c 0a 82 c8 00 00 81"), 0, _fmt)[:2] == \
        ("ADD", ["EN=M0", "V10", "K200", "AQ0"])
    # Modbus TCP: the IP is a 4-byte constant, last octet first; ff ff is an output left unconnected
    code = bytes.fromhex("ab ac 0a 06 42 70 01 a8 c0 02 00 10 00 28 00 01 00 ff ff 40 2b")   # ЕФБШ-600.01
    assert ops.decode(code, 0, _fmt)[:2] == ("TCPMDR", ["192.168.1.112", "K2", "K16", "K40", "K1", "-", "M8000"])


def test_an_empty_network_takes_no_instruction_of_the_next():
    """Layout kind 1 is a rail network («LD SM0» not counted in W); with W = 0 it is an empty network."""
    data = bytearray(gpcprog.build([["LD X0", "OUT Y0"], ["LD X1", "OUT Y1"]]))
    g = gpc.loads(bytes(data))
    info = g.decoded("project_info")
    one = bytes.fromhex("02 02 00 01 00 02") + b"\0" * 2 + bytes.fromhex("00 00 00 00 00 00 00 00 00")
    assert info.count(one) == 2
    k = info.index(one)
    nets_at = k - 2
    assert struct.unpack_from("<H", info, nets_at)[0] == 2
    patched = info[:nets_at] + struct.pack("<H", 3) + info[k:k + len(one)] + bytes.fromhex("01 00 00 00 00") \
        + info[k + len(one):]
    g.set_section("project_info", patched, compress=True)
    back = gpcprog.read(gpc.dumps(g))
    assert back["complete"], back.get("problem")
    assert back["blocks"][0]["networks"] == [["LD X0", "OUT Y0"], [], ["LD X1", "OUT Y1"]]


def test_the_controller_of_the_template():
    mods = hw.modules(gpc.load(gpcprog.TEMPLATE).section("hardware"))
    assert [(m["name"], m["di"], m["do"]) for m in mods] == [("AC10S0R", 6, 4)]


def test_compare_contacts_are_written_byte_for_byte_as_happy_saves_them():
    """The five networks of the help example «Compare switch» (every type, branch LD=, float constants)."""
    nets = gpcprog.read(SWITCH.read_bytes())["blocks"][0]["networks"]
    g = gpc.loads(gpcprog.build(nets, project="x", block="SWITCH Example"))
    want = gpc.load(SWITCH)
    assert g.section("program") == want.section("program")
    tail = bytes.fromhex("01 00 1b") + "SWITCH Example".encode("utf-16-le")
    mine, theirs = g.decoded("project_info"), want.decoded("project_info")
    assert mine[mine.rindex(tail):] == theirs[theirs.rindex(tail):]


def test_a_compare_needs_two_operands():
    with pytest.raises(gpcprog.ProgramError, match="two operands"):
        gpcprog.compile_network(["LD= V0", "OUT Y0"], 0)


def test_main_blocks_are_written_in_order_with_their_network_comments():
    """A block per mechanism, as ЕФБШ-600.01 is made: S2 fe (f8 n … f9)… ff, S3 header n 80 0 0 n 0, symbols a network
    comment table per block number."""
    blocks = [{"name": "Входы", "networks": [["LD X0", "OUT M0"], ["LD X1", "OUT M1"]], "network_comments": {1: "Пуск"}},
              {"name": "Нория 1", "networks": [["LD M0", "OR Y0", "ANDI M1", "OUT Y0"]], "network_comments": {}},
              {"name": "Аварии", "networks": [["LD X2", "OUT M10"]], "network_comments": {1: "Обрыв"}}]
    data = gpcprog.build_project([dict(b) for b in blocks], project="Объект", comments={"X0": "Пуск"})
    g = gpc.loads(data)
    code = g.section("program")
    assert code[:3] == bytes([0xFE, 0xF8, 1]) and code[-2:] == bytes([0xF9, 0xFF]) and code.count(bytes([0xF9])) >= 3
    back = gpcprog.read(data)
    assert back["complete"]
    assert [(b["name"], b["kind"], b["networks"], b["network_comments"]) for b in back["blocks"]] == [
        ("Входы", "main", [["LD X0", "OUT M0"], ["LD X1", "OUT M1"]], {1: "Пуск"}),
        ("Нория 1", "main", [["LD M0", "OR Y0", "ANDI M1", "OUT Y0"]], {}),
        ("Аварии", "main", [["LD X2", "OUT M10"]], {1: "Обрыв"})]
    assert back["comments"] == {"X0": "Пуск"}


def test_two_blocks_with_one_name_are_refused():
    with pytest.raises(gpcprog.ProgramError, match="two blocks named"):
        gpcprog.build_project([{"name": "A", "networks": [["LD X0", "OUT Y0"]]},
                               {"name": "A", "networks": [["LD X1", "OUT Y1"]]}])


def test_the_32_bit_form_of_a_box_is_named_d():
    """The byte after the opcode of MOV, ADD, CMP … is 01 for the 32-bit form — D.MOV, D.ADD in Happy (ЕФБШ-600.01
    has 277 D.MOV and 368 D.ADD; the reader used to show them as MOV / ADD)."""
    code = bytes.fromhex("5b 01 20 06 42 4c 86 01 00 4c 86 f3 ae 45")
    assert ops.decode(code, 0, _fmt)[:2] == ("D.ADD", ["V1100", "K1", "V1100"])
    assert ops.encode("D.ADD", ["V1100", "K1", "V1100"], gpcprog.encode_address, 0x45AE) == code
    with pytest.raises(ops.DecodeError):
        ops.encode("D.TCPMDR", ["192.168.1.1", "K2", "K0", "K1", "K1", "-", "M0"], gpcprog.encode_address)


@pytest.mark.parametrize("line, hexcode", [
    # Modbus TCP read of an ОВЕН module (ЕФБШ-600.01): IP last octet first, ff ff — Out left unconnected, no ENO pin
    ("TCPMDR 192.168.1.112, K2, K16, K40, K1, -, M8000",
     "ab ac 0a 06 42 70 01 a8 c0 02 00 10 00 28 00 01 00 ff ff 40 2b"),
    ("BON V0, K4, M0", "2d 20 06 42 00 82 04 00 00 0c"),                       # no Eno pin -> no f3 tail
    ("D.CMP V10, V0, M20", "23 01 00 06 42 0a 82 00 82 14 0c"),
    ("FZCP V0, 9876.05, -23.12, M10", "27 f0 06 42 00 82 33 50 1a 46 c3 f5 b8 c1 0a 0c"),
])
def test_instructions_of_the_table_are_written_as_happy_writes_them(line, hexcode):
    code, entry, _ = gpcprog.compile_network(["LD SM0", line], 0)
    assert code == bytes.fromhex("d9 00 42 " + hexcode)
    assert gpcprog.read(gpcprog.build([["LD SM0", line]]))["blocks"][0]["networks"][0][1].startswith(line.split()[0])


def test_a_box_with_an_eno_pin_gets_its_eno_and_a_coil_after_mpp_carries_01():
    code, _, eno = gpcprog.compile_network(["LD M0", "SEL M1, AI0, AI1, V0"], 0)
    assert code.endswith(bytes.fromhex("f3 34 45")) and eno == 1
    code, _, _ = gpcprog.compile_network(["LDI M601", "MPS", "ANDI M802", "OUT M1000", "MPP", "OUT M1500"], 0)
    assert code.endswith(bytes.fromhex("ee 06 01 06 42 dc 11"))          # 119 of 119 coils after MPP in ЕФБШ-600.01
    assert bytes.fromhex("06 00 06 42 e8 0f") in code                     # the first OUT, not after MPP


def test_sm0_drawn_as_a_contact_is_not_the_rail():
    """«LD SM0» before an output is the rail (layout kind 1, not counted in W). Where the engineer drew SM0 as a contact
    the bytecode is the same, but the layout has a real element (kind 2) — 16 networks of Благовещенск (TCPMDR) were read
    back as the rail and got a different layout. The text keeps the difference: «LD SM0 // контакт»."""
    code_rail, rail, _ = gpcprog.compile_network(["LD SM0", "MOV K0, V0"], 0)
    code_drawn, drawn, _ = gpcprog.compile_network(["LD SM0 // контакт", "MOV K0, V0"], 0)
    assert code_rail == code_drawn and rail[0] == 1 and drawn[0] == 2 and drawn != rail
    data = gpcprog.build_project([{"name": "Main", "networks": [
        ["LD SM0 // контакт", "TCPMDR 192.168.1.112, K2, K16, K40, K1, -, M8000"],
        ["LD SM0", "MOV K0, V0"], ["LD X0", "OUT Y0"]]}])
    nets = gpcprog.read(data)["blocks"][0]["networks"]
    assert nets[0][0] == "LD SM0 // контакт" and nets[1][0] == "LD SM0"


def test_an_empty_network_is_written_and_read_back_empty():
    data = gpcprog.build_project([{"name": "A", "networks": [["LD X0", "OUT Y0"], [], ["LD X1", "OUT Y1"]]}])
    assert gpcprog.read(data)["blocks"][0]["networks"] == [["LD X0", "OUT Y0"], [], ["LD X1", "OUT Y1"]]


@pytest.mark.skipif(not CORPUS.is_dir(), reason="the corpus is not here (tools/re/haiwell_corpus.sh)")
def test_the_whole_corpus_is_read_and_written_back():
    """436 files of the help and the object projects: every one reads whole, and all but a handful of networks —
    FBD, empty, the MPS quirk of two help examples — go back to the same bytes."""
    import collections
    saved = sys.path[:]
    try:
        spec = importlib.util.spec_from_file_location("haiwell_survey", ROOT / "tools" / "re" / "haiwell_survey.py")
        survey = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(survey)   # the tool puts haiwell-happy and tools/re on sys.path itself
    finally:
        sys.path[:] = saved               # …and a seed path left there makes another test import the wrong `server`
    files = sorted(CORPUS.glob("*.gpc"))
    assert len(files) > 400
    whole, written, failures = 0, collections.Counter(), []
    for f in files:
        data = f.read_bytes()
        if gpcprog.read(data)["complete"]:
            whole += 1
            survey.round_trip(data, written, failures, f.name)
    assert whole == len(files), f"{len(files) - whole} files do not read whole"
    assert written["same"] >= 2300 and not [x for x in written if x.startswith("not written")]
    assert written["different"] <= 6


def test_a_comment_line_above_the_first_instruction_does_not_change_the_layout():
    """Ревью #55: «контакт» искался в первой непустой строке, а это мог быть комментарий над сетью. Тогда
    `// пуск` сверху превращал нарисованный контакт SM0 в шину, а `// контакт …` сверху — шину в контакт."""
    _, drawn, _ = gpcprog.compile_network(["LD SM0 // контакт", "MOV K0, V0"], 0)
    _, rail, _ = gpcprog.compile_network(["LD SM0", "MOV K0, V0"], 0)
    _, drawn2, _ = gpcprog.compile_network(["// пуск насоса", "LD SM0 // контакт", "MOV K0, V0"], 0)
    _, rail2, _ = gpcprog.compile_network(["// контакт аварии", "LD SM0", "MOV K0, V0"], 0)
    assert drawn2 == drawn and rail2 == rail
