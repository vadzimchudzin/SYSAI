"""Dump the block list of S3 next to the instructions S2 has for it — to see the layout records of instructions the
reader does not take yet.

    .venv/bin/python tools/re/haiwell_s3dump.py <file.gpc> [start offset of the block list in S3]
"""
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "hub" / "seed" / "haiwell-happy"))
import gpc  # noqa: E402
import gpcprog  # noqa: E402


MINOR = 0x0D


def program(code: bytes) -> dict:
    """{block number: [instruction texts]} from S2 as far as it decodes."""
    out, i = {}, 0
    while i < len(code) and code[i] != 0xFF:
        if code[i] == 0xFE:
            i += 1
            continue
        if code[i] not in gpcprog.BLOCK_STARTS:
            break
        n, i, lst = code[i + 1], i + 2, []
        out[n] = lst
        try:
            while code[i] not in gpcprog.TERMINATORS:
                text, j, is_out = gpcprog._disassemble(code, i, MINOR)
                lst.append((text, code[i:j].hex(" "), is_out))
                i = j
        except Exception as exc:  # noqa: BLE001
            lst.append((f"!! {exc}", "", False))
            return out
        i += 1
    return out


def main():
    path = pathlib.Path(sys.argv[1])
    g = gpc.load(path)
    global MINOR
    MINOR = int(g.version.split()[2], 16)
    info = g.decoded("project_info")
    k = gpcprog._table_end(info)
    print(f"version {g.version}; S3 {len(info)} bytes; block list header at {k}: {info[k:k + 6].hex(' ')}")
    start = int(sys.argv[2]) if len(sys.argv) > 2 else k + 6
    print("after the header:", info[k + 6:start + 64].hex(" "))
    for n, lst in program(g.section("program")).items():
        print(f"-- S2 block {n}: {len(lst)} instructions")
        for text, raw, is_out in lst:
            print(f"   {'OUT' if is_out else '   '} {text:40} | {raw}")
    print("-- S3 from", start)
    tail = info[start:]
    for row in range(0, len(tail), 32):
        print(f"{start + row:6} {tail[row:row + 32].hex(' ')}")


if __name__ == "__main__":
    main()
