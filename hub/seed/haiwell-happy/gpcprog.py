"""Haiwell Happy program sections: compile an instruction list into a .gpc, and read it back.

Layer above gpc.py (container). Reverse engineered from HaiwellHappy V2.2.13 and checked by opening the
generated files in Happy (docs/opo/HAIWELL_GPC_FORMAT.md, section "Program").

    S2 (program)       bytecode: fe f8 <block> <instructions> f9 ff
    S3 (project_info)  project strings, then the block list; every network has a layout entry:
                         u8 first-contact kind, u16 W (instructions, ENO not counted),
                         u16 H (outputs), mask (bit i = instruction i is an output, ceil(W/8) bytes),
                         per instruction: 2 bytes for a contact, 9 bytes for an output (byte 3 = has ENO)
    S4 (symbols)       u16 count, then (u16 address, u16 0, u16 len-1, UTF-16 text); then per block a network
                       comment table: u16 networks, u16 0, per network u16 len-1 (0 = none) [+ u16 number + text].
                       Files before format 02 02 03 40 use one byte for these lengths (and the project name).
    LD/LDI/LDU/LDD open a network as d9..dc and a branch inside it (closed by ORB/ANB) as dd..e0.
    Counters carry an extra zero byte after the opcode. Timer base: flags & 0xC0 = 00 1s, 40 100ms, 80 10ms.
"""
from __future__ import annotations

import pathlib
import re
import struct

try:
    from . import gpc  # type: ignore
except ImportError:  # loaded as a plain module (MCP server, tests): take the sibling file, never sys.path
    import importlib.util
    import sys

    gpc = sys.modules.get("haiwell_happy_gpc")
    if gpc is None:
        _spec = importlib.util.spec_from_file_location("haiwell_happy_gpc", pathlib.Path(__file__).with_name("gpc.py"))
        gpc = importlib.util.module_from_spec(_spec)
        sys.modules["haiwell_happy_gpc"] = gpc
        _spec.loader.exec_module(gpc)

try:
    from . import gpchw  # type: ignore
except ImportError:
    import importlib.util
    import sys

    gpchw = sys.modules.get("haiwell_happy_gpchw")
    if gpchw is None:
        _spec = importlib.util.spec_from_file_location("haiwell_happy_gpchw",
                                                       pathlib.Path(__file__).with_name("gpchw.py"))
        gpchw = importlib.util.module_from_spec(_spec)
        sys.modules["haiwell_happy_gpchw"] = gpchw
        _spec.loader.exec_module(gpchw)

try:
    from . import gpcops  # type: ignore
except ImportError:
    import importlib.util
    import sys

    gpcops = sys.modules.get("haiwell_happy_gpcops")
    if gpcops is None:
        _spec = importlib.util.spec_from_file_location("haiwell_happy_gpcops",
                                                       pathlib.Path(__file__).with_name("gpcops.py"))
        gpcops = importlib.util.module_from_spec(_spec)
        sys.modules["haiwell_happy_gpcops"] = gpcops
        _spec.loader.exec_module(gpcops)

TEMPLATE = pathlib.Path(__file__).with_name("templates") / "empty_ac10s0r.gpc"

# area: (base, count). Bit and word areas share one 16-bit address space.
BIT_AREAS = {"X": (0x0000, 1536), "Y": (0x0600, 1536), "M": (0x0C00, 12288), "T": (0x3C00, 1024),
             "C": (0x4000, 512), "SM": (0x4200, 11776), "S": (0x7000, 2048), "LM": (0x7800, 2048)}
WORD_AREAS = {"AI": (0x8000, 256), "AQ": (0x8100, 256), "V": (0x8200, 14848), "TV": (0xBC00, 1024),
              "CV": (0xC000, 1024), "SV": (0xC400, 15360),
              "LV": (0xF740, 32)}   # the local words of a subroutine: its parameters (call1: LV0..LV4 in, LV5 out)
SM0 = 0x4200
POWER = 0x4206          # "power flow" operand every output instruction starts with
ENO_BASE = 0x4534       # ENO results are numbered from here, one per box in the program

CONTACTS = {"LD": 0xD9, "LDI": 0xDA, "LDU": 0xDB, "LDD": 0xDC, "AND": 0xE1, "ANI": 0xE2, "ANDI": 0xE2,
            "ANDU": 0xE3, "ANDD": 0xE4, "OR": 0xE5, "ORI": 0xE6, "ORU": 0xE7, "ORD": 0xE8}
BRANCH = 4   # LD/LDI/LDU/LDD that open a branch inside a network (for ORB/ANB) are coded 4 higher: dd..e0
STACK = {"ANB": 0xE9, "ANDB": 0xE9, "ORB": 0xEA, "MPS": 0xEC, "MRD": 0xED, "MPP": 0xEE}
COILS = {"OUT": 0x06, "SET": 0x07, "RST": 0x08}
TIMERS = {"TON": 0x0B, "TOF": 0x0C, "TP": 0x0D}
COUNTERS = {"CTU": 0x10, "CTD": 0x11}
CTUD = 0x12
BOXES = {"MOV": (0x2E, 1), "ADD": (0x5B, 2), "SUB": (0x5C, 2)}   # name: (opcode, number of inputs)
NETWORK_KIND = {"LD": 2, "LDI": 3, "LDU": 4, "LDD": 5}
TIMEBASE = {"1s": 0x00, "100ms": 0x40, "10ms": 0x80}   # T252..T255 always run at 1 ms whatever is set

NAMES = {v: k for k, v in CONTACTS.items() if k not in ("ANI",)}
NAMES.update({v: k for k, v in STACK.items() if k != "ANB"})
NAMES.update({v: k for k, v in COILS.items()})
NAMES.update({v: k for k, v in TIMERS.items()})
NAMES.update({v: k for k, v in COUNTERS.items()})
NAMES.update({v[0]: k for k, v in BOXES.items()})


class ProgramError(ValueError):
    pass


