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

    def exchange(name, spec, out=None, **options):
        args = {"spec_file": str(spec), **options}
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
