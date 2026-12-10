"""hub/seed/plc-kit — the chain of a project with two controllers goes from the first pass to the program without a
template `.project`.

The field, 01.12: the agent found two controllers (TM241CE40T and a Haiwell) and stopped: «нужны настоящие имена
каналов из шаблона Machine Expert», stage plc — problem. A template is not needed for that: Machine Expert names the
inputs and outputs of an M241 and its TM3 modules itself (DI.I0, DQ.Q0, Module_1.I0 …), Haiwell by the address
(X0, Y0, every module from the next multiple of 8). Here: the channels by the catalog, a specification per controller,
the check against the catalog, the program, and answers that say the next call instead of asking for a template."""
import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SEED = ROOT / "hub" / "seed" / "plc-kit"
sys.path.append(str(SEED))
import plcchan  # noqa: E402
import plcspec  # noqa: E402

from test_hub_seed_plc import _server  # noqa: E402

ME = "TM241CE40T + 2×TM3DI32K + TM3DQ16T"
HW = "T60S0T + H16DI + H08DOR"
DRIVE = Path("/home/daytona/drive")


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _result(r, n):
    """The answer to the n-th call of _server (0-based) — text, data, is it an error."""
    res = r[2 + n]["result"]
    return res["content"][0]["text"], res.get("structuredContent") or {}, bool(res.get("isError"))


def _types():
    return {"conveyor": {"title": "Конвейер", "in": ["speed"], "out": ["run"], "pulse": ["speed"]},
            "fan": {"title": "Вентилятор", "in": ["ok"], "out": ["run"], "faults": ["!ok"]}}


def _fill(file: Path, channels: dict):
    data = json.loads(file.read_text(encoding="utf-8"))
    data["expected"] = {"mechanisms": 2, "signals": 5}
    data["types"] = _types()
    data["mechanisms"] = [
        {"id": "C1", "type": "conveyor", "title": "Конвейер 1", "src": "Э3 лист 4",
         "in": {"speed": channels["speed"]}, "out": {"run": channels["c_run"]}},
        {"id": "F1", "type": "fan", "title": "Вентилятор 1", "src": "Э3 лист 5",
         "in": {"ok": channels["ok"]}, "out": {"run": channels["f_run"]}}]
    data["signals"] = [{"id": "EStop", "title": "Аварийный стоп", "dir": "in", "channel": channels["estop"],
                        "role": "estop", "src": "Э3 лист 2"}]
    data["routes"] = [{"id": "R1", "title": "Подача", "mechanisms": ["C1", "F1"]}]
    file.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return data


def test_the_channels_of_a_controller_come_from_the_catalog():
    me = plcchan.channels(ME)
    assert me["program"] == "machine_expert" and me["ok"] and me["counts"] == {"inputs": 88, "outputs": 32}
    assert [d["device"] for d in me["devices"]] == ["DI", "DQ", "Module_1", "Module_2", "Module_3"]
    specs = {r["spec"] for r in me["rows"]}
    assert {"DI.I0", "DI.I23", "DQ.Q15", "Module_1.I31", "Module_2.I0", "Module_3.Q15"} <= specs
    assert not {"DI.I24", "DQ.Q16", "Module_3.I0", "Module_4.I0"} & specs
    hw = plcchan.channels("Haiwell " + HW)
    assert hw["program"] == "haiwell_happy" and hw["controller"] == "T60S0T"
    # the same rule as the address map of Haiwell Happy (gpchw.plan): every module from the next multiple of 8
    gpchw = _load("gpchw_chain", ROOT / "hub" / "seed" / "haiwell-happy" / "gpchw.py")
    plan = gpchw.plan(gpchw.find_models(HW))
    for d, m in zip(hw["devices"], plan):
        assert d["inputs"] == [f"X{m['first_x'] + i}" for i in range(m["di"])]
        assert d["outputs"] == [f"Y{m['first_y'] + i}" for i in range(m["do"])]
    with pytest.raises(plcchan.ChannelError, match="M221"):
        plcchan.channels("TM221CE24T")
    with pytest.raises(plcchan.ChannelError):
        plcchan.channels("Siemens S7-1200")


