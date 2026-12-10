"""Check direct Haiwell stdio in the installed sibling-kit layout."""
import json
from pathlib import Path
import subprocess
import sys

from app.net import hub_bundles
from test_hub_seed_haiwell import _spec
from test_plc_intake_mcp import call
from test_plc_ownership_mcp import printed_ownership  # noqa: F401


def test_haiwell_direct_calls_require_managed_ownership(printed_ownership, tmp_path, monkeypatch):
    managed, source = printed_ownership
    legacy = tmp_path / "legacy"
    tools = tmp_path / "agent" / "tools"
    root = Path(__file__).resolve().parents[1]
    monkeypatch.syspath_prepend(str(root / "agents" / "sync"))
    monkeypatch.setattr(hub_bundles, "ROOT", root / "hub" / "seed")
    from sysai_agent import hubsync

    def install(name):
        hubsync.install(tools / name, hub_bundles.package(name)["blob"], readonly=True)

    def exchange(name, spec=None, out=None, **options):
        args = {"spec_file": str(spec), **options} if spec is not None else options
        if out:
            args["out_dir"] = str(out)
        request = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": args}}
        proc = subprocess.run([sys.executable, str(tools / "haiwell-happy" / "server.py")],
                              input=json.dumps(request) + "\n", capture_output=True, text=True, encoding="utf-8", timeout=30)
        assert proc.returncode == 0, proc.stderr
        return json.loads(proc.stdout)["result"]

    def denied(spec, out, text):
        for name, destination in (("hawell_program", None), ("hawell_export", out)):
            result = exchange(name, spec, destination)
            assert result.get("isError") and text in result["content"][0]["text"], result
        assert not (out / "hawell").exists()

    install("haiwell-happy")
    legacy_spec = _spec(legacy)
    legacy_result = exchange("hawell_export", legacy_spec, legacy)
    assert not legacy_result.get("isError"), legacy_result
    assert Path(legacy_result["structuredContent"]["gpc"]).is_file()
    assert not exchange("hawell_program", legacy_spec).get("isError")

    assert not call("drawing-kit", "draw_project", project_dir=str(managed)).get("isError")
    started = call("plc-kit", "plc_intake_start", project_dir=str(managed))
    assert started["structuredContent"]["mechanism_ownership"]["questions"]
    raw = managed / "manual.gpc"
    raw.write_bytes(b"existing file")
    rejected = exchange("hawell_write", path=str(raw), overwrite=True,
                    networks=[["LD X0", "OUT Y0"]])
    assert rejected.get("isError") and "hawell_export" in rejected["content"][0]["text"], rejected
    assert raw.read_bytes() == b"existing file"
    legacy_raw = legacy / "manual.gpc"
    written = exchange("hawell_write", path=str(legacy_raw), networks=[["LD X0", "OUT Y0"]])
    assert not written.get("isError") and legacy_raw.is_file(), written

    managed_spec = _spec(managed)
    denied(managed_spec, managed, "установите или обновите соседний пакет plc-kit")
    install("plc-kit")
    denied(managed_spec, managed, "неподтверждённые привязки")
    denied(managed_spec, tmp_path / "external", "неподтверждённые привязки")
    result = exchange("hawell_export", legacy_spec, managed)
    assert result.get("isError") and "неподтверждённые привязки" in result["content"][0]["text"], result
    current = started["structuredContent"]
    for question in current["mechanism_ownership"]["questions"]:
        choice, = question["choices"]
        answer = call("plc-kit", "plc_intake_clarify", project_dir=str(managed), unit=question["unit"],
                      snapshot=current["snapshot"], answers={"question": question["key"], "answer": choice["id"]})
        assert not answer.get("isError"), answer
        current = answer["structuredContent"]
    assert not current["mechanism_ownership"]["questions"]
    unit = current["units"][0]["id"]
    unit_spec = _spec(managed).with_name(f"{unit}.spec.json")
    unit_spec.write_bytes(managed_spec.read_bytes())
    denied(unit_spec, managed, "не соответствует текущей ревизии")
    source.write_bytes(source.read_bytes() + b"\n% changed source\n")
    denied(managed_spec, managed, "принадлежности механизмов устарели")