# ------------------------------------------------------------------------------------------------ addresses
def encode_address(text: str) -> int:
    m = re.fullmatch(r"\s*([A-Za-z]+)(\d+)\s*", str(text))
    if not m:
        raise ProgramError(f"address {text!r}: expected area letters and a number, e.g. X0, M100, V20")
    area, n = m.group(1).upper(), int(m.group(2))
    for table in (BIT_AREAS, WORD_AREAS):
        if area in table:
            base, count = table[area]
            if n >= count:
                raise ProgramError(f"address {text}: {area} goes up to {area}{count - 1}")
            return base + n
    raise ProgramError(f"address {text}: unknown area {area} "
                       f"(bits {', '.join(BIT_AREAS)}; words {', '.join(WORD_AREAS)})")


def decode_address(value: int) -> str:
    best = None
    for table in (BIT_AREAS, WORD_AREAS):
        for area, (base, count) in table.items():
            if base <= value < base + count and (best is None or base > best[1]):
                best = (area, base)
    return f"{best[0]}{value - best[1]}" if best else f"@{value:04x}"


def _operand(text) -> tuple:
    """('K', value) for a constant, ('A', address) for an address."""
    s = str(text).strip()
    m = re.fullmatch(r"[Kk]?(-?\d+)", s)
    if m:
        v = int(m.group(1))
        if not -32768 <= v <= 65535:
            raise ProgramError(f"constant {s} does not fit 16 bits")
        return "K", v & 0xFFFF
    return "A", encode_address(s)


def _u16(v: int) -> bytes:
    return struct.pack("<H", v & 0xFFFF)


# ------------------------------------------------------------------------------------------------ compile
def _parse_line(line) -> tuple:
    if isinstance(line, (list, tuple)):
        op, args = str(line[0]).upper(), [str(a) for a in line[1:] if a is not None and str(a) != ""]
    else:
        text = str(line).split("//")[0].strip()
        if not text:
            return None
        parts = re.split(r"[\s,]+", text)
        op, args = parts[0].upper(), [p for p in parts[1:] if p]
    return op, args


COMPARE_RE = re.compile(r"(LD|AND|OR)(D|F|\.LB|\.HB)?(<>|>=|<=|=|>|<)")
COMPARE_TYPES = {"": 1, ".LB": 2, ".HB": 3, "D": 4, "F": 5}
COMPARE_MODES = {"=": 0, "<>": 1, ">": 2, ">=": 3, "<": 4, "<=": 5}


def _compare(op: str):
    """«LD=», «ANDD>=», «OR.LB<>», «LDF<» -> (logic, type, mode) or None."""
    m = COMPARE_RE.fullmatch(op)
    return (m.group(1), COMPARE_TYPES[m.group(2) or ""], COMPARE_MODES[m.group(3)]) if m else None


def _compare_contact(op: str, args, inside: bool) -> bytes:
    """0a, 0x20 * type + 4 * mode + position (0 LD, 1 LD of a branch, 2 AND, 3 OR), flags, two operands.
    Constants: 16 bits when they fit (Happy stores D constants that fit the same way), else 4 bytes; F always 4."""
    logic, t, mode = _compare(op)
    if len(args) != 2:
        raise ProgramError(f"{op} compares two operands: {op} V0, K10")
    pos = {"LD": 1 if inside else 0, "AND": 2, "OR": 3}[logic]
    flags, body = 0, b""
    for k, a in enumerate(args):
        text = str(a).strip()
        if t == 5 and re.fullmatch(r"[Kk]?-?\d+(\.\d*)?([eE][+-]?\d+)?", text):
            flags |= 3 << (2 * k)
            body += struct.pack("<f", float(text.lstrip("Kk")))
            continue
        m = re.fullmatch(r"[Kk]?(-?\d+)", text)
        if m:
            v = int(m.group(1))
            if -32768 <= v <= 65535 and t != 4 or -32768 <= v <= 32767:
                flags |= 2 << (2 * k)
                body += _u16(v)
            elif t == 4 and -2 ** 31 <= v < 2 ** 32:
                flags |= 3 << (2 * k)
                body += struct.pack("<I", v & 0xFFFFFFFF)
            else:
                raise ProgramError(f"{op}: constant {text} does not fit")
            continue
        body += _u16(encode_address(text))
    return bytes([gpcops.COMPARE_CONTACT, 0x20 * t + 4 * mode + pos, flags]) + body


