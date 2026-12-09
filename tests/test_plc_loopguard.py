"""The loop guard of the window (agents/desktop/renderer/js/loopguard.mjs) on the answers the real plc-kit gives.

07.12: the agent of a PLC project rebuilt a cabinet in a circle. Every plc_project_build went through and every answer
carried the same «ОШИБКА: не поставлены на каналы: …» (the project had no modules, a rebuild does not add them). A call
that goes through reset the guard's count of same errors, so only the limit of ten automatic messages stopped it.

Here the answers are not written by hand: the real server builds a cabinet, and its answers go to the guard as
finished tool calls. A cabinet whose project has no modules at all is no longer written (the build refuses it before the
file, tests/test_plc_modules_reach_build.py), so the circle is made of what a build still goes through with: the modules
are in the project, but they do not have the channels the io map names (the device kit may hold a part of them). The cabinet is artificial (the engine fixture, as in
test_hub_seed_plc_templates). The shape of the event (status, title, rawInput, content) is the one the window's unit
tests use; what Hermes really sends was not observed here — no Hermes on the test machine.

The file is named test_plc_… and not test_desktop_… on purpose: it takes the template helpers of
test_hub_seed_plc_templates, which puts the plc-kit seed folder on sys.path, and collected after that file it changes
nothing in the order of sys.path for the rest of the run (AGENTS.md: ten seed folders hold their own server.py)."""
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from test_hub_seed_plc_templates import _server, _template

ROOT = Path(__file__).resolve().parents[1]
DESK = ROOT / "agents" / "desktop"
NODE = shutil.which("node")


def _node_ok() -> bool:
    if not NODE:
        return False
    try:
        out = subprocess.run([NODE, "--version"], capture_output=True, text=True, timeout=30).stdout
        return int(out.strip().lstrip("v").split(".")[0]) >= 18
    except (OSError, ValueError, subprocess.SubprocessError):
        return False


needs_node = pytest.mark.skipif(not _node_ok(), reason="нужен Node.js 18+")

# every event goes to one guard; the answer is what the guard said and what the window would write
GUARD = r"""
let data = '';
process.stdin.on('data', (d) => { data += d; });
process.stdin.on('end', async () => {
  const lg = await import('./renderer/js/loopguard.mjs');
  const g = new lg.LoopGuard();
  const out = JSON.parse(data).map((event) => {
    const r = g.onTool(event);
    const said = { action: r.action, kind: r.kind || '', count: r.count || 0, stopped: g.stopped, text: '' };
    if (r.kind === 'result') said.text = r.action === 'steer' ? lg.resultSteerText(r) : lg.resultStopNotice(r);
    return said;
  });
  process.stdout.write(JSON.stringify(out));
});
"""

ROWS = [{"device": f"Module_{m}", "channel": f"I{c}", "variable": f"IO.x_Module_{m}_I{c}"} for m in (1, 2) for c in (0, 1)]


def _cabinet(tmp_path: Path):
    """A program folder with four channels on Module_1 and Module_2, and a library template that holds both modules
    without their channels (the engine fixture gives a device no channels)."""
    lib = tmp_path / "lib"
    _template(lib / "TM241CE40T_TM3DI32K_TM3DI32K.project", "TM241CE40T/U", ["TM3DI32K", "TM3DI32K"])
    st = tmp_path / "proj" / "_work" / "st"
    st.mkdir(parents=True)
    (st / "project.json").write_text(json.dumps({"name": "Line", "controller": "TM241CE40T + 2×TM3DI32K",
                                                 "tasks": [{"name": "MAST", "interval": "20ms", "pous": ["Main"]}]}))
    (st / "Main.st").write_text("PROGRAM Main\nVAR\n\tx: BOOL;\nEND_VAR\n\nx := NOT x;\n", encoding="utf-8")
    (st / "io_map.json").write_text(json.dumps(ROWS))
    env = {**os.environ, "SYSAI_ME_TEMPLATES": str(lib)}
    env.pop("SYSAI_HOME", None)
    args = {"src_dir": str(st), "out_file": str(tmp_path / "proj" / "plc" / "Line.project")}
    return st, env, args


def _event(args: dict, result: dict) -> dict:
    """The finished call as the window gets it; the build «went through» — the server did not call it an error."""
    assert not result.get("isError"), result["content"][0]["text"]
    return {"status": "completed", "title": f"mcp__plc_kit__plc_project_build: {args['src_dir']}", "rawInput": args,
            "content": [{"type": "content", "content": {"type": "text", "text": result["content"][0]["text"]}}]}


def _guard(events: list) -> list:
    r = subprocess.run([NODE, "-e", GUARD], cwd=DESK, input=json.dumps(events), capture_output=True, text=True,
                       timeout=120, encoding="utf-8")
    assert r.returncode == 0, r.stderr[-3000:]
    return json.loads(r.stdout)


@needs_node
def test_three_real_builds_with_the_same_unbound_channels_stop_the_agent(tmp_path):
    _st, env, args = _cabinet(tmp_path)
    call = ("plc_project_build", args)
    built = _server([call, call, call], env)
    for r in built:
        text = r["content"][0]["text"]
        assert "поставлены на каналы: 0 из 4" in text and "у устройства Module_1 нет канала I0" in text
    assert built[0]["content"][0]["text"].startswith("Новый проект") and built[1]["content"][0]["text"].startswith("Проект обновлён")
    first, second, third = _guard([_event(args, r) for r in built])
    assert first["action"] == "none"
    assert (second["action"], second["kind"], second["stopped"]) == ("steer", "result", False)
    assert "Не вызывай plc_project_build снова с теми же данными" in second["text"]
    assert (third["action"], third["kind"], third["count"], third["stopped"]) == ("stop", "result", 3, True)
    assert third["text"].startswith("Агент остановлен: plc_project_build")
    assert "не поставлены на каналы: Module_1.I0" in third["text"] and "у устройства Module_1 нет канала I0" in third["text"]
    assert third["text"].endswith("Напишите агенту, что делать дальше.")


@needs_node
def test_real_builds_whose_result_changes_after_an_edit_are_not_a_circle(tmp_path):
    """The agent edits the io map between the builds: the answer is still bad, but another one each time."""
    st, env, args = _cabinet(tmp_path)
    call = ("plc_project_build", args)
    built = [_server([call], env)[0]]
    (st / "io_map.json").write_text(json.dumps(ROWS[:2]))
    built.append(_server([call], env)[0])
    (st / "io_map.json").unlink()
    built.append(_server([call], env)[0])
    texts = [r["content"][0]["text"] for r in built]
    assert "0 из 4" in texts[0] and "0 из 2" in texts[1] and "нет io_map.json" in texts[2]
    assert all("ОШИБКА" in t for t in texts), "every build is still a bad one"
    said = _guard([_event(args, r) for r in built])
    assert [s["action"] for s in said] == ["none", "none", "none"] and not said[-1]["stopped"]