@pytest.mark.skipif(not (DRIVE / "rodina").is_dir(), reason="проекты компании с диска — только на стенде")
def test_the_names_are_those_machine_expert_gives():
    """Родина: M241 + семь модулей TM3 — входы и выходы процессора называются так же, как в настоящем проекте."""
    import plcproj
    rows = plcproj.io(str(next((DRIVE / "rodina").rglob("Rodina.project"))))
    real = {f"{r['device']}.{r['channel']}" for r in rows if r["direction"] in ("input", "output")}
    ours = {r["spec"] for r in plcchan.channels("TM241CE40T")["rows"]}
    assert ours <= real
    assert {d for d in (x.split(".")[0] for x in real) if d.startswith("Module_")} == {f"Module_{n}" for n in range(1, 8)}


def test_two_controllers_go_from_the_first_pass_to_the_program_without_a_template(tmp_path):
    proj = tmp_path / "Объект"
    proj.mkdir()
    units = [{"id": "PLC1", "title": "Шкаф 1", "controller": ME, "panel": "cMT3072XH", "link": "opcua", "language": "st"},
             {"id": "PLC2", "title": "Шкаф 2", "controller": HW, "panel": "cMT3072XH", "link": "modbus_tcp",
              "language": "ld"}]
    d = str(proj)
    r = _server([("plc_stage_update", {"project_dir": d, "facts": {"units": units, "order": "parallel"}}),
                 ("plc_spec_check", {"project_dir": d}),
                 ("plc_channels", {"project_dir": d, "unit": "PLC1"}),
                 ("plc_spec_new", {"project_dir": d, "unit": "PLC1"}),
                 ("plc_spec_new", {"project_dir": d, "unit": "PLC2"}),
                 ("plc_channels", {"project_dir": d, "unit": "PLC2"}),
                 ("plc_spec_new", {"project_dir": d, "unit": "PLC9"})])
    text, _, bad = _result(r, 1)       # no unit with two controllers: the answer names the call, not a template
    assert bad and "plc_spec_new {project_dir, unit: PLC1}" in text and "шаблон" not in text.lower()
    text, data, bad = _result(r, 2)
    assert not bad and data["from"] == "pipeline.json facts" and "Module_1.I0" in text and "не нужен" in text
    text, data, bad = _result(r, 3)
    assert not bad and data["project"]["controller"] == ME and "Шаблон .project не нужен" in text
    spec1 = proj / "_work" / "spec" / "PLC1.spec.json"
    assert json.loads(spec1.read_text(encoding="utf-8"))["project"]["controller"] == ME
    spec2 = proj / "_work" / "spec" / "PLC2.spec.json"
    assert json.loads(spec2.read_text(encoding="utf-8"))["project"]["link"] == "modbus_tcp"
    text, data, _ = _result(r, 5)
    assert data["program"] == "haiwell_happy" and "X40" in text and data["from"] == "_work/spec/PLC2.spec.json"
    text, _, bad = _result(r, 6)
    assert bad and "PLC9" in text and "PLC1, PLC2" in text

    # the Machine Expert cabinet: channels on the processor and on the modules, checked against the catalog
    _fill(spec1, {"speed": "DI.I0", "c_run": "DQ.Q0", "ok": "Module_2.I7", "f_run": "Module_3.Q15", "estop": "!DI.I23"})
    # the Haiwell cabinet: the address is the channel
    _fill(spec2, {"speed": "X0", "c_run": "Y0", "ok": "X41", "f_run": "PLC.Y24", "estop": "!X5"})
    r = _server([("plc_spec_check", {"project_dir": d, "unit": "PLC1"}),
                 ("plc_spec_check", {"project_dir": d, "unit": "PLC2"}),
                 ("plc_generate", {"project_dir": d, "unit": "PLC1"}),
                 ("plc_generate", {"project_dir": d, "unit": "PLC2"}),
                 ("plc_stage_update", {"project_dir": d, "stage": "materials", "state": "done"}),
                 ("plc_project_build", {"src_dir": str(proj / "_work" / "st" / "PLC1"),
                                        "out_file": str(proj / "plc" / "PLC1.project")})])
    one = json.loads(_result(r, 0)[0])
    assert one["summary"]["complete"] and one["summary"]["channels_checked_by"] == "catalog", one
    assert one["summary"]["controller_channels"] == 120 and "plc_generate {project_dir, unit: PLC1}" in one["next"]
    two = json.loads(_result(r, 1)[0])
    assert two["summary"]["complete"] and two["summary"]["controller_channels_free"] == 84 - 5, two
    text, data, bad = _result(r, 2)
    assert not bad and data["check"]["errors"] == 0 and data["io_map"]["count"] == 5
    assert data["out_dir"] == str(proj / "_work" / "st" / "PLC1")
    meta = json.loads((proj / "_work" / "st" / "PLC1" / "project.json").read_text(encoding="utf-8"))
    assert meta["controller"] == ME                      # me_create takes the controller and its modules from here
    assert "один шаг: plc_project_build" in text and "plc_io_list" in text   # one build path, no menu of four
    assert "me_create" not in text
    bound = json.loads((proj / "_work" / "st" / "PLC1" / "io_map.json").read_text(encoding="utf-8"))
    assert len(bound) == 5 and all(b["variable"].startswith("IO.") and b["mechanism"] is not None for b in bound)
    text, _, bad = _result(r, 3)
    assert bad and "hawell_export" in text                # Haiwell is written by its own tool, in LD
    stage = json.loads(_result(r, 4)[0])
    assert stage["spec_PLC1"]["complete"] and stage["spec_PLC2"]["complete"] and "spec_note" not in stage
    text, data, bad = _result(r, 5)
    assert bad and "me_create" in text and data["written"] is False

    # Haiwell Happy puts the signals on the addresses of the specification
    hawell = _load("hawell_chain", ROOT / "hub" / "seed" / "haiwell-happy" / "hawell.py")
    # The address-mapping fixture does not have a qualified Haiwell pulse-protection variant.
    # An explicit protection must not be silently treated as a monitor. Test both the refusal and the
    # intended plain monitoring fixture, without changing the Machine Expert spec.
    with pytest.raises(hawell.HawellError, match="pulse"):
        hawell.export(str(spec2), str(proj / "_work" / "hw" / "PLC2"))
    hw_spec = json.loads(spec2.read_text(encoding="utf-8"))
    del hw_spec["types"]["conveyor"]["pulse"]
    hw_spec["types"]["conveyor"]["input_roles"] = {"speed": "monitor"}
    spec2.write_text(json.dumps(hw_spec, ensure_ascii=False), encoding="utf-8")
    got = hawell.export(str(spec2), str(proj / "_work" / "hw" / "PLC2"))
    table = json.dumps(got, ensure_ascii=False)
    assert "X41" in table and "Y24" in table