def compile_network(lines, eno_next: int, minor: int = 0x0D) -> tuple:
    """One network -> (bytecode, layout entry, eno_next). Raises ProgramError on anything unsupported. minor — the
    project format to write (Happy V2.2.13 writes 0d; older ones only to check against old files)."""
    code, kinds, records = bytearray(), [], {}   # records: index -> the 7+ byte record of an output
    ins = [p for p in (_parse_line(x) for x in lines) if p]
    if not ins:
        raise ProgramError("empty network")
    first_op, first_args = ins[0]
    # «LD SM0» before an output is the rail itself — unless the engineer drew SM0 as a contact: the bytecode is the
    # same, only the layout differs (ЕФБШ-600.01, ЕФБШ-648.03); read() marks that one «LD SM0 // контакт»
    # the line of the first instruction, not the first nonblank one: a comment-only line above it is skipped
    raw = next((x for x in lines if _parse_line(x)), "")
    drawn = isinstance(raw, str) and re.search(r"//\s*(контакт|contact)\b", raw, re.I)
    rail = first_op == "LD" and first_args and encode_address(first_args[0]) == SM0 and len(ins) > 1 \
        and ins[1][0] not in CONTACTS and ins[1][0] not in STACK and not drawn
    step = first_op in ("STL", "SFROM")   # a network of a step (STL S20 …) or of steps meeting (SFROM LD S40 …)
    if rail:
        kind = 1
    elif first_op in NETWORK_KIND:
        kind = NETWORK_KIND[first_op]
    elif step:
        kind = 2
    elif _compare(first_op) and _compare(first_op)[0] == "LD":
        kind = 2   # what Happy writes for a network opened by a compare contact
    else:
        raise ProgramError(f"a network starts with LD/LDI/LDU/LDD, a compare LD=, LD>… or a step STL/SFROM, "
                           f"not {first_op}")
    branches = 0   # LD inside a network opens a branch; ORB/ANB closes it. An output with one open is not a network
    for n, (op, args) in enumerate(ins):
        cmp = _compare(op)
        if (op in NETWORK_KIND or cmp and cmp[0] == "LD") and n > 0:
            branches += 1
        elif op in ("ORB", "ANB", "ANDB"):
            if branches == 0:
                raise ProgramError(f"{op} without a branch: open one with LD/LDI before it")
            branches -= 1
        elif branches and op not in CONTACTS and op not in STACK and not cmp and op != "END":
            raise ProgramError(f"{op}: {branches} branch(es) opened by LD are not closed with ORB/ANB — "
                               "a second rung goes into its own network")
        if op == "SFROM":   # «SFROM LD S40»: the prefix and its contact are one instruction
            if len(args) != 2 or args[0].upper() not in CONTACTS:
                raise ProgramError("SFROM takes a contact and a step: SFROM LD S40, SFROM AND S41")
            code += bytes([SFROM, CONTACTS[args[0].upper()]]) + _u16(encode_address(args[1]))
            kinds.append("i")
            continue
        if op in ("AND", "OR", "XOR") and len(args) >= 2:
            # the logic box with 2..15 inputs is an FBD element: in LD Happy reads its code differently (checked on
            # the stand: the inputs vanish, the rest of the block falls apart) — contacts in series / ORB instead
            raise ProgramError(f"{op} with {len(args)} operands is the FBD logic box; in LD write contacts: "
                               f"LD X0, {op} X1 … OUT M0")
        if cmp:
            code += _compare_contact(op, args, inside=n > 0)
            kinds.append("i")
        elif op in CONTACTS:
            if len(args) != 1:
                raise ProgramError(f"{op} takes one address")
            opcode = CONTACTS[op] + (BRANCH if op in NETWORK_KIND and n > 0 else 0)
            code += bytes([opcode]) + _u16(encode_address(args[0]))
            if not (rail and n == 0):
                kinds.append("i")
        elif op in STACK:
            code.append(STACK[op])
            kinds.append("i")
        elif op in COILS:
            if len(args) != 1:
                raise ProgramError(f"{op} takes one address")
            # a coil right after MPP carries 01 (Happy, 119 of 119 on ЕФБШ-600.01)
            after_mpp = n > 0 and ins[n - 1][0] == "MPP"
            code += bytes([COILS[op], 1 if after_mpp else 0]) + _u16(POWER) + _u16(encode_address(args[0]))
            kinds.append("o")
        elif op == "CTUD":
            if len(args) != 3:
                raise ProgramError("CTUD takes a counter, a preset and the count-down input: CTUD C0, K10, X1")
            dk, dv = _operand(args[2])
            pk, pv = _operand(args[1])
            if dk == "K":
                raise ProgramError("CTUD: the count-down input is a bit address")
            flags = 0x20 if pk == "K" else 0
            code += bytes([CTUD, 0, flags]) + _u16(POWER) + _u16(dv) + _u16(pv) + _u16(encode_address(args[0]))
            kinds.append("o")
        elif op in TIMERS or op in COUNTERS:
            if len(args) not in ((2, 3) if op in TIMERS else (2,)):
                raise ProgramError(f"{op} takes a target and a preset"
                                   + (", with an optional time base" if op in TIMERS else ""))
            target, preset = args[0], args[1]
            base = (TIMEBASE.get(args[2].lower(), None) if len(args) > 2 else 0x40) if op in TIMERS else 0
            if base is None:
                raise ProgramError(f"{op}: time base is one of {', '.join(TIMEBASE)}")
            pk, pv = _operand(preset)
            flags = base | (0x08 if pk == "K" else 0)
            opcode = TIMERS.get(op) or COUNTERS[op]
            # counters carry one extra (zero) byte after the opcode: CTU C0, K10 = 10 00 08 0642 0a00 0040
            code += bytes([opcode] + ([0] if op in COUNTERS else []) + [flags]) \
                + _u16(POWER) + _u16(pv) + _u16(encode_address(target))
            kinds.append("o")
        elif op in BOXES:
            opcode, nin = BOXES[op]
            if len(args) != nin + 1:
                raise ProgramError(f"{op} takes {nin} input(s) and an output")
            flags, operands = 0, b""
            for k, a in enumerate(args[:nin]):
                ak, av = _operand(a)
                if ak == "K":
                    flags |= 0x2 << (2 * (k + 1))
                operands += _u16(av)
            code += bytes([opcode, 0, flags]) + _u16(POWER) + operands + _u16(encode_address(args[-1]))
            code += bytes([0xF3]) + _u16(ENO_BASE + eno_next)
            eno_next += 1
            kinds.append("e")
        elif op == "END":
            continue
        elif gpcops.opcode_of(op)[0] is not None:
            # every other instruction of Happy's table (D.MOV, TCPMDR, PID, SHL …): a box gets its ENO like MOV
            opc = gpcops.opcode_of(op)[0]
            eno = gpcops.OPS[opc][3] and gpcops.has_eno(opc)
            try:
                raw = gpcops.encode(op, args, encode_address, ENO_BASE + eno_next if eno else None, minor)
            except (gpcops.DecodeError, struct.error) as exc:
                raise ProgramError(f"{op}: {exc}") from None
            if opc == STO and not step:   # entering the steps from ordinary ladder (LDU SM2, STO S3): 80
                raw = raw[:1] + b"\x80" + raw[2:]
            code += raw
            if eno:
                eno_next += 1
            # the record of an output: byte 1 — 01 ENO, 40 the 32-bit form; the last byte — how many bytes follow
            wide = 0x40 if op.startswith("D.") else 0
            pins = {t for _p, t in gpcops.OPS[opc][4]}
            if opc == gpcops.CALL:     # CALL P2 with 5 inputs: 07 · 02 05 00
                tail = bytes([7, int(args[1 if args[0].upper().startswith("EN=") else 0][1:]),
                              sum(1 for a in args if "=" not in a) - 1, 0])
            elif pins & {22}:          # writes a table to a device (HWWR, TCPHWW): 04 · 00
                tail = bytes([4, 0])
            elif pins & {21, 23, 24}:  # any other table (HWRD, TCPHWR, BUNB, BDIB, WDIW …): 01 · 00
                tail = bytes([1, 0])
            else:
                tail = b"\0"
            records[len(kinds)] = bytes([0, (1 if eno else 0) | wide, 0, 0, 0, 0]) + tail
            if opc in ENTRY_EXTRA:
                kinds.append("s")              # STL: an input with one more byte
            elif opc in NOT_OUTPUTS:
                kinds.append("i")
            elif opc in NO_POWER:
                kinds.append("n")              # an output without power flow: a 6-byte record
            else:
                kinds.append("e" if eno else "o")
        else:
            raise ProgramError(f"instruction {op} is not supported by the writer yet")
    if not any(k in "oen" for k in kinds):
        raise ProgramError("a network needs an output (OUT/SET/RST/TON/MOV ...)")
    w = len(kinds)
    h = sum(1 for k in kinds if k in "oen")
    mask = sum(1 << i for i, k in enumerate(kinds) if k in "oen")
    body = b"".join(b"\0\0" if k == "i" else b"\0\0\xd9" if k == "s" else bytes(8) if k == "n"
                    else b"\0\0" + records[n] if n in records
                    else bytes([0, 0, 0, 1 if k == "e" else 0, 0, 0, 0, 0, 0]) for n, k in enumerate(kinds))
    entry = bytes([kind]) + _u16(w) + _u16(h) + mask.to_bytes((w + 7) // 8, "little") + body
    return bytes(code), entry, eno_next


def _vb_str(text: str) -> bytes:
    raw = text.encode("utf-16-le")
    if not raw:
        return b"\0"
    if len(raw) > 256:
        raise ProgramError(f"text too long: {text[:40]}...")
    return bytes([len(raw) - 1]) + raw


def _read_vb_str(b: bytes, i: int) -> tuple:
    n = b[i]
    if n == 0:
        return "", i + 1
    return b[i + 1:i + n + 2].decode("utf-16-le", "replace"), i + n + 2


def _str16(text: str) -> bytes:
    """Project-level strings (project name, dates): u16 length = byte count - 1, then UTF-16LE."""
    raw = text.encode("utf-16-le")
    if not raw:
        return b"\0\0"
    if len(raw) > 0x8000:
        raise ProgramError(f"text too long: {text[:40]}...")
    return _u16(len(raw) - 1) + raw


def _read_str16(b: bytes, i: int) -> tuple:
    n = struct.unpack_from("<H", b, i)[0]
    if n == 0:
        return "", i + 2
    return b[i + 2:i + n + 3].decode("utf-16-le", "replace"), i + n + 3


_TABLE_END = bytes.fromhex("ee 02 00 00 64 00 00 00")


# Eight 8-byte records stand before the block list: u16 a (ee 02 = 750 in most files, b0 04 = 1200 in some help
# examples; the same in all eight), 00 00, u16 b (64 00 mostly; 32/14 in the interpolation examples), 00 00.
_RECORDS = re.compile(rb"(..)\x00\x00.\x00\x00\x00(?:\1\x00\x00.\x00\x00\x00){7}", re.S)
# The interpolation examples (PPMR, CIMR: a flag 01 before the records) keep 24 bytes of settings after them.
_AFTER_RECORDS = (0, 24)


def _table_end(info: bytes) -> int:
    """Where the block list header starts (after the eight records and their settings), -1 when there is none."""
    found = _RECORDS.search(info)   # the first ones: data further on can look the same
    if not found:
        return -1
    k = found.end()
    for extra in _AFTER_RECORDS:
        if k + extra + 1 < len(info) and info[k + extra + 1] == 0x80:
            return k + extra
    return k


def _blocks_offset(info: bytes) -> int:
    k = info.rfind(_TABLE_END)
    if k < 0:
        raise ProgramError("template project info has no block list")
    return k + len(_TABLE_END)


def build(networks, *, project="SYSAI project", block="MAIN", comments=None, network_comments=None,
          template=None, s1=None) -> bytes:
    """One main block. networks: list of lists of IL lines ("LD X0", "OUT Y0" or ("TON", "T0", "K50")).
    comments: {address: text}; network_comments: {1-based network number: text}. Returns the .gpc bytes."""
    return build_project([{"name": block, "networks": networks, "network_comments": network_comments or {}}],
                         project=project, comments=comments, template=template, s1=s1)


BLOCK_CODES = {"main": (0xF8, 0xF9, 0), "subroutine": (0xFA, 0xFB, 1), "interrupt": (0xFC, 0xFD, 2)}
PARAM_TYPES = {"bit": 1, "word": 2}


def _locals(params: list) -> list:
    """The address of every parameter of a subroutine: words LV0, LV1 … in order (call1: 5 inputs LV0..LV4, the
    output LV5), bits LM0, LM1 …"""
    out, words, bits = [], 0, 0
    for prm in params:
        if prm["type"] == PARAM_TYPES["bit"]:
            out.append(f"LM{bits}")
            bits += 1
        else:
            out.append(f"LV{words}")
            words += 1
    return out


def _params(blk: dict, name: str) -> list:
    """[{name, dir: in|out, type: 1 bit | 2 word}] of a subroutine, inputs first."""
    params = []
    for prm in blk.get("params") or []:
        pname = str(prm.get("name") or "").strip()
        if not pname or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,15}", pname):
            raise ProgramError(f"{name}: parameter name {pname!r} — Latin letters and digits, up to 16")
        direction = str(prm.get("dir") or "in").lower()
        ptype = prm.get("type", "word")
        ptype = PARAM_TYPES.get(str(ptype).lower(), ptype)
        if direction not in ("in", "out") or ptype not in (1, 2):
            raise ProgramError(f"{name}: parameter {pname}: dir in|out, type bit|word")
        params.append({"name": pname, "dir": direction, "type": ptype})
    ins = [x for x in params if x["dir"] == "in"]
    outs = [x for x in params if x["dir"] == "out"]
    if params != ins + outs:
        raise ProgramError(f"{name}: the inputs of a subroutine go first, then its outputs")
    if len({x["name"] for x in params}) != len(params) or len(params) > 32:
        raise ProgramError(f"{name}: parameter names repeat or more than 32 parameters")
    return params


