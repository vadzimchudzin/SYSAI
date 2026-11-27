"""A stand project for checking the .gpc writer in Haiwell Happy: everything the writer can put in a program.

    .venv/bin/python tools/re/haiwell_stand.py [out.gpc]

Default: C:\\stand\\stand.gpc in the wine prefix (tools/re/haiwell_wine.sh). Open it in Happy, save it from Happy as
C:\\stand\\resaved.gpc, then:  .venv/bin/python tools/re/haiwell_stand.py --compare
— the program and the network layouts Happy wrote back must be ours (ENO numbers aside, Happy gives them itself).
"""
import os
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "hub" / "seed" / "haiwell-happy"))
import gpc  # noqa: E402
import gpcprog  # noqa: E402

STAND = pathlib.Path(os.environ.get("WINEPREFIX", "/root/.wine32")) / "drive_c" / "stand"

# Happy refuses a project that has both steps (STL) and the communication / table instructions: checked on the stand,
# each half opens on its own. So the stand is two projects.
PROGRAM = [
    {"name": "Main", "networks": [
        ["LD X0", "OR Y0", "ANI X1", "OUT Y0"],
        ["LDU SM2", "STO S3"],                                            # into the steps: STO 80
        ["LD M0", "MC K1"],
        ["LD X2", "OUT Y2", "TON T0, K10, 100ms"],
        ["LD SM0", "MCR K1"],
        ["LD M4", "D.PLSR K50000, K4000, K50, K0"],                       # 50000: a 4-byte constant
        ["LD M5", "CALL Scale, AI0, K27648, K0, K1000, Out=V100"],
        ["LD M6", "CALL Pulse, X3, K5, Done=M10, Count=V102"],            # bit and word parameters
        ["LD M7", "ATCH K18, INT_X1"],                                    # the interrupt block on X1 rising
    ]},
    {"name": "Steps", "networks": [
        ["STL S3", "AND X0", "STO S20", "STEND"],
        ["STL S20", "MPS", "OUT Y3", "MPP", "AND X1", "STO S30", "STO S31", "STEND"],
        ["STL S30", "OUT Y4", "STEND"],
        ["STL S31", "OUT Y5", "STEND"],
        ["SFROM LD S30", "SFROM AND S31", "AND X5", "STO S3", "STEND"],
    ]},
    {"name": "Scale", "kind": "subroutine",
     "params": [{"name": n, "dir": "in", "type": "word"} for n in ("In", "InUp", "InDw", "OutUp")]
     + [{"name": "Out", "dir": "out", "type": "word"}],
     "networks": [["LD SM0", "SUB LV0, LV2, LV10", "MUL LV10, LV3, LV12", "SUB LV1, LV2, LV14",
                   "DIV LV12, LV14, LV4"]]},
    {"name": "INT_X1", "kind": "interrupt", "networks": [["LD SM0", "INC V0"]]},
    {"name": "Pulse", "kind": "subroutine",
     "params": [{"name": "Go", "dir": "in", "type": "bit"}, {"name": "Len", "dir": "in", "type": "word"},
                {"name": "Done", "dir": "out", "type": "bit"}, {"name": "Count", "dir": "out", "type": "word"}],
     "networks": [["LD LM0", "OUT LM1"], ["LD LM0", "MOV LV0, LV1"]]},
]

# the communication and table instructions: a project of their own (see above)
COMM = [{"name": "Comm", "networks": [
    ["LD SM0", "TCPMDR 192.168.1.112, K3, K0, K10, K1, M20, V210"],
    ["LD SM0", "COMM V300, K8, K10, K121, K2, K0, M21, M22, V320"],
    ["LD M8", "BUNB SV901, M500"],
    ["LD M9", "HWWR K2, SV916, K2, M23"],
]}, {"name": "Scale", "kind": "subroutine",
     "params": [{"name": "In", "dir": "in", "type": "word"}, {"name": "Out", "dir": "out", "type": "word"}],
     "networks": [["LD SM0", "MOV LV0, LV1"]]}]

BLOCKS = PROGRAM   # the name the tests and the notes use


def main():
    if "--compare" in sys.argv:
        return compare()
    out = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else STAND / "stand.gpc"
    out.parent.mkdir(parents=True, exist_ok=True)
    for name, blocks in (("stand.gpc", BLOCKS), ("comm.gpc", COMM)):
        data = gpcprog.build_project([dict(b) for b in blocks], project=f"SYSAI {name[:-4]}")
        target = out.parent / name if out.name == "stand.gpc" else out
        target.write_bytes(data)
        r = gpcprog.read(data)
        print(target, len(data), "bytes; read back whole:", r["complete"], r.get("problem", ""))


def _norm(code: bytes, minor: int) -> list:
    starts, problem = gpcprog._program_blocks(code, minor)
    out = []
    for n, (kind, j) in sorted(starts.items()):
        while code[j] not in gpcprog.TERMINATORS:
            _t, k, _o = gpcprog._disassemble(code, j, minor)
            raw = code[j:k]
            out.append((n, raw[:-3] if len(raw) > 3 and raw[-3] == 0xF3 else raw))
            j = k
    return out


def compare():
    ours, theirs = (gpc.load(STAND / n) for n in ("stand.gpc", "resaved.gpc"))
    minor = int(theirs.version.split()[2], 16)
    a, b = _norm(ours.section("program"), 0x0D), _norm(theirs.section("program"), minor)
    print("program:", "the same" if a == b else "DIFFERENT")
    for x, y in zip(a, b):
        if x != y:
            print("  ours  ", x[0], x[1].hex(" "), "\n  Happy ", y[0], y[1].hex(" "))
    la = gpcprog._parse_blocks(ours.decoded("project_info"), ours.version, ours.section("program"))
    lb = gpcprog._parse_blocks(theirs.decoded("project_info"), theirs.version, theirs.section("program"))
    for x, y in zip(la, lb):
        same = (x["name"], x["kind"], x["params"], x["entries"]) == (y["name"], y["kind"], y["params"], y["entries"])
        print(f"block {x['name']}: {'the same' if same else 'DIFFERENT'}")
        if not same:
            for e1, e2 in zip(x["entries"], y["entries"]):
                if e1 != e2:
                    print("  ours  ", e1.hex(" "), "\n  Happy ", e2.hex(" "))
            if x["params"] != y["params"]:
                print("  params", x["params"], "\n  Happy ", y["params"])
    print("Happy wrote format", theirs.version, "; S1 the same:", ours.sections[0] == theirs.sections[0])


if __name__ == "__main__":
    main()
