"""Which combination in the stand project Happy refuses: leave-one-out over its blocks and networks.

    .venv/bin/python tools/re/haiwell_standtest.py

Each case is a fresh Happy (tools/re/haiwell_gui.py try-fresh): with a project open Ctrl+O does nothing.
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


def check(blocks, note: str) -> str:
    N[0] += 1
    name = f"st{N[0]}.gpc"
    try:
        data = gpcprog.build_project(copy.deepcopy(blocks), project="stand test")
    except gpcprog.ProgramError as exc:
        print(f"{name}: build error — {exc}  [{note}]", flush=True)
        return "build"
    (haiwell_stand.STAND / name).write_bytes(data)
    verdict = haiwell_gui.try_fresh(f"C:\\stand\\{name}")
    print(f"{name}: {verdict:8} {note}", flush=True)
    return verdict


def main():
    whole = copy.deepcopy(haiwell_stand.BLOCKS)
    check(whole, "the whole stand")
    names = [b["name"] for b in whole]
    for skip in names:
        part = [b for b in whole if b["name"] != skip]
        if not any(b.get("kind", "main") == "main" for b in part):
            continue
        check(part, f"without block {skip}")
    # the main block alone, network by network — the calls need the subroutines
    subs = [b for b in whole if b.get("kind") in ("subroutine", "interrupt")]
    main = next(b for b in whole if b["name"] == "Main")
    for k in range(1, len(main["networks"]) + 1):
        check([dict(main, networks=main["networks"][:k])] + subs, f"Main networks 1..{k}")


if __name__ == "__main__":
    main()