def _refs(net: list, blocks: dict) -> list:
    """«ATCH K18, INT_X1» -> «ATCH K18, K3»: a block named in an instruction by its number."""
    out = []
    for line in net:
        parsed = _parse_line(line)
        if parsed and parsed[0] == "ATCH":
            args = list(parsed[1])
            if len(args) == 2 and args[1] in blocks:
                args[1] = f"K{blocks[args[1]]}"
                line = " ".join(["ATCH"] + [", ".join(args)])
        out.append(line)
    return out


def _calls(net: list, subs: dict) -> list:
    """«CALL Scale, AI0, K0, Out=V100» -> «CALL P2, AI0, K0, LV5=V100»: a subroutine and its outputs by name."""
    out = []
    for line in net:
        parsed = _parse_line(line)
        if not parsed or parsed[0] != "CALL":
            out.append(line)
            continue
        args = list(parsed[1])
        en = [args.pop(0)] if args and args[0].upper().startswith("EN=") else []
        if not args:
            raise ProgramError("CALL needs a subroutine: CALL Scale, AI0, K0, Out=V100")
        target = args.pop(0)
        if target in subs:
            number, params = subs[target]
        elif re.fullmatch(r"[Pp]\d+", target) and int(target[1:]) in {v[0] for v in subs.values()}:
            number, params = next(v for v in subs.values() if v[0] == int(target[1:]))
        else:
            raise ProgramError(f"CALL {target}: no such subroutine (there are: {', '.join(subs) or 'none'})")
        local = dict(zip([x["name"] for x in params], _locals(params)))
        ins = [x for x in params if x["dir"] == "in"]
        given = [a for a in args if "=" not in a]
        if len(given) != len(ins):
            raise ProgramError(f"CALL {target} takes {len(ins)} input(s): {', '.join(x['name'] for x in ins)}")
        outs = []
        for a in args[len(given):]:
            if "=" not in a:
                raise ProgramError(f"CALL {target}: the inputs first, then the outputs Name=address")
            k, v = a.split("=", 1)
            outs.append(f"{local.get(k, k)}={v}")
        out.append(" ".join(["CALL"] + [", ".join(en + [f"P{number}"] + given + outs)]))
    return out


