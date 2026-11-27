"""How much of the Haiwell .gpc corpus the reader takes whole, and why the rest is not (grouped by cause).

    .venv/bin/python tools/re/haiwell_survey.py [corpus folder] [-v]

The corpus is built by tools/re/haiwell_corpus.sh (.cache/haiwell/corpus). Also checks, for every file read whole,
that writing its blocks back gives the same program bytes (the writer's round trip).
"""
import collections
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "hub" / "seed" / "haiwell-happy"))
import gpc  # noqa: E402
import gpcprog  # noqa: E402


def cause(problem: str) -> str:
    m = re.search(r"opcode 0x([0-9a-f]{2})", problem)
    if m:
        op = int(m.group(1), 16)
        name = gpcprog.gpcops.OPS.get(op, ("?",))[0]
        return f"opcode 0x{m.group(1)} {name}"
    return re.sub(r"\d+", "N", re.sub(r"'[^']*'", "'…'", problem))[:90]


def _split(code: bytes, minor: int) -> list:
    """Instruction bytes of a code fragment, the ENO tail (f3 + u16) cut off: Happy numbers ENO itself."""
    out, i = [], 0
    while i < len(code):
        _t, j, _o = gpcprog._disassemble(code, i, minor)
        raw = code[i:j]
        out.append(raw[:-3] if len(raw) > 3 and raw[-3] == gpcprog.gpcops.ENO else raw)
        i = j
    return out


layout, layout_diff, nets_seen = collections.Counter(), [], {}


def round_trip(data: bytes, counter: collections.Counter, failures: list, name: str):
    """Every LD network of a file read whole, compiled back: the same instructions byte for byte?"""
    g = gpc.loads(data)
    minor = int(g.version.split()[2], 16)
    code = g.section("program")
    starts, _ = gpcprog._program_blocks(code, minor)
    blocks = gpcprog._parse_blocks(g.decoded("project_info"), g.version, code)
    r = gpcprog.read(data)
    for b, rb in zip(blocks, r["blocks"]):
        j = starts[b["index"]][1]
        for n_index, ((t, w, _h), lines) in enumerate(zip(b["networks"], rb["networks"])):
            nets_seen[id(b)] = n_index
            start = j
            for _ in range(w + (1 if t == 1 and w else 0)):
                _x, j, _o = gpcprog._disassemble(code, j, minor)
            if b.get("language") != "LD":
                counter["FBD, not written"] += 1
                continue
            if w == 0:
                counter["empty"] += 1
                continue
            try:
                compiled, _entry, _eno = gpcprog.compile_network(lines, 0, minor)
                mine, theirs = _split(compiled, minor), _split(code[start:j], minor)
                same = mine == theirs
                if not same:
                    diff = next(((ln, a.hex(" "), b.hex(" ")) for ln, a, b in zip(
                        [x for x in lines if x != "LD SM0" or t != 1] if False else lines, mine, theirs) if a != b),
                        ("count", len(mine), len(theirs)))
                    failures.append((name, lines, f"different: {diff}"))
                    counter["different"] += 1
                    continue
            except gpcprog.ProgramError as exc:
                counter["not written: " + re.sub(r"\d+", "N", str(exc))[:70]] += 1
                failures.append((name, lines, str(exc)))
                continue
            counter["same"] += 1
            if minor >= 1:   # the layout record too (older formats have no 2-byte heads: the writer writes 0d)
                theirs_entry = b["entries"][b["networks"].index((t, w, _h)) if False else nets_seen[id(b)]]
                if _entry == theirs_entry:
                    layout["same"] += 1
                else:
                    layout["different"] += 1
                    layout_diff.append((name, lines, _entry.hex(" "), theirs_entry.hex(" ")))


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("-")]
    verbose = "-v" in sys.argv
    folder = pathlib.Path(args[0]) if args else ROOT / ".cache" / "haiwell" / "corpus"
    files = sorted(folder.glob("*.gpc"))
    whole, causes, examples = 0, collections.Counter(), collections.defaultdict(list)
    written, failures = collections.Counter(), []
    for f in files:
        try:
            r = gpcprog.read(f.read_bytes())
        except Exception as exc:  # noqa: BLE001 — a survey: count everything
            r = {"complete": False, "problem": f"{type(exc).__name__}: {exc}", "blocks": []}
        if r.get("complete"):
            whole += 1
            round_trip(f.read_bytes(), written, failures, f.name)
            continue
        problem = r.get("problem") or next((ln[3:] for b in r["blocks"] for n in b["networks"] for ln in n
                                            if ln.startswith("// ")), "?")
        if "does not add up" in problem or "no block list" in problem or "header" in problem:
            _g = gpc.loads(f.read_bytes()); _starts, s2 = gpcprog._program_blocks(_g.section("program"), int(_g.version.split()[2], 16))
            if s2:  # the program itself stops first: the layout cannot be confirmed by it
                problem = "S2: " + s2
        c = cause(problem)
        causes[c] += 1
        examples[c].append(f.name)
    print(f"read whole: {whole} of {len(files)}")
    for c, n in causes.most_common():
        print(f"{n:4}  {c}" + (f"   e.g. {', '.join(examples[c][:3])}" if verbose else ""))
    print(f"networks written back: {written['same']} the same of {sum(written.values())}")
    for c, n in written.most_common():
        if c != "same":
            print(f"{n:6}  {c}")
    print(f"layout records written back: {layout['same']} the same of {sum(layout.values())}")
    if verbose:
        for name, lines, mine, theirs in layout_diff[:15]:
            print(f"  {name}: {lines}\n     mine   {mine}\n     theirs {theirs}")
    if verbose:
        for name, lines, why in failures:
            if "different" in why or "-a" in sys.argv:
                print(f"  {name}: {why}")


if __name__ == "__main__":
    main()