def test_managed_haiwell_export_recovers_after_ownership_edit(tmp_path):
    from test_hub_seed_drawings import _pdf
    import pytest

    pytest.importorskip("pypdfium2")
    project = tmp_path / "managed-haiwell"
    materials = project / "materials"
    materials.mkdir(parents=True)
    source = materials / "diagram.pdf"
    page = [(100, 45, "A1 T60S0T"), (110, 94, "A1"), (180, 94, "T60S0T"), (108, 119, "Pin"), (163, 119, "Wire"),
            (224, 119, "Comment"), (115, 148, "X0"), (160, 148, "1-X0"), (225, 148, "Sensor (pos. 10)"),
            (115, 168, "Y0"), (160, 168, "1-Y0"), (225, 168, "Run (pos. 10)"),
            (900, 790, "CABINET 1 LINE 10")]
    grid = [(100, y, 400, y) for y in (100, 132, 152, 172)]
    grid += [(x, 100, x, 172) for x in (100, 153, 212, 400)]
    source.write_bytes(_pdf([page], strokes={0: grid}, cad=False))

    def plc(tool, **kwargs):
        result = call("plc-kit", tool, project_dir=str(project), **kwargs)
        assert not result.get("isError"), result
        return result["structuredContent"]

    def choose(state, question, answer):
        return plc("plc_intake_clarify", unit=question["unit"], snapshot=state["snapshot"],
                   answers={"question": question["key"], "answer": answer})

    drawn = call("drawing-kit", "draw_project", project_dir=str(project))
    assert not drawn.get("isError"), drawn
    initial = plc("plc_intake_start")
    unit, = initial["units"]
    assert unit["controller"].startswith("T60S0T"), unit
    questions = initial["mechanism_ownership"]["questions"]
    assert questions, initial
    current = initial
    for _ in range(8):
        if not current["mechanism_ownership"]["questions"]:
            break
        question = current["mechanism_ownership"]["questions"][0]
        choice, = question["choices"]
        current = choose(current, question, choice["id"])
    assert not current["mechanism_ownership"]["questions"]

    def create(state, overwrite=False):
        filename = Path(plc("plc_spec_new", unit=unit["id"], overwrite=overwrite)["file"])
        spec = json.loads(filename.read_bytes())
        projection = state["mechanism_ownership"]
        mech, = projection["mechanisms"]
        spec["types"] = {"drive": {"input_roles": {"monitor": "monitor"}}}
        row = {"id": "M1", "type": "drive", "source_mechanism_id": mech["id"], "in": {}, "out": {},
               "source_signals": {"in": {}, "out": {}}}
        for signal in projection["signals"]:
            side = "in" if signal["group"] == "di" else "out"
            role = "monitor" if side == "in" else "run"
            assert signal["channel_basis"] == "printed_channel"
            row[side][role] = signal["ide_channel"]
            row["source_signals"][side][role] = signal["id"]
        spec["mechanisms"] = [row]
        filename.write_text(json.dumps(spec), encoding="utf-8")
        return filename

    def export(filename):
        return call("haiwell-happy", "hawell_export", spec_file=str(filename), out_dir=str(project))

    def check_export(result):
        assert not result.get("isError"), result
        data = result["structuredContent"]
        gpc = Path(data["gpc"])
        assert gpc.parent == project / "hawell" / unit["id"] and gpc.is_file()
        assert {"X0", "Y0"} <= set(data["addresses"].values())
        return gpc

    filename = create(current)
    gpc = check_export(export(filename))
    original = gpc.read_bytes()
    authored = filename.read_bytes()
    wrong_pin = json.loads(authored)
    assert wrong_pin["mechanisms"][0]["in"]["monitor"] == "X0"
    wrong_pin["mechanisms"][0]["in"]["monitor"] = "X1"
    filename.write_text(json.dumps(wrong_pin), encoding="utf-8")
    edited = filename.read_bytes()
    wrong = export(filename)
    assert wrong.get("isError") and "X0" in wrong["content"][0]["text"], wrong
    assert gpc.read_bytes() == original
    assert filename.read_bytes() == edited
    filename.write_bytes(authored)
    assert check_export(export(filename)) == gpc
    original = gpc.read_bytes()
    q = next(row for row in current["mechanism_ownership"]["reviews"] if row["key"].startswith("signal-role:"))
    current = choose(current, q, None)
    failed = export(filename)
    assert failed.get("isError") and "неподтверждённые" in failed["content"][0]["text"], failed
    current = choose(current, q, q["choices"][0]["id"])
    failed = export(filename)
    assert failed.get("isError") and "ревизи" in failed["content"][0]["text"], failed
    assert gpc.read_bytes() == original
    assert check_export(export(create(current, overwrite=True))) == gpc