def build_project(blocks, *, project="SYSAI project", comments=None, template=None, s1=None) -> bytes:
    """blocks: [{name, networks, network_comments, kind, params}] — kind main (default; run by the controller in
    this order: a block per mechanism), subroutine (params [{name, dir: in|out, type: bit|word}], called with
    «CALL Name, inputs…, Output=address») or interrupt (attached with ATCH). Unless an index is supplied, blocks
    are numbered 1..n in S2 order: subroutines, interrupts, main blocks, preserving input order within each kind.
    S3 lists subroutines, interrupts, main blocks with the
    header n, 80, subroutines, interrupts, main blocks, 0 data tables; symbols keep one network comment table per
    block number. s1: the hardware section to put instead of the template's (gpchw.build_s1)."""
    if not blocks:
        raise ProgramError("no blocks")
    if len(blocks) > 255:
        raise ProgramError("more than 255 blocks")
    g = gpc.load(template or TEMPLATE)
    if s1 is not None:
        g.sections[0] = bytes(s1)
    names, subs, used = set(), {}, set()
    # Numbers: as the caller gives them (a file it read), else in the order S2 keeps the blocks — subroutines and
    # interrupts first, then the main blocks. A subroutine numbered after the last main block makes Happy report
    # «project file is damaged» (checked on the stand), and this order never does that.
    numbered = [b for k in ("subroutine", "interrupt", "main") for b in blocks
                if str(b.get("kind") or "main") == k]
    for n, blk in enumerate(numbered, 1):
        idx = int(blk.get("index") or n)
        if not 1 <= idx <= 255 or idx in used:
            raise ProgramError(f"block number {idx}: 1..255 and no repeat")
        used.add(idx)
        name = str(blk.get("name") or f"BLOCK{idx}")[:60]
        if name in names:
            raise ProgramError(f"two blocks named {name!r}")
        names.add(name)
        blk["_name"], blk["_index"] = name, idx
        kind = str(blk.get("kind") or "main")
        if kind not in BLOCK_CODES:
            raise ProgramError(f"{name}: kind is main, subroutine or interrupt")
        blk["_kind"] = kind
        blk["_params"] = _params(blk, name) if kind == "subroutine" else []
        if kind == "subroutine":
            subs[name] = (idx, blk["_params"])
    if not any(b["_kind"] == "main" for b in blocks):
        raise ProgramError("no main block: the controller runs only main blocks")
    order = [b for k in ("subroutine", "interrupt", "main") for b in blocks if b["_kind"] == k]
    code, layouts, eno, mains_open = bytearray(), {}, 0, False
    numbers = {b["_name"]: b["_index"] for b in blocks}
    for blk in order:
        name, idx, kind = blk["_name"], blk["_index"], blk["_kind"]
        start, end, kcode = BLOCK_CODES[kind]
        if kind == "main" and not mains_open:   # fe: the main blocks begin
            code.append(0xFE)
            mains_open = True
        entries = []
        code += bytes([start, idx])
        for n, net in enumerate(blk.get("networks") or [], 1):
            if not [x for x in net if _parse_line(x)]:
                entries.append(bytes([1]) + _u16(0) + _u16(0))     # an empty network, as Happy keeps one
                continue
            try:
                c, e, eno = compile_network(_calls(_refs(net, numbers), subs), eno)
            except ProgramError as exc:
                raise ProgramError(f"{name}, network {n}: {exc}") from None
            code += c
            entries.append(e)
        if not entries:
            raise ProgramError(f"{name}: no networks")
        if len(entries) > 0xFFFF:
            raise ProgramError(f"{name}: too many networks")
        code += bytes([end])
        if kind == "subroutine":
            params = blk["_params"]
            head = bytes([sum(x["dir"] == "in" for x in params), sum(x["dir"] == "out" for x in params), 0])
            for x in params:
                head += bytes([0 if x["dir"] == "in" else 2, x["type"]]) + _vb_str(x["name"])
            if params:
                head += _vb_str(",".join(_locals(params)))
        else:
            head = b"\0"
        layouts[idx] = (_u16(idx) + _vb_str(name) + _u16(kcode) + _u16(1) + head + _u16(len(entries))
                        + b"".join(entries))
        blk["_count"] = len(entries)
    code += bytes([0xFF])
    g.sections[1] = bytes(code)

    info = g.decoded("project_info")
    _, rest = _read_str16(info, 0)
    k = _blocks_offset(info)
    count = {k: sum(1 for b in blocks if b["_kind"] == k) for k in BLOCK_CODES}
    slots = max(b["_index"] for b in blocks)   # the first byte is the numbering size, not the number of blocks
    tables = info[k + 5] if k + 5 < len(info) else 0   # the data tables stay the template's: their count as it is
    head = bytes([slots, 0x80, count["subroutine"], count["interrupt"], count["main"], tables])
    g.set_section("project_info", _str16(project) + info[rest:k] + head
                  + b"".join(layouts[b["_index"]] for b in order), compress=True)

    # symbols = address comments, then one table per block number: network count, block comment slot, one slot
    # per network (u16 byte length - 1, 0 = none; else u16 network number + UTF-16 text). Happy indexes the
    # network table by network number, so it must always be there (missing -> run-time error 9).
    items = []
    for addr, text in (comments or {}).items():
        raw = str(text).encode("utf-16-le")[:510]
        if raw:
            items.append(_u16(encode_address(addr)) + _u16(0) + _u16(len(raw) - 1) + raw)
    tables = b""
    by_index = {b["_index"]: b for b in blocks}
    for index in range(1, slots + 1):
        blk = by_index.get(index)
        if blk is None:
            tables += bytes(4)  # an empty slot still occupies its block number
            continue
        count = blk.pop("_count")
        notes = {int(k): str(v) for k, v in (blk.get("network_comments") or {}).items() if str(v)}
        for k in notes:
            if not 1 <= k <= count:
                raise ProgramError(f"{blk.get('name')}: network comment for network {k}, but there are {count}")
        table = _u16(count) + _u16(0)
        for k in range(1, count + 1):
            raw = notes.get(k, "").encode("utf-16-le")[:2000]
            table += _u16(len(raw) - 1) + _u16(k) + raw if raw else _u16(0)
        tables += table
    g.set_section("symbols", _u16(len(items)) + b"".join(items) + tables, compress=True)
    for blk in blocks:
        for key in ("_name", "_index", "_kind", "_params"):
            blk.pop(key, None)
    return gpc.dumps(g)


