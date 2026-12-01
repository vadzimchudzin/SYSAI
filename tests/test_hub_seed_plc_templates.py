"""hub/seed/plc-kit — the library of Machine Expert templates (plctpl, plc_templates).

The agent kept asking the engineer for a template although the drive had finished projects with the same controller.
Now plc-kit reads the controller and the TM3 modules of every .project in the library folders and picks the one that
matches the cabinet, and plc_project_build without template_file takes it by itself.

The templates here are built on the engine fixture (no customer data): a TM241 device with DI, DQ and IO_Bus →
Module_1…Module_N, each device naming its model in DefaultDeviceInfo.OrderNumber, as Machine Expert writes it."""
import json
import subprocess
import sys
import uuid
from pathlib import Path

SEED = Path(__file__).resolve().parent.parent / "hub" / "seed" / "plc-kit"
FIXTURE = Path(__file__).resolve().parent / "fixtures" / "me_engine_samples.project"
sys.path.append(str(SEED))
import mearchive as M  # noqa: E402
import meproject as P  # noqa: E402
import plctpl  # noqa: E402

INFO = "8b1c4d47-5b9a-4f45-8e0e-5d4c2b8f6a01"   # any type GUID: plctpl reads the field by name


def _dev(order):
    info = M.Obj(INFO, [("Name", M.F_STRING, None, order), ("OrderNumber", M.F_STRING, None, order)])
    return M.Obj(P.T_DEVICE, [("DefaultDeviceInfo", M.F_ARCHIVABLE, None, info)])


def _template(path: Path, controller: str, modules: list, names=None) -> Path:
    p = P.MEProject.open(str(FIXTURE))
    g = lambda: str(uuid.uuid4())  # noqa: E731
    dev, bus, logic, app, cfg = g(), g(), g(), g(), g()
    p._put(p._meta(dev, P.NULL, "MyController", P.T_DEVICE, None), _dev(controller))
    p._put(p._meta(g(), dev, "DI", P.T_DEVICE, None), _dev(controller))
    p._put(p._meta(bus, dev, "IO_Bus", P.T_DEVICE, None), _dev(""))
    for i, m in reversed(list(enumerate(modules, 1))):          # written out of order, as Rodina holds them
        p._put(p._meta(g(), bus, (names or {}).get(i, f"Module_{i}"), P.T_DEVICE, None), _dev(m))
    p._put(p._meta(logic, dev, "Plc Logic", P.T_PLCLOGIC, None), M.Obj(P.T_PLCLOGIC, []))
    p._put(p._meta(app, logic, "Application", P.T_APP, None), M.Obj(P.T_APP, [("DownloadContent", M.F_BOOL, None, True)]))
    p._put(p._meta(cfg, app, "Task Configuration", P.T_TASKCFG, None), M.Obj(P.T_TASKCFG, []))
    p.set_task("MAST", "20ms", 15, [])
    path.parent.mkdir(parents=True, exist_ok=True)
    p.save(str(path))
    return path


def _server(calls, env) -> list:
    lines = [json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})]
    lines += [json.dumps({"jsonrpc": "2.0", "id": 10 + i, "method": "tools/call", "params": {"name": n, "arguments": a}})
              for i, (n, a) in enumerate(calls)]
    out = subprocess.run([sys.executable, str(SEED / "server.py")], input="\n".join(lines) + "\n", capture_output=True,
                         text=True, timeout=180, encoding="utf-8", env=env).stdout.splitlines()
    return [json.loads(x)["result"] for x in out][1:]


def test_describe_reads_models_from_the_file_in_bus_order(tmp_path):
    t = _template(tmp_path / "x.project", "TM241CE40T/U", ["TM3DI32K", "TM3DI32K", "TM3DQ32TK"])
    d = plctpl.describe(str(t))
    assert d["controller"] == "TM241CE40T/U" and d["modules"] == ["TM3DI32K", "TM3DI32K", "TM3DQ32TK"]
    assert d["devices"] == ["Module_1", "Module_2", "Module_3"] and d["order_known"]
    assert plctpl.model("TM241CE40T/U") == plctpl.model("TM241CE40T") == "TM241CE40T"


