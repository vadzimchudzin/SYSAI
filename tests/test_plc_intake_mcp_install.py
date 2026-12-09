"""Package the Hub tool and use the installed wrapper with real signed permissions."""
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from app.net import access, hub, hub_bundles


ROOT = Path(__file__).resolve().parents[1]
INTAKE = {"plc_intake_start", "plc_intake_read", "plc_intake_clarify"}


@pytest.fixture
def installed(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "agents" / "sync"))
    from sysai_agent import fsutil, hubsync

    monkeypatch.setattr(hub_bundles, "ROOT", ROOT / "hub" / "seed")
    home = tmp_path / "agent"
    home.mkdir()
    state, versions = {}, {}
    for name in ("plc-kit", "drawing-kit"):
        bundle = hub_bundles.package(name)
        files = hub.read_zip(bundle["blob"])
        meta, _ = hub.parse_skill_md(files[hub.TOOL_DOC].decode("utf-8"))
        spec = hub.tool_spec(meta)
        assert (INTAKE if name == "plc-kit" else {"draw_project"}) <= set(spec["tools"])
        hubsync.install(home / "tools" / name, bundle["blob"], readonly=True)
        state[name] = {"spec": spec, "python": sys.executable}
        versions[name] = meta["version"]
    fsutil.write_json(home / "state.json", {"tools": state})
    key = access.public_key()
    fsutil.write_json(home / "agent.json", {"public_key": key["key"], "key_id": key["key_id"]})
    for name in ("SYSAI_ACCESS_FILE", "SYSAI_TOOL_DIR"):
        monkeypatch.delenv(name, raising=False)

    project = tmp_path / "workspace" / "authorized"
    outside = tmp_path / "outside"
    for folder in (project, outside):
        (folder / "materials").mkdir(parents=True)

    def grant(tools, mode="write"):
        rules = {"mcp": {"plc-kit": sorted(tools), "drawing-kit": ["draw_project"]},
                 "folders": {mode: [str(project)]}}
        fsutil.write_json(home / "access.json", access.sign({"rules": rules}))

    def exchange(*requests, kit="plc-kit"):
        messages = [{"jsonrpc": "2.0", "id": i, "method": method, "params": params}
                    for i, (method, params) in enumerate(requests, 1)]
        env = {**os.environ, "PYTHONPATH": str(ROOT / "agents" / "sync")}
        proc = subprocess.run(
            [sys.executable, "-m", "sysai_agent", "--home", str(home), "mcp", kit],
            input="".join(json.dumps(m) + "\n" for m in messages),
            capture_output=True, encoding="utf-8", timeout=45, env=env,
        )
        assert proc.returncode == 0, proc.stderr
        replies = {msg["id"]: msg for msg in map(json.loads, proc.stdout.splitlines())}
        assert set(replies) == set(range(1, len(requests) + 1)), replies
        return [replies[i]["result"] for i in sorted(replies)]

    def call(name, path=project, **options):
        return "tools/call", {"name": name, "arguments": {"project_dir": str(path), **options}}

    return project, outside, versions, grant, exchange, call


def test_installed_intake_exposes_only_tools_granted_by_signed_rules(installed):
    project, outside, versions, grant, exchange, call = installed

    init = ("initialize", {"protocolVersion": "2025-06-18"})
    listing = ("tools/list", {})
    grant(INTAKE)
    hello, listed, permitted, denied = exchange(init, listing, call("plc_intake_read"),
                                                call("plc_intake_read", outside))
    assert hello["serverInfo"]["version"] == versions["plc-kit"]
    assert {tool["name"] for tool in listed["tools"]} == INTAKE
    assert {tool["name"] for tool in listed["tools"] if tool["annotations"]["readOnlyHint"]} == {"plc_intake_read"}
    assert permitted["structuredContent"]["status"] == "not_started"
    assert "папка" in denied["structuredContent"]["error"]
    assert "не разрешена" in denied["structuredContent"]["error"]

    grant({"plc_intake_read"}, mode="read")
    _, listed, denied, permitted = exchange(init, listing, call("plc_intake_start"), call("plc_intake_read"))
    assert {tool["name"] for tool in listed["tools"]} == {"plc_intake_read"}
    assert "инструмент plc_intake_start" in denied["structuredContent"]["error"]
    assert "не разрешён" in denied["structuredContent"]["error"]
    assert permitted["structuredContent"]["status"] == "not_started"
    assert not (project / "pipeline.json").exists()
    assert not (outside / "pipeline.json").exists()


def test_installed_intake_enforces_signed_project_write_permission(installed):
    pytest.importorskip("pypdfium2")
    from test_hub_seed_drawings import _pdf

    project, outside, _, grant, exchange, call = installed
    source = project / "materials" / "scheme.pdf"
    source.write_bytes(_pdf([[(900, 790, "CABINET 1 LINE 10"), (100, 80, "TM241CE40T"),
                             (100, 250, "10SQ1"), (100, 300, "I0")]]))
    draw, start, read, clarify = "draw_project", "plc_intake_start", "plc_intake_read", "plc_intake_clarify"

    def state(result):
        assert not result.get("isError"), result
        return result["structuredContent"]

    def denied(result):
        assert "на запись" in state(result)["error"], result

    grant(INTAKE)
    drawn, = exchange(call(draw), kit="drawing-kit")
    assert not drawn.get("isError"), drawn
    assert not json.loads(drawn["content"][0]["text"])["errors"], drawn
    initial, = exchange(call(start))
    initial = state(initial)
    unit, = initial["units"]
    choice = dict(unit=unit["id"], snapshot=initial["snapshot"], answers={"language": "st"})
    drawing_index = project / "_work" / "drawing" / "scheme.json"
    intake = project / "_work" / "drawing" / "plc-intake.json"
    pipeline = project / "pipeline.json"
    saved = {f: f.read_bytes() for f in (source, drawing_index, intake, pipeline)}

    grant(INTAKE, mode="read")
    blocked_draw, = exchange(call(draw), kit="drawing-kit")
    denied(blocked_draw)
    blocked_start, blocked_answer, readable = exchange(call(start), call(clarify, **choice), call(read))
    denied(blocked_start)
    denied(blocked_answer)
    assert state(readable) == initial
    assert {f: f.read_bytes() for f in saved} == saved

    grant(INTAKE)
    outside_draw, = exchange(call(draw, outside), kit="drawing-kit")
    denied(outside_draw)
    outside_start, outside_answer = exchange(call(start, outside), call(clarify, outside, **choice))
    denied(outside_start)
    denied(outside_answer)
    assert not (outside / "_work").exists()
    assert not (outside / "pipeline.json").exists()

    result, = exchange(call(clarify, **choice))
    assert state(result)["units"][0]["language"] == "st"
    reloaded, = exchange(call(read))
    assert state(reloaded) == state(result)
    assert source.read_bytes() == saved[source]
    assert pipeline.read_bytes() != saved[pipeline]