# ------------------------------------------------------------------------------------------------ read back
BLOCK_KINDS = {0: "main", 1: "subroutine", 2: "interrupt"}
TERMINATORS = {0xF9, 0xFB, 0xFD}
BLOCK_STARTS = {0xF8: "main", 0xFA: "subroutine", 0xFC: "interrupt"}


SFROM = 0x05
STO = 0x13
NOT_OUTPUTS = {0x14}   # STEND closes a step: an input in the layout
# STL starts a step like a contact starts a network: its entry has one more byte, the contact kind (d9 = LD).
ENTRY_EXTRA = {0x04: 1}
# Instructions without a power flow input (STL, MCR, LBL, NEXT...): their output record has no ENO byte — 6 bytes.
NO_POWER = {op for op, (_n, _f6, _nin, power, _pins) in gpcops.OPS.items() if not power}


def _layout_entry(b: bytes, i: int, wide_entries: bool, ops=None) -> tuple:
    """One network layout -> ((kind, W, H), next index). Every instruction has a 2-byte head in files from format
    02 02 01 40 on (none before); an output adds 7 bytes, and as many more as bits are set in its last byte; an
    instruction without power flow (NO_POWER) 6 bytes. ops — the opcodes of the W instructions (from S2), when known."""
    kind = b[i]
    w, h = struct.unpack_from("<HH", b, i + 1)
    mask = int.from_bytes(b[i + 5:i + 5 + (w + 7) // 8], "little")
    j = i + 5 + (w + 7) // 8
    for n in range(w):
        j += 2 if wide_entries else 0
        if ops is not None and n < len(ops):
            j += ENTRY_EXTRA.get(ops[n], 0)
        if mask >> n & 1:
            if ops is not None and n < len(ops) and ops[n] in NO_POWER:
                j += 6
                continue
            if j + 7 > len(b):
                raise ProgramError("network layout runs past the project info")
            j += 7 + bin(b[j + 6]).count("1")
    return (kind, w, h), j


def _network_ops(code: bytes, j, kind: int, w: int, minor: int) -> tuple:
    """The opcodes of a network's W instructions in S2 from j, and where the next network starts (None: unknown)."""
    if j is None:
        return None, None
    try:
        if kind == 1 and w:
            _, j, _ = _disassemble(code, j, minor)
        ops = []
        for _ in range(w):
            ops.append(code[j])
            _, j, _ = _disassemble(code, j, minor)
        return ops, j
    except (ProgramError, IndexError, struct.error):
        return None, None


def _layout_blocks(info: bytes, i: int, count: int, wide_entries: bool, code: bytes | None = None,
                   minor: int = 0x0D, starts: dict | None = None) -> tuple:
    if starts is None:
        starts = _program_blocks(code, minor)[0] if code is not None else {}
    out = []
    for _ in range(count):
        idx = struct.unpack_from("<H", info, i)[0]
        if not 0 < idx < 256:
            raise ProgramError(f"block number {idx}")
        name, i = _read_vb_str(info, i + 2)
        if not name or not name.isprintable():
            raise ProgramError("block name is not text")
        kind, lang = struct.unpack_from("<HH", info, i)
        i += 4
        if kind not in BLOCK_KINDS or lang > 2:
            raise ProgramError(f"block {name!r}: kind {kind}, language {lang}")
        if lang != 1:
            # FBD (the help examples and_or_xor, eno): box positions instead of network layouts. The program is
            # whole in S2, so the block is read as one network of all its instructions; the drawing is not taken.
            # Its record length is not known — only as the last block of the list.
            if len(out) != count - 1 or idx not in starts:
                raise ProgramError(f"block {name!r}: FBD not as the last block")
            j, w = starts[idx][1], 0
            while code[j] not in TERMINATORS:
                _, j, _ = _disassemble(code, j, minor)
                w += 1
            out.append({"index": idx, "name": name, "kind": BLOCK_KINDS[kind], "params": [], "language": "FBD",
                        "networks": [(0, w, 0)]})
            return out, len(info)
        params = []
        if kind in (0, 2):   # a main block and an interrupt: one byte 00; a subroutine: its parameters
            i += 1
        else:
            nin, nout = info[i], info[i + 1]
            i += 3
            for n in range(nin + nout):
                ptype = info[i + 1]
                pname, i = _read_vb_str(info, i + 2)
                params.append({"name": pname, "dir": "in" if n < nin else "out", "type": ptype})
            if params:
                _locals, i = _read_vb_str(info, i)
        nn = struct.unpack_from("<H", info, i)[0]
        i += 2
        nets, raw = [], []
        at = starts.get(idx, (None, None))[1]
        for _ in range(nn):
            w = struct.unpack_from("<H", info, i + 1)[0]
            ops, at = _network_ops(code, at, info[i], w, minor) if code is not None else (None, None)
            i0 = i
            e, i = _layout_entry(info, i, wide_entries, ops)
            nets.append(e)
            raw.append(info[i0:i])
        out.append({"index": idx, "name": name, "kind": BLOCK_KINDS[kind], "params": params, "language": "LD",
                    "networks": nets, "entries": raw})
    return out, i


def _walk(code: bytes, start: int, networks, minor: int = 0x0D) -> int:
    """Decode the instructions the layout gives a block from start; the index after them."""
    j = start
    for (t, w, _h) in networks:
        for _ in range(w + (1 if t == 1 and w else 0)):
            _, j, _ = _disassemble(code, j, minor)
    return j


def _fits(blocks: list, code: bytes, minor: int = 0x0D) -> bool:
    """Every block of the layout is in the program with its kind, and its instructions end at its terminator."""
    starts, _ = _program_blocks(code, minor)
    try:
        for b in blocks:
            kind, j = starts[b["index"]]
            if kind != b["kind"] or code[_walk(code, j, b["networks"], minor)] not in TERMINATORS:
                return False
    except (KeyError, ProgramError, IndexError, struct.error):
        return False
    return True


def _parse_blocks(info: bytes, version: str = "02 02 04 40", code: bytes | None = None) -> list:
    """The block list at the end of the project info: header (?, 80, subroutines, interrupts, main blocks, data
    tables), the data tables, then every block with its network layouts. Must end exactly at the end of S3; when data
    tables stand before the blocks, the start is searched, and with the program given the layout must also fit it."""
    k = _table_end(info)
    if k < 0:
        raise ProgramError("project info has no block list")
    if info[k + 1] != 0x80:
        raise ProgramError(f"block list header {info[k:k + 6].hex(' ')}")
    count = info[k + 2] + info[k + 3] + info[k + 4]
    tables = info[k + 5]
    minor = int(version.split()[2], 16)
    starts = [k + 6] if not tables else range(k + 6, len(info))   # data tables are skipped by finding the blocks
    in_code = _program_blocks(code, minor)[0] if code is not None else {}
    for wide_entries in ((True, False) if minor >= 1 else (False, True)):
        for start in starts:
            try:
                blocks, end = _layout_blocks(info, start, count, wide_entries, code, minor, in_code)
            except (ProgramError, IndexError, struct.error):
                continue
            if end == len(info) and (not tables or code is None or _fits(blocks, code, minor)):
                return blocks
    raise ProgramError("the block list does not add up to the end of the project info")


def _const(v: int) -> str:
    return f"K{v if v < 0x8000 else v - 0x10000}"


def _fmt(value, kind: str) -> str:
    if kind == "addr":
        return "-" if value == 0xFFFF else decode_address(value)
    if kind == "ip":
        return value
    if kind == "en":
        return f"EN={decode_address(value)}"
    if kind == "float":
        # Keep the traditional display when it is lossless; nine digits suffice for binary32.
        for precision in range(6, 10):
            text = format(value, f".{precision}g")
            if struct.pack("<f", float(text)) == struct.pack("<f", value):
                return text
        return text
    if kind == "const32":   # a 4-byte constant is written as it is: K50000, K-1
        return f"K{value}"
    if kind == "const" and isinstance(value, int) and -0x8000 <= value < 0x10000:
        return _const(value)
    return f"K{value}"


def _disassemble(code: bytes, i: int, minor: int = 0x0D) -> tuple:
    """One instruction at i -> (text, next index, is_output). Raises ProgramError when unknown. minor — the format
    (02 02 xx 40) of the file: some instructions had fewer inputs in older versions (gpcops.LATER_PINS)."""
    op = code[i]
    if 0xDD <= op <= 0xE0:
        op -= BRANCH
    if op in NAMES and NAMES[op] in CONTACTS:
        return f"{NAMES[op]} {decode_address(struct.unpack_from('<H', code, i + 1)[0])}", i + 3, False
    if op in NAMES and NAMES[op] in STACK:
        return NAMES[op], i + 1, False
    if code[i] == 0xEB:
        return "CRO", i + 1, False
    if code[i] == SFROM:   # «from step»: a prefix and the contact naming the step make one instruction
        text, j, _ = _disassemble(code, i + 1, minor)
        return f"SFROM {text}", j, False
    if op == gpcops.COMPARE_CONTACT:
        name, args, j, _branch = gpcops.compare_contact(code, i, _fmt)
        return f"{name} {', '.join(args)}", j, False
    # the hand-written forms below need the rung's power flow; a box fed from another box goes to gpcops
    at = 3 if op in COUNTERS.values() or op == CTUD else 2
    standard = code[i + at:i + at + 2] == b"\x06\x42"
    if op in COILS.values() and standard:
        a = struct.unpack_from("<H", code, i + 4)[0]
        return f"{NAMES[op]} {decode_address(a)}", i + 6, True
    if op == CTUD and standard:
        fl = code[i + 2]
        d, pv, a = struct.unpack_from("<HHH", code, i + 5)
        preset = _const(pv) if fl & 0x30 == 0x20 else decode_address(pv)
        return f"CTUD {decode_address(a)}, {preset}, {decode_address(d)}", i + 11, True
    if (op in TIMERS.values() or op in COUNTERS.values()) and standard:
        k = 1 if op in COUNTERS.values() else 0
        fl = code[i + 1 + k]
        pv, a = struct.unpack_from("<HH", code, i + 4 + k)
        preset = _const(pv) if fl & 0x0C == 0x08 else decode_address(pv)
        extra = ""
        if op in TIMERS.values():
            extra = ", " + {v: n for n, v in TIMEBASE.items()}.get(fl & 0xC0, f"base{fl >> 6}")
        return f"{NAMES[op]} {decode_address(a)}, {preset}{extra}", i + 8 + k, True
    for name, (opc, nin) in BOXES.items():
        if (op == opc and code[i + 3:i + 5] == b"\x06\x42" and code[i + 1] == 0
                and all((code[i + 2] >> (2 * (k + 1))) & 3 != 3 for k in range(nin))):
            fl = code[i + 2]
            vals = struct.unpack_from("<" + "H" * (nin + 1), code, i + 5)
            args = []
            for k, v in enumerate(vals[:nin]):
                args.append(_const(v) if (fl >> (2 * (k + 1))) & 3 == 2 else decode_address(v))
            j = i + 5 + 2 * (nin + 1)
            if j < len(code) and code[j] == 0xF3:
                j += 3
            return f"{name} {', '.join(args + [decode_address(vals[-1])])}", j, True
    try:
        name, args, j, _eno = gpcops.decode(code, i, _fmt, minor)
    except (gpcops.DecodeError, IndexError, struct.error) as exc:
        raise ProgramError(f"opcode 0x{code[i]:02x} at {i} is not decoded yet ({exc})") from None
    return (f"{name} {', '.join(args)}" if args else name), j, gpcops.OPS[code[i]][3]


def _program_blocks(code: bytes, minor: int = 0x0D) -> tuple:
    """S2 -> ({block number: (kind, start)}, error). Subroutines (fa..fb) and interrupts (fc..fd) come first, fe opens
    the main blocks (f8..f9), ff ends the program. Walking needs every instruction's length, so an unknown opcode
    stops the walk; the blocks found before it are still returned."""
    starts, i = {}, 0
    try:
        while i < len(code) and code[i] != 0xFF:
            if code[i] == 0xFE:
                i += 1
                continue
            if code[i] not in BLOCK_STARTS:
                return starts, f"unexpected byte 0x{code[i]:02x} at {i} between blocks"
            starts[code[i + 1]] = (BLOCK_STARTS[code[i]], i + 2)
            i += 2
            while code[i] not in TERMINATORS:
                _, i, _ = _disassemble(code, i, minor)
            i += 1
    except (ProgramError, IndexError, struct.error) as exc:
        return starts, str(exc)
    return starts, ""


def read(data) -> dict:
    """.gpc bytes or path -> {project, modules, blocks: [{name, kind, params, networks: [[IL...]]}], comments,
    network_comments, complete, problem}. Blocks are listed in the order of the project tree."""
    g = gpc.loads(data) if isinstance(data, (bytes, bytearray)) else gpc.load(data)
    info = g.decoded("project_info")
    # project files before format 02 02 03 40 store every length (names, comments) in one byte, later ones in two
    wide = int(g.version.split()[2], 16) >= 3
    project, _ = (_read_str16 if wide else _read_vb_str)(info, 0)
    result = {"project": project, "version": g.version, "blocks": [], "comments": {}, "complete": True,
              "modules": gpchw.modules(g.section("hardware"))}
    code = g.section("program")
    minor = int(g.version.split()[2], 16)
    try:
        blocks = _parse_blocks(info, g.version, code)
    except (ProgramError, IndexError, struct.error) as exc:
        blocks = []
        result["complete"] = False
        result["problem"] = f"список блоков не разобран: {exc}"
    starts, problem = _program_blocks(code, minor)
    if problem:
        result["complete"] = False
        result.setdefault("problem", problem)
    for b in blocks:
        kind, j = starts.get(b["index"], (b["kind"], None))
        if kind != b["kind"]:
            result["complete"] = False
            result.setdefault("problem", f"блок {b['name']!r}: в раскладке {b['kind']}, в программе {kind}")
        nets = []
        for (t, w, h) in b["networks"]:
            if j is None:
                result["complete"] = False
                break
            lines, count = [], 0
            try:
                if t == 1 and w:   # «LD SM0» of a rail is in the stream but not in W; an empty network has none
                    text, j, _ = _disassemble(code, j, minor)
                    lines.append(text)
                while count < w:
                    text, j, _ = _disassemble(code, j, minor)
                    lines.append(text)
                    count += 1
            except (ProgramError, IndexError, struct.error) as exc:
                lines.append(f"// {exc}")
                result["complete"] = False
                j = None
            if t != 1 and len(lines) > 1 and lines[0].strip().upper() == "LD SM0":
                nxt = _parse_line(lines[1])
                if nxt and nxt[0] not in CONTACTS and nxt[0] not in STACK:
                    lines[0] = "LD SM0 // контакт"   # drawn as a contact, not the rail: compile_network keeps it so
            nets.append(lines)
        if j is not None and (j >= len(code) or code[j] not in TERMINATORS):
            result["complete"] = False
            result.setdefault("problem", f"блок {b['name']!r}: инструкций в программе больше, чем в раскладке")
        result["blocks"].append({"index": b["index"], "name": b["name"], "kind": b["kind"], "params": b["params"],
                                 "language": b.get("language", "LD"), "networks": nets})
    if not blocks:
        result["complete"] = False
    try:
        s4 = g.decoded("symbols")
        if len(s4) >= 2:
            n = struct.unpack_from("<H", s4, 0)[0]
            k = 2
            hdr, step = ("<HHH", 6) if wide else ("<HHB", 5)
            for _ in range(n):
                a, _z, L = struct.unpack_from(hdr, s4, k)
                k += step
                result["comments"][decode_address(a)] = s4[k:k + L + 1].decode("utf-16-le", "replace")
                k += L + 1
            # then one network comment table per block number 1..: count, block comment, a slot per network
            w = 2 if wide else 1
            by_index = {b["index"]: out for b, out in zip(blocks, result["blocks"])}
            number = 0
            while k + 2 + w <= len(s4):
                number += 1
                nn = struct.unpack_from("<H", s4, k)[0]
                bc = int.from_bytes(s4[k + 2:k + 2 + w], "little")
                k += 2 + w
                if bc:
                    k += bc + 1
                notes = {}
                for _ in range(nn):
                    L = int.from_bytes(s4[k:k + w], "little")
                    k += w
                    if L:
                        no = struct.unpack_from("<H", s4, k)[0]
                        notes[no] = s4[k + 2:k + 3 + L].decode("utf-16-le", "replace")
                        k += 3 + L
                if number in by_index:
                    by_index[number]["network_comments"] = notes
            if len(result["blocks"]) == 1:
                result["network_comments"] = result["blocks"][0].get("network_comments", {})
    except Exception:
        pass
    return result
