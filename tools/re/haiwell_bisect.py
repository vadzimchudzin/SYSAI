"""Which part of the stand project makes Happy say «project file is damaged»: blocks, then networks, by halves.

    .venv/bin/python tools/re/haiwell_bisect.py

Needs Happy running on the stand (tools/re/haiwell_gui.py try). Writes C:\\stand\\b<n>.gpc.
"""
import copy
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "hub" / "seed" / "haiwell-happy"))
sys.path.insert(0, str(ROOT / "tools" / "re"))
import gpcprog  # noqa: E402
import haiwell_gui  # noqa: E402
import haiwell_stand  # noqa: E402

N = [0]


def opens(blocks) -> bool:
    N[0] += 1
    name = f"b{N[0]}.gpc"
    data = gpcprog.build_project(copy.deepcopy(blocks), project=f"bisect {N[0]}")
    (haiwell_stand.STAND / name).write_bytes(data)
    verdict = haiwell_gui.try_open(f"C:\\stand\\{name}")
    print(f"  {name}: {verdict}  {[(b['name'], len(b['networks'])) for b in blocks]}", flush=True)
    return verdict == "OPEN"


BASE = {"name": "Base", "networks": [["LD X0", "OUT Y0"]]}


def main():
    blocks = copy.deepcopy(haiwell_stand.BLOCKS)
    print("whole:", opens(blocks))
    extra = [b for b in blocks if b.get("kind") in ("subroutine", "interrupt")]
    for b in extra:   # each subroutine / interrupt next to a trivial main block
        if not opens([BASE, b]):
            print(f"FAILS: block {b['name']}")
    for b in blocks:  # each network of the main blocks alone, the subroutines there for the calls
        if b.get("kind", "main") != "main":
            continue
        for k, net in enumerate(b["networks"], 1):
            if not opens([dict(b, networks=[net])] + extra):
                print(f"FAILS: {b['name']} network {k}: {net}")


if __name__ == "__main__":
    main()