def test_pick_needs_the_same_modules_in_the_same_order(tmp_path, monkeypatch):
    lib = tmp_path / "lib"
    _template(lib / "a.project", "TM241CE40T/U", ["TM3DI32K", "TM3DQ32TK"])
    _template(lib / "b.project", "TM241CE40T/U", ["TM3DQ32TK", "TM3DI32K"])
    _template(lib / "c.project", "TM241CE40T/U", ["TM3DI32K", "TM3DQ32TK"], names={1: "IN1", 2: "OUT1"})
    _template(lib / "d.project", "TM241CE40R", ["TM3DI32K", "TM3DQ32TK"])
    (lib / "broken.project").write_bytes(b"not a project")
    monkeypatch.setenv("SYSAI_ME_TEMPLATES", str(lib))
    monkeypatch.delenv("SYSAI_HOME", raising=False)
    r = plctpl.pick("TM241CE40T", ["TM3DI32K", "TM3DQ32TK"])
    assert r["match"]["name"] == "a.project" and r["count"] == 5
    near = {t["name"]: t["diff"] for t in r["closest"]}
    assert near["b.project"]["order"] and near["c.project"]["order"] and "d.project" not in near
    r = plctpl.pick("TM241CE40T", ["TM3DI32K", "TM3DI32K", "TM3DQ32TK"])
    assert r["match"] is None and near and r["closest"][0]["diff"]["missing"] == ["TM3DI32K"]
    assert plctpl.pick("TM241CE40T", ["TM3XTRA1", "TM3DI32K", "TM3XREC1", "TM3DQ32TK"])["match"]["name"] == "a.project"


def test_build_without_template_file_takes_the_library_template(tmp_path):
    """Regression: without template_file and without Machine Expert the build stopped and the agent asked for a
    template, although a project with the same controller and modules lay in the library."""
    lib = tmp_path / "lib"
    _template(tmp_path / "old" / "Old.project", "TM241CE40T/U", ["TM3DI32K", "TM3DQ32TK"])
    st = tmp_path / "proj" / "_work" / "st"
    st.mkdir(parents=True)
    (st / "project.json").write_text(json.dumps({"name": "Line", "controller": "TM241CE40T + TM3DI32K + TM3DQ32TK",
                                                 "tasks": [{"name": "MAST", "interval": "20ms", "pous": ["Main"]}]}))
    (st / "Main.st").write_text("PROGRAM Main\nVAR\n\tx: BOOL;\nEND_VAR\n\nx := NOT x;\n", encoding="utf-8")
    env = {**__import__("os").environ, "SYSAI_ME_TEMPLATES": str(lib)}
    env.pop("SYSAI_HOME", None)
    out = tmp_path / "proj" / "plc" / "Line.project"
    r_lib, r_list, r_pick, r_build, r_miss = _server([
        ("plc_project_template", {"path": str(tmp_path / "old" / "Old.project"), "to_library": True}),
        ("plc_templates", {}),
        ("plc_templates", {"controller": "TM241CE40T + TM3DI32K + TM3DQ32TK"}),
        ("plc_project_build", {"src_dir": str(st), "out_file": str(out)}),
        ("plc_templates", {"controller": "TM241CE40T + 2×TM3DI32K"}),
    ], env)
    assert not r_lib.get("isError") and (lib / "TM241CE40T_TM3DI32K_TM3DQ32TK.project").is_file()
    assert "Шаблонов в библиотеке: 1" in r_list["content"][0]["text"]
    assert r_pick["content"][0]["text"].startswith("Подходит TM241CE40T_TM3DI32K_TM3DQ32TK.project")
    assert not r_build.get("isError"), r_build["content"][0]["text"]
    assert "шаблон из библиотеки TM241CE40T_TM3DI32K_TM3DQ32TK.project" in r_build["content"][0]["text"]
    assert out.is_file() and "Main" in [n.name for n in P.MEProject.open(str(out)).objects()]
    miss = r_miss["content"][0]["text"]
    assert "нет" in miss and "Ближайшие" in miss and "лишние TM3DQ32TK" in miss and "нет TM3DI32K" in miss


