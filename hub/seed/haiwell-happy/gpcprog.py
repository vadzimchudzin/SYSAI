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

TEMPLATE = pathlib.Path(__file__).with_name("templates") / "empty_ac10s0r.gpc"

# area: (base, count). Bit and word areas share one 16-bit address space.
BIT_AREAS = {"X": (0x0000, 1536), "Y": (0x0600, 1536), "M": (0x0C00, 12288), "T": (0x3C00, 1024),
             "C": (0x4000, 512), "SM": (0x4200, 11776), "S": (0x7000, 2048), "LM": (0x7800, 2048)}
WORD_AREAS = {"AI": (0x8000, 256), "AQ": (0x8100, 256), "V": (0x8200, 14848), "TV": (0xBC00, 1024),
              "CV": (0xC000, 1024), "SV": (0xC400, 15360)}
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


def compile_network(lines, eno_next: int) -> tuple:
    """One network -> (bytecode, layout entry, eno_next). Raises ProgramError on anything unsupported."""
    code, kinds = bytearray(), []
    ins = [p for p in (_parse_line(x) for x in lines) if p]
    if not ins:
        raise ProgramError("empty network")
    first_op, first_args = ins[0]
    rail = first_op == "LD" and first_args and encode_address(first_args[0]) == SM0 and len(ins) > 1 \
        and ins[1][0] not in CONTACTS and ins[1][0] not in STACK
    if rail:
        kind = 1
    elif first_op in NETWORK_KIND:
        kind = NETWORK_KIND[first_op]
    else:
        raise ProgramError(f"a network starts with LD/LDI/LDU/LDD, not {first_op}")
    branches = 0   # LD inside a network opens a branch; ORB/ANB closes it. An output with one open is not a network
    for n, (op, args) in enumerate(ins):
        if op in NETWORK_KIND and n > 0:
            branches += 1
        elif op in ("ORB", "ANB", "ANDB"):
            if branches == 0:
                raise ProgramError(f"{op} without a branch: open one with LD/LDI before it")
            branches -= 1
        elif branches and op not in CONTACTS and op not in STACK and op != "END":
            raise ProgramError(f"{op}: {branches} branch(es) opened by LD are not closed with ORB/ANB — "
                               "a second rung goes into its own network")
        if op in CONTACTS:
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
            code += bytes([COILS[op], 0]) + _u16(POWER) + _u16(encode_address(args[0]))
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
            if len(args) < 2:
                raise ProgramError(f"{op} takes a timer/counter and a preset: {op} T0, K50")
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
        else:
            raise ProgramError(f"instruction {op} is not supported by the writer yet")
    if not any(k in "oe" for k in kinds):
        raise ProgramError("a network needs an output (OUT/SET/RST/TON/MOV ...)")
    w = len(kinds)
    h = sum(1 for k in kinds if k in "oe")
    mask = sum(1 << i for i, k in enumerate(kinds) if k in "oe")
    body = b"".join(b"\0\0" if k == "i" else bytes([0, 0, 0, 1 if k == "e" else 0, 0, 0, 0, 0, 0]) for k in kinds)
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


def _blocks_offset(info: bytes) -> int:
    k = info.rfind(_TABLE_END)
    if k < 0:
        raise ProgramError("template project info has no block list")
    return k + len(_TABLE_END)


def build(networks, *, project="SYSAI project", block="MAIN", comments=None, network_comments=None,
          template=None) -> bytes:
    """networks: list of lists of IL lines ("LD X0", "OUT Y0" or ("TON", "T0", "K50")).
    comments: {address: text}; network_comments: {1-based network number: text}. Returns the .gpc bytes."""
    g = gpc.load(template or TEMPLATE)
    code, entries, eno = bytearray(), [], 0
    for n, net in enumerate(networks, 1):
        try:
            c, e, eno = compile_network(net, eno)
        except ProgramError as exc:
            raise ProgramError(f"network {n}: {exc}") from None
        code += c
        entries.append(e)
    if not entries:
        raise ProgramError("no networks")
    if len(entries) > 0xFFFF:
        raise ProgramError("too many networks")
    g.sections[1] = bytes([0xFE, 0xF8, 0x01]) + bytes(code) + bytes([0xF9, 0xFF])

    info = g.decoded("project_info")
    _, rest = _read_str16(info, 0)
    k = _blocks_offset(info)
    blocks = bytes.fromhex("01 80 00 00 01 00") + _u16(1) + _vb_str(block) + bytes.fromhex("00 00 01 00 00") \
        + _u16(len(entries)) + b"".join(entries)
    g.set_section("project_info", _str16(project) + info[rest:k] + blocks, compress=True)

    # symbols = address comments, then one table per block: network count, block comment slot, one slot per
    # network (u16 byte length - 1, 0 = none; else u16 network number + UTF-16 text). Happy indexes the
    # network table by network number, so it must always be there (missing -> run-time error 9).
    items = []
    for addr, text in (comments or {}).items():
        raw = str(text).encode("utf-16-le")[:510]
        if raw:
            items.append(_u16(encode_address(addr)) + _u16(0) + _u16(len(raw) - 1) + raw)
    notes = {int(k): str(v) for k, v in (network_comments or {}).items() if str(v)}
    for k in notes:
        if not 1 <= k <= len(entries):
            raise ProgramError(f"network comment for network {k}, but there are {len(entries)} networks")
    table = _u16(len(entries)) + _u16(0)
    for k in range(1, len(entries) + 1):
        raw = notes.get(k, "").encode("utf-16-le")[:2000]
        table += _u16(len(raw) - 1) + _u16(k) + raw if raw else _u16(0)
    g.set_section("symbols", _u16(len(items)) + b"".join(items) + table, compress=True)
    return gpc.dumps(g)