def test_a_wrong_channel_says_what_the_controller_has(tmp_path):
    def errors(channel, controller=ME):
        data = {"project": {"name": "x", "controller": controller, "link": "opcua"}, "expected": {"mechanisms": 1, "signals": 2},
                "types": _types(),
                "mechanisms": [{"id": "C1", "type": "conveyor", "title": "К", "src": "Э3",
                                "in": {"speed": channel}, "out": {"run": "DQ.Q0" if controller == ME else "Y0"}}]}
        return [i["text"] for i in plcspec.check(data)["issues"] if i["level"] == "error"]
    assert errors("Module_1.I0") == []
    # a module the controller string does not name: one error that says the module, its channels and what to write
    (absent,) = errors("Module_4.I0")
    assert "Module_4: I0 — C1.speed" in absent and f"«{ME}»" in absent and "plc_units" in absent and "plc_channels" in absent
    assert any("Module_3.I0 у" in t for t in errors("Module_3.I0"))           # TM3DQ16T has no inputs
    assert any("адрес, а не имя канала" in t for t in errors("%IX0.3"))
    assert any("это выход" in t for t in errors("DQ.Q1"))
    assert any("у Haiwell канал — это адрес" in t for t in errors("DI.I0", HW))
    assert any("X99 у" in t for t in errors("X99", HW))
    # the controller alone: a module it does not name is an error (before 07.12 it was a remark, and the build put the
    # variables only on the channels of the processor); a device under the engineer's own name stays a remark
    def alone(channel):
        data = {"project": {"name": "x", "controller": "TM241CE40T", "link": "opcua"}, "expected": {"mechanisms": 1, "signals": 2},
                "types": _types(), "mechanisms": [{"id": "C1", "type": "conveyor", "title": "К", "src": "Э3",
                                                     "in": {"speed": channel}, "out": {"run": "DQ.Q0"}}]}
        return plcspec.check(data)
    got = alone("Module_5.I12")
    assert got["summary"]["errors"] == 1 and got["summary"]["absent_modules"] == {"Module_5": ["I12"]}
    assert not got["summary"]["complete"]
    got = alone("IN1.I0")
    assert got["summary"]["errors"] == 0 and "absent_modules" not in got["summary"]
    assert any("IN1" in i["text"] and "template_file" in i["text"] for i in got["issues"] if i["level"] == "warning")


