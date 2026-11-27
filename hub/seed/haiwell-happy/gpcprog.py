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
        if t == 5 and re.fullmatch(r"[Kk]?-?\d+(\.\d*)?([eE]-?\d+)?", text):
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
    elif _compare(first_op) and _compare(first_op)[0] == "LD":
        kind = 2   # what Happy writes for a network opened by a compare contact
    else:
        raise ProgramError(f"a network starts with LD/LDI/LDU/LDD or a compare LD=, LD>…, not {first_op}")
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
        elif gpcops.opcode_of(op)[0] is not None:
            # every other instruction of Happy's table (D.MOV, TCPMDR, PID, SHL …): a box gets its ENO like MOV
            opc = gpcops.opcode_of(op)[0]
            eno = gpcops.OPS[opc][3] and gpcops.has_eno(opc)
            try:
                code += gpcops.encode(op, args, encode_address, ENO_BASE + eno_next if eno else None)
            except (gpcops.DecodeError, struct.error) as exc:
                raise ProgramError(f"{op}: {exc}") from None
            if eno:
                eno_next += 1
            kinds.append("e" if eno else "o")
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
          template=None, s1=None) -> bytes:
    """One main block. networks: list of lists of IL lines ("LD X0", "OUT Y0" or ("TON", "T0", "K50")).
    comments: {address: text}; network_comments: {1-based network number: text}. Returns the .gpc bytes."""
    return build_project([{"name": block, "networks": networks, "network_comments": network_comments or {}}],
                         project=project, comments=comments, template=template, s1=s1)


def build_project(blocks, *, project="SYSAI project", comments=None, template=None, s1=None) -> bytes:
    """blocks: [{name, networks, network_comments}] — main blocks, run by the controller in this order (the way
    the object projects are made: a block per mechanism). Blocks are numbered 1..n; S3 lists them in that order
    with the header n, 80, 0 subroutines, 0 interrupts, n main blocks, 0 data tables; symbols keep one network
    comment table per block number. s1: the hardware section to put instead of the template's (gpchw.build_s1)."""
    if not blocks:
        raise ProgramError("no blocks")
    if len(blocks) > 255:
        raise ProgramError("more than 255 blocks")
    g = gpc.load(template or TEMPLATE)
    if s1 is not None:
        g.sections[0] = bytes(s1)
    code, layouts, eno, names = bytearray([0xFE]), [], 0, set()
    for idx, blk in enumerate(blocks, 1):
        name = str(blk.get("name") or f"BLOCK{idx}")[:60]
        if name in names:
            raise ProgramError(f"two blocks named {name!r}")
        names.add(name)
        entries = []
        code += bytes([0xF8, idx])
        for n, net in enumerate(blk.get("networks") or [], 1):
            if not [x for x in net if _parse_line(x)]:
                entries.append(bytes([1]) + _u16(0) + _u16(0))     # an empty network, as Happy keeps one
                continue
            try:
                c, e, eno = compile_network(net, eno)
            except ProgramError as exc:
                raise ProgramError(f"{name}, network {n}: {exc}") from None
            code += c
            entries.append(e)
        if not entries:
            raise ProgramError(f"{name}: no networks")
        if len(entries) > 0xFFFF:
            raise ProgramError(f"{name}: too many networks")
        code += bytes([0xF9])
        layouts.append(_u16(idx) + _vb_str(name) + bytes.fromhex("00 00 01 00 00") + _u16(len(entries))
                       + b"".join(entries))
        blk["_count"] = len(entries)
    code += bytes([0xFF])
    g.sections[1] = bytes(code)

    info = g.decoded("project_info")
    _, rest = _read_str16(info, 0)
    k = _blocks_offset(info)
    n = len(blocks)
    head = bytes([n, 0x80, 0, 0, n, 0])
    g.set_section("project_info", _str16(project) + info[rest:k] + head + b"".join(layouts), compress=True)

    # symbols = address comments, then one table per block number: network count, block comment slot, one slot
    # per network (u16 byte length - 1, 0 = none; else u16 network number + UTF-16 text). Happy indexes the
    # network table by network number, so it must always be there (missing -> run-time error 9).
    items = []
    for addr, text in (comments or {}).items():
        raw = str(text).encode("utf-16-le")[:510]
        if raw:
            items.append(_u16(encode_address(addr)) + _u16(0) + _u16(len(raw) - 1) + raw)
    tables = b""
    for blk in blocks:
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
    return gpc.dumps(g)


# ------------------------------------------------------------------------------------------------ read back
BLOCK_KINDS = {0: "main", 1: "subroutine", 2: "interrupt"}
TERMINATORS = {0xF9, 0xFB, 0xFD}
BLOCK_STARTS = {0xF8: "main", 0xFA: "subroutine", 0xFC: "interrupt"}