# ------------------------------------------------------------------------------------- from nothing: the device kit
import mekit  # noqa: E402
import meproject  # noqa: E402


def test_the_kit_holds_the_controller_and_modules_and_no_customer_data():
    k = mekit.models()
    assert k["controllers"] == ["TM241CE40T"] and {"TM3DI16K", "TM3DI32K", "TM3DQ32TK"} <= set(k["modules"])
    a = M.Project.open(open(mekit.kits()["TM241CE40T"], "rb").read())
    text = "\n".join(a.storage.strings.values())
    assert "Application." not in text and not any("\u0400" <= ch <= "\u04ff" for ch in text)
    p = meproject.MEProject.open(mekit.kits()["TM241CE40T"])
    assert not [n for n in p.objects() if n.kind in p.PROGRAM_KINDS] and not [r for r in p.io_channels() if r["variable"]]


def test_compose_builds_the_cabinet_with_fresh_ids_in_bus_order(tmp_path):
    out = tmp_path / "x.project"
    r = mekit.compose("TM241CE40T/U", ["TM3DI32K", "TM3XTRA1", "TM3DI16K", "TM3DI32K"], str(out))
    assert r["devices"] == ["Module_1", "Module_2", "Module_3"] and r["partial"] == []
    d = plctpl.describe(str(out))
    assert d["modules"] == ["TM3DI32K", "TM3DI16K", "TM3DI32K"] and d["order_known"]
    p = meproject.MEProject.open(str(out))
    mods = [n for n in p.objects() if n.name.startswith("Module_")]
    lm = {n.name: M.format_node(p.object(n)) for n in mods}
    guids = lambda t: set(__import__("re").findall(r"Lm\w*Guid: \S+ = '([0-9a-f-]{36})'", "\n".join(t)))  # noqa: E731
    assert not guids(lm["Module_1"]) & guids(lm["Module_3"])       # two TM3DI32K: own logical GUIDs each
    rows = {}
    for row in p.io_channels():
        rows.setdefault(row["device"], set()).add(row["channel"])
    assert {f"I{i}" for i in range(32)} <= rows["Module_1"] and {f"I{i}" for i in range(16)} <= rows["Module_2"]
    p.set_io("Module_3", "I31", "x")      # a channel of the new module takes a variable
    try:
        mekit.compose("TM241CE40R", ["TM3DI32K"], str(tmp_path / "y.project"))
        raise AssertionError
    except mekit.KitError as e:
        assert "TM241CE40R" in str(e)


def test_build_without_any_template_composes_the_cabinet(tmp_path):
    """Regression: with an empty library and no Machine Expert the build stopped on «нет шаблона»."""
    st = tmp_path / "proj" / "_work" / "st"
    st.mkdir(parents=True)
    (st / "project.json").write_text(json.dumps({"name": "Line", "controller": "TM241CE40T + 2×TM3DI32K + TM3DI16K",
                                                 "tasks": [{"name": "MAST", "interval": "20ms", "pous": ["Main"]}]}))
    (st / "Main.st").write_text("PROGRAM Main\nVAR\n\tx: BOOL;\nEND_VAR\n\nx := NOT x;\n", encoding="utf-8")
    env = {**__import__("os").environ, "SYSAI_ME_TEMPLATES": str(tmp_path / "empty")}
    env.pop("SYSAI_HOME", None)
    out = tmp_path / "proj" / "plc" / "Line.project"
    r_pick, r_build = _server([("plc_templates", {"controller": "TM241CE40T + 2×TM3DI32K + TM3DI16K"}),
                               ("plc_project_build", {"src_dir": str(st), "out_file": str(out)})], env)
    assert "соберёт контроллер и модули с нуля" in r_pick["content"][0]["text"]
    text = r_build["content"][0]["text"]
    assert not r_build.get("isError"), text
    assert "собраны с нуля" in text and "сходится" in text
    d = plctpl.describe(str(out))
    assert plctpl.model(d["controller"]) == "TM241CE40T" and d["modules"] == ["TM3DI32K", "TM3DI32K", "TM3DI16K"]