def test_machine_expert_puts_the_modules_on_the_bus_by_the_catalog():
    me = _load("me_server_chain", ROOT / "hub" / "seed" / "machine-expert" / "server.py")
    model, modules, note = me._me_tree(ME)
    assert model == "TM241CE40T" and [m["model"] for m in modules] == ["TM3DI32K", "TM3DI32K", "TM3DQ16T"] and note == ""
    assert all(m["type"] and m["id"] and m["version"] for m in modules)
    assert me._me_tree("TM241CE40R") == ("TM241CE40R", [], "")
    # the hardware goes in whole or the call fails (tests/test_me_create_strict.py): a name outside the catalog with
    # something next to it used to come back as the name alone, the rest dropped without a word
    with pytest.raises(me.HardwareError, match="Неизвестный ПЛК, что-то"):
        me._me_tree("Неизвестный ПЛК + что-то")
    model, modules, note = me._me_tree("Неизвестный ПЛК")
    assert (model, modules) == ("Неизвестный ПЛК", []) and note.startswith("состав с каталогом не сверен")
    job = (ROOT / "hub" / "seed" / "machine-expert" / "me_job.py").read_text(encoding="utf-8")
    assert "def add_modules" in job and "u'Module_%d'" in job


def test_me_create_without_a_folder_names_the_step_before_it():
    """01.12: «создать пустой проект ME» — отказ «нужны параметры» и агент встал. Ответ называет шаг перед этим."""
    me = _load("me_server_chain2", ROOT / "hub" / "seed" / "machine-expert" / "server.py")
    said = me._missing("me_create", {"out_file": "C:/x/plc/A.project", "controller": ME})
    assert "src_dir" in said and "plc_generate" in said and "Шаблон для этого не нужен" in said


def test_io_list_writes_every_bound_signal(tmp_path):
    import importlib.util
    spec = importlib.util.spec_from_file_location("plciolist_t", ROOT / "hub" / "seed" / "plc-kit" / "plciolist.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    rows = [{"device": "Module_2", "channel": "I3", "variable": "IO.x_DI_I3", "signal": "M1_run", "direction": "in",
             "type": "BOOL", "mechanism": "M1", "title": "Нория: run"},
            {"device": "Module_1", "channel": "Q0", "variable": "IO.y_DQ_Q0", "signal": "M1_on", "direction": "out",
             "type": "BOOL", "mechanism": "M1", "title": "Нория: on"}]
    out = tmp_path / "docs" / "IO.xlsx"
    assert mod.write(rows, str(out)) == 2
    from openpyxl import load_workbook
    ws = load_workbook(out).active
    assert ws["B2"].value == "Module_1" and ws["F2"].value == "Выход" and ws["D3"].value == "IO.x_DI_I3"
    csv_out = tmp_path / "IO.csv"
    assert mod.write(rows, str(csv_out)) == 2 and "Module_2;I3" in csv_out.read_text(encoding="utf-8-sig")


def test_spec_check_finds_a_mechanism_of_the_scheme_the_spec_lost():
    import importlib.util
    sys.path.insert(0, str(ROOT / "hub" / "seed" / "plc-kit"))
    spec = importlib.util.spec_from_file_location("plcspec_draw", ROOT / "hub" / "seed" / "plc-kit" / "plcspec.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    data = {"project": {"name": "x", "controller": "TM241CE40T", "link": "opcua"}, "expected": {"mechanisms": 1, "signals": 0},
            "types": {}, "mechanisms": [{"id": "N1", "type": "", "title": "Нория", "in": {}, "out": {}, "drawing": "14"}],
            "signals": [], "routes": []}
    drawn = [{"mechanism": "14", "drive": True, "devices": ["14M1"], "sheets": [3]},
             {"mechanism": "15", "drive": True, "devices": ["15M1", "15KM1"], "sheets": [4]},
             {"mechanism": "20", "drive": False, "devices": ["20SQ1"], "sheets": [5]}]
    texts = [i["text"] for i in mod.check(data, None, drawn)["issues"] if i["where"] == "схема"]
    assert any("механизм 15 с двигателем" in t and "15KM1" in t for t in texts)
    assert not any("механизм 14 " in t or "механизм 20" in t for t in texts)   # in the spec / no motor
    texts = [i["text"] for i in mod.check(data)["issues"] if i["where"] == "схема"]
    assert texts == []                                                    # without a scheme nothing is checked against it