def _layout_entry(b: bytes, i: int, wide_entries: bool) -> tuple:
    """One network layout -> ((kind, W, H), next index). Every instruction has a 2-byte head in files from format
    02 02 01 40 on (none before); an output adds 7 bytes, and as many more as bits are set in its last byte."""
    kind = b[i]
    w, h = struct.unpack_from("<HH", b, i + 1)
    mask = int.from_bytes(b[i + 5:i + 5 + (w + 7) // 8], "little")
    j = i + 5 + (w + 7) // 8
    for n in range(w):
        j += 2 if wide_entries else 0
        if mask >> n & 1:
            if j + 7 > len(b):
                raise ProgramError("network layout runs past the project info")
            j += 7 + bin(b[j + 6]).count("1")
    return (kind, w, h), j


def _layout_blocks(info: bytes, i: int, count: int, wide_entries: bool) -> tuple:
    out = []
    for _ in range(count):
        idx = struct.unpack_from("<H", info, i)[0]
        if not 0 < idx < 256:
            raise ProgramError(f"block number {idx}")
        name, i = _read_vb_str(info, i + 2)
        if not name or not name.isprintable():
            raise ProgramError("block name is not text")
        kind, one = struct.unpack_from("<HH", info, i)
        i += 4
        if kind not in BLOCK_KINDS or one > 1:
            raise ProgramError(f"block {name!r}: kind {kind}")
        params = []
        if kind == 0:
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
        nets = []
        for _ in range(nn):
            e, i = _layout_entry(info, i, wide_entries)
            nets.append(e)
        out.append({"index": idx, "name": name, "kind": BLOCK_KINDS[kind], "params": params, "networks": nets})
    return out, i


def _walk(code: bytes, start: int, networks) -> int:
    """Decode the instructions the layout gives a block from start; the index after them."""
    j = start
    for (t, w, _h) in networks:
        for _ in range(w + (1 if t == 1 and w else 0)):
            _, j, _ = _disassemble(code, j)
    return j


def _fits(blocks: list, code: bytes) -> bool:
    """Every block of the layout is in the program with its kind, and its instructions end at its terminator."""
    starts, _ = _program_blocks(code)
    try:
        for b in blocks:
            kind, j = starts[b["index"]]
            if kind != b["kind"] or code[_walk(code, j, b["networks"])] not in TERMINATORS:
                return False
    except (KeyError, ProgramError, IndexError, struct.error):
        return False
    return True


def _parse_blocks(info: bytes, version: str = "02 02 04 40", code: bytes | None = None) -> list:
    """The block list at the end of the project info: header (?, 80, subroutines, interrupts, main blocks, data
    tables), the data tables, then every block with its network layouts. Must end exactly at the end of S3; when data
    tables stand before the blocks, the start is searched, and with the program given the layout must also fit it."""
    k = info.find(_TABLE_END)
    if k < 0:
        raise ProgramError("project info has no block list")
    while info[k:k + len(_TABLE_END)] == _TABLE_END:
        k += len(_TABLE_END)
    if info[k + 1] != 0x80:
        raise ProgramError(f"block list header {info[k:k + 6].hex(' ')}")
    count = info[k + 2] + info[k + 3] + info[k + 4]
    tables = info[k + 5]
    minor = int(version.split()[2], 16)
    starts = [k + 6] if not tables else range(k + 6, len(info))   # data tables are skipped by finding the blocks
    for wide_entries in ((True, False) if minor >= 1 else (False, True)):
        for start in starts:
            try:
                blocks, end = _layout_blocks(info, start, count, wide_entries)
            except (ProgramError, IndexError, struct.error):
                continue
            if end == len(info) and (not tables or code is None or _fits(blocks, code)):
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
        return f"{value:g}"
    if kind == "const" and isinstance(value, int) and -0x8000 <= value < 0x10000:
        return _const(value)
    return f"K{value}"


def _disassemble(code: bytes, i: int) -> tuple:
    """One instruction at i -> (text, next index, is_output). Raises ProgramError when unknown."""
    op = code[i]
    if 0xDD <= op <= 0xE0:
        op -= BRANCH
    if op in NAMES and NAMES[op] in CONTACTS:
        return f"{NAMES[op]} {decode_address(struct.unpack_from('<H', code, i + 1)[0])}", i + 3, False
    if op in NAMES and NAMES[op] in STACK:
        return NAMES[op], i + 1, False
    if code[i] == 0xEB:
        return "CRO", i + 1, False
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
        if op == opc and code[i + 3:i + 5] == b"\x06\x42" and code[i + 1] == 0:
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
        name, args, j, _eno = gpcops.decode(code, i, _fmt)
    except (gpcops.DecodeError, IndexError, struct.error) as exc:
        raise ProgramError(f"opcode 0x{code[i]:02x} at {i} is not decoded yet ({exc})") from None
    return (f"{name} {', '.join(args)}" if args else name), j, gpcops.OPS[code[i]][3]


def _program_blocks(code: bytes) -> tuple:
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
                _, i, _ = _disassemble(code, i)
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
    try:
        blocks = _parse_blocks(info, g.version, code)
    except (ProgramError, IndexError, struct.error) as exc:
        blocks = []
        result["complete"] = False
        result["problem"] = f"список блоков не разобран: {exc}"
    starts, problem = _program_blocks(code)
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
                    text, j, _ = _disassemble(code, j)
                    lines.append(text)
                while count < w:
                    text, j, _ = _disassemble(code, j)
                    lines.append(text)
                    count += 1
            except (ProgramError, IndexError, struct.error) as exc:
                lines.append(f"// {exc}")
                result["complete"] = False
                j = None
            nets.append(lines)
        if j is not None and (j >= len(code) or code[j] not in TERMINATORS):
            result["complete"] = False
            result.setdefault("problem", f"блок {b['name']!r}: инструкций в программе больше, чем в раскладке")
        result["blocks"].append({"name": b["name"], "kind": b["kind"], "params": b["params"], "networks": nets})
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
