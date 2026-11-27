"""How CALL passes bit parameters: try tags on the stand (Happy opens the file or calls it damaged).

    .venv/bin/python tools/re/haiwell_callbits.py
"""
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "hub" / "seed" / "haiwell-happy"))
sys.path.insert(0, str(ROOT / "tools" / "re"))
import gpc  # noqa: E402
import gpcprog  # noqa: E402
import haiwell_gui  # noqa: E402
import haiwell_stand  # noqa: E402

N = [0]


def project(params, call):
    return [{"name": "Main", "networks": [["LD M6", call]]},
            {"name": "Sub", "kind": "subroutine", "params": params, "networks": [["LD SM0", "OUT M99"]]}]


def patched(blocks, old: bytes, new: bytes) -> bytes:
    data = gpcprog.build_project(blocks, project="callbits")
    g = gpc.loads(data)
    code = g.section("program")
    assert code.count(old) == 1, (old.hex(" "), code.hex(" "))
    g.sections[1] = code.replace(old, new)
    return gpc.dumps(g)


def opens(data: bytes, note: str) -> str:
    N[0] += 1
    name = f"cb{N[0]}.gpc"
    (haiwell_stand.STAND / name).write_bytes(data)
    verdict = haiwell_gui.try_open(f"C:\\stand\\{name}")
    print(f"{name}: {verdict:8} {note}", flush=True)
    return verdict


def main():
    word = {"type": "word"}
    # a bit input: X3 = 03 00, tagged
    bit_in = [{"name": "Go", "dir": "in", "type": "bit"}, {"name": "Out", "dir": "out", **word}]
    for tag in (0x22, 0x20, 0x21, 0x24, 0x25, 0x26, 0x27):
        blocks = project(bit_in, "CALL Sub, X3, Out=V100")
        data = patched(blocks, bytes([0x22, 3, 0]), bytes([tag, 3, 0]))
        opens(data, f"bit input X3 tagged {tag:02x}")
    # a bit output: LM0 -> M10
    bit_out = [{"name": "Len", "dir": "in", **word}, {"name": "Done", "dir": "out", "type": "bit"}]
    for tag in (0x22, 0x20, 0x21, 0x24, 0x25, 0x26, 0x27):
        blocks = project(bit_out, "CALL Sub, K5, Done=M10")
        lm0, m10 = gpcprog.encode_address("LM0"), gpcprog.encode_address("M10")
        old = bytes([0x22]) + lm0.to_bytes(2, "little") + m10.to_bytes(2, "little")
        data = patched(blocks, old, bytes([tag]) + old[1:])
        opens(data, f"bit output LM0=M10 tagged {tag:02x}")


if __name__ == "__main__":
    main()
