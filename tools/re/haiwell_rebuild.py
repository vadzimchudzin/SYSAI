"""Read a real .gpc, write it again with the writer, and ask Happy whether it still opens (the stand).

    .venv/bin/python tools/re/haiwell_rebuild.py <file.gpc> [...]

A ladder over the corpus: one main block, two main blocks, a subroutine, an interrupt — then the whole stand.
"""
import os
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "hub" / "seed" / "haiwell-happy"))
sys.path.insert(0, str(ROOT / "tools" / "re"))
import gpcprog  # noqa: E402
import haiwell_gui  # noqa: E402

STAND = pathlib.Path(os.environ.get("WINEPREFIX", "/root/.wine32")) / "drive_c" / "stand"


def rebuild(path: pathlib.Path, name: str) -> pathlib.Path:
    data = path.read_bytes()
    r = gpcprog.read(data)
    if not r["complete"]:
        raise SystemExit(f"{path.name}: not read whole ({r.get('problem')})")
    blocks = [{"name": b["name"], "kind": b["kind"], "index": r["blocks"][n].get("index"),
               "params": b["params"], "networks": b["networks"]} for n, b in enumerate(r["blocks"])]
    tpl = STAND / f"tpl-{name}"
    tpl.write_bytes(data)                      # build_project takes the template as a file
    out = gpcprog.build_project(blocks, project=path.stem[:40], template=str(tpl))
    target = STAND / name
    target.write_bytes(out)
    back = gpcprog.read(out)
    print(f"  read whole: {r['complete']}; written {len(out)} bytes; reads back: {back['complete']}", end="  ")
    return target


def main():
    for arg in sys.argv[1:]:
        path = pathlib.Path(arg)
        for b in gpcprog.read(path.read_bytes())["blocks"]:
            print(f"  {b['name']} {b['kind']} {len(b['networks'])} networks")
        target = rebuild(path, f"rb-{path.stem[:20]}.gpc")
        verdict = haiwell_gui.try_fresh(f"C:\\stand\\{target.name}")
        print(f"{path.name} -> {verdict}")


if __name__ == "__main__":
    main()