# ------------------------------------------------------------------------------------------------ read back
def _entry_len(b: bytes, i: int) -> int:
    w, h = struct.unpack_from("<HH", b, i + 1)
    return 5 + (w + 7) // 8 + 2 * w + 9 * h - 2 * h


def _parse_blocks(info: bytes) -> list:
    i = _blocks_offset(info) + 6
    out = []
    while i < len(info) - 4:
        idx = struct.unpack_from("<H", info, i)[0]
        name, i = _read_vb_str(info, i + 2)
        i += 5
        nn = struct.unpack_from("<H", info, i)[0]
        i += 2
        ents = []
        for _ in range(nn):
            L = _entry_len(info, i)
            t, w, h = info[i], *struct.unpack_from("<HH", info, i + 1)
            ents.append((t, w, h))
            i += L
        out.append({"index": idx, "name": name, "networks": ents})
    return out


def _disassemble(code: bytes, i: int) -> tuple:
    """One instruction at i -> (text, next index, is_output). Raises ProgramError when unknown."""
    op = code[i]
    if 0xDD <= op <= 0xE0:
        op -= BRANCH
    if op in NAMES and NAMES[op] in CONTACTS:
        return f"{NAMES[op]} {decode_address(struct.unpack_from('<H', code, i + 1)[0])}", i + 3, False
    if op in NAMES and NAMES[op] in STACK:
        return NAMES[op], i + 1, False
    if op in COILS.values():
        a = struct.unpack_from("<H", code, i + 4)[0]
        return f"{NAMES[op]} {decode_address(a)}", i + 6, True
    if op == CTUD:
        fl = code[i + 2]
        d, pv, a = struct.unpack_from("<HHH", code, i + 5)
        preset = f"K{pv if pv < 0x8000 else pv - 0x10000}" if fl & 0x30 == 0x20 else decode_address(pv)
        return f"CTUD {decode_address(a)}, {preset}, {decode_address(d)}", i + 11, True
    if op in TIMERS.values() or op in COUNTERS.values():
        k = 1 if op in COUNTERS.values() else 0
        fl = code[i + 1 + k]
        pv, a = struct.unpack_from("<HH", code, i + 4 + k)
        preset = f"K{pv if pv < 0x8000 else pv - 0x10000}" if fl & 0x0C == 0x08 else decode_address(pv)
        extra = ""
        if op in TIMERS.values():
            extra = ", " + {v: n for n, v in TIMEBASE.items()}.get(fl & 0xC0, f"base{fl >> 6}")
        return f"{NAMES[op]} {decode_address(a)}, {preset}{extra}", i + 8 + k, True
    for name, (opc, nin) in BOXES.items():
        if op == opc:
            fl = code[i + 2]
            vals = struct.unpack_from("<" + "H" * (nin + 1), code, i + 5)
            args = []
            for k, v in enumerate(vals[:nin]):
                args.append(f"K{v if v < 0x8000 else v - 0x10000}" if (fl >> (2 * (k + 1))) & 3 == 2 else decode_address(v))
            j = i + 5 + 2 * (nin + 1)
            if j < len(code) and code[j] == 0xF3:
                j += 3
            return f"{name} {', '.join(args + [decode_address(vals[-1])])}", j, True
    raise ProgramError(f"opcode 0x{op:02x} at {i} is not decoded yet")


def read(data) -> dict:
    """.gpc bytes or path -> {project, blocks: [{name, networks: [[IL...]]}], comments, raw_tail}."""
    g = gpc.loads(data) if isinstance(data, (bytes, bytearray)) else gpc.load(data)
    info = g.decoded("project_info")
    # project files before format 02 02 03 40 store every length (names, comments) in one byte, later ones in two
    wide = int(g.version.split()[2], 16) >= 3
    project, _ = (_read_str16 if wide else _read_vb_str)(info, 0)
    try:
        blocks = _parse_blocks(info)
    except Exception:
        blocks = []
    code = g.section("program")
    result = {"project": project, "version": g.version, "blocks": [], "comments": {}, "complete": True}
    i = 0
    by_id = {}
    while i < len(code):
        op = code[i]
        if op in (0xF8, 0xFA, 0xFC):
            bid, i = code[i + 1], i + 2
            by_id[bid] = i
            depth = 0
            while i < len(code) and code[i] not in (0xF9, 0xFB, 0xFD):
                try:
                    _, i, _ = _disassemble(code, i)
                except ProgramError:
                    break
            i += 1
        else:
            i += 1
    for b in blocks:
        start = by_id.get(b["index"])
        nets = []
        j = start
        for (t, w, h) in b["networks"]:
            if j is None:
                break
            lines, count = [], 0
            try:
                if t == 1:
                    text, j, _ = _disassemble(code, j)
                    lines.append(text)
                while count < w:
                    text, j, _ = _disassemble(code, j)
                    lines.append(text)
                    count += 1
            except ProgramError as exc:
                lines.append(f"// {exc}")
                result["complete"] = False
                j = None
            nets.append(lines)
        result["blocks"].append({"name": b["name"], "networks": nets})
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
            notes = {}
            w = 2 if wide else 1
            if len(result["blocks"]) == 1 and k + 2 + w <= len(s4):
                nn = struct.unpack_from("<H", s4, k)[0]
                k += 2 + w
                for _ in range(nn):
                    L = int.from_bytes(s4[k:k + w], "little")
                    k += w
                    if L:
                        no = struct.unpack_from("<H", s4, k)[0]
                        notes[no] = s4[k + 2:k + 3 + L].decode("utf-16-le", "replace")
                        k += 3 + L
            result["network_comments"] = notes
    except Exception:
        pass
    return result
