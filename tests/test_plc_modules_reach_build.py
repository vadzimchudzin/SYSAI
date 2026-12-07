"""hub/seed/plc-kit — the modules of a cabinet reach the build, and a build without them writes nothing.

07.12, the field («Золотой початок») and a repeat on an artificial project: the agent rebuilt PLC1 again and again, and
every build put 4 variables of 12 on the channels — «в проекте нет устройства Module_1». The modules of the cabinet,
found by the scheme, came back from plc_units as a list of their own and never reached `project.controller` of the
specification; the check of the specification said a remark; the generator wrote the program and io_map.json for all
the channels; the build made the device tree of the processor alone, wrote the file and only then said what did not
stand. A rebuild changes nothing in that, so the agent went in a circle.

Here, on artificial cabinets (the scheme is a PDF written letter by letter, the device tree is the device kit of
plc-kit or the engine fixture — no customer data):
- the modules a scheme draws one way stand in the controller of the cabinet by themselves, and from there in the
  specification, the program and the project: every channel gets its variable;
- what the sheets do not say is asked once, and the engineer's answer stands in the controller the same way — also in
  a specification that was begun before the answer;
- a channel on a module the controller does not name is one error of the check, the program is not generated, and a
  build whose io map names a device the project does not hold writes no file;
- the same for several cabinets (`unit`) and for Haiwell.

Nothing here opens the file in Machine Expert or Haiwell Happy: «written» means the file reads back and its channels
hold the variables. The file is test_plc_… for the reason test_plc_loopguard.py gives: it takes the helpers of
test_hub_seed_plc_templates, which puts the plc-kit seed folder on sys.path."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path

import pytest

from test_hub_seed_plc_templates import _server, _template

import plcproj  # noqa: E402  (the plc-kit seed folder is on sys.path after the import above)
import plcspec  # noqa: E402
import plctpl  # noqa: E402
import plcunits  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
CABINET = "TM241CE40T + 2×TM3DI32K + TM3DQ32TK"
SCHEME = "materials/ShU1.pdf"
# two mechanisms on the channels of the processor, four on the modules: 12 channels, 8 of them on Module_1 … Module_3
PAIRS = [("DI.I0", "DQ.Q0"), ("DI.I1", "DQ.Q1"), ("Module_1.I0", "Module_3.Q0"), ("Module_1.I1", "Module_3.Q1"),
         ("Module_2.I0", "Module_3.Q2"), ("Module_2.I1", "Module_3.Q3")]
ON_MODULES = sorted(ch for pair in PAIRS for ch in pair if ch.startswith("Module_"))


def _sheet(model: str, letter: str, count: int) -> list:
    """A sheet of one module: its model and `count` channel labels (I0 …), sixteen in a row."""
    return [(600, 60, model)] + [(100 + 60 * (i % 16), 300 + 120 * (i // 16), f"{letter}{i}") for i in range(count)]


def _object(tmp_path: Path, schemes: dict):
    """A project folder with the schemes {file name: pages} in materials/, and the environment of the server: an empty
    template library (the device tree comes from the device kit) and a drawing cache of its own."""
    pytest.importorskip("pypdfium2")
    from test_hub_seed_drawings import _pdf
    proj = tmp_path / "obj"
    (proj / "materials").mkdir(parents=True)
    for name, pages in schemes.items():
        (proj / "materials" / name).write_bytes(_pdf(pages))
    return proj, _env(tmp_path)


def _env(tmp_path: Path, library: str = "empty") -> dict:
    env = {**os.environ, "SYSAI_ME_TEMPLATES": str(tmp_path / library), "SYSAI_DRAWING_CACHE": str(tmp_path / "cache")}
    env.pop("SYSAI_HOME", None)
    return env


def _text(result: dict) -> str:
    return result["content"][0]["text"]


def _mechanisms(pairs: list) -> dict:
    """Conveyors on the given (input, output) channels; a route over the first two when there are two."""
    routes = [{"id": "R1", "title": "Подача", "mechanisms": ["C1", "C2"]}] if len(pairs) > 1 else []
    return {"expected": {"mechanisms": len(pairs), "signals": 2 * len(pairs)},
            "types": {"conveyor": {"title": "Конвейер", "in": ["speed"], "out": ["run"], "pulse": ["speed"]}},
            "mechanisms": [{"id": f"C{n}", "type": "conveyor", "title": f"Конвейер {n}", "src": "Э3",
                            "in": {"speed": i}, "out": {"run": o}} for n, (i, o) in enumerate(pairs, 1)],
            "routes": routes}


def _fill(spec_file: Path, pairs: list) -> dict:
    """Write the mechanisms into a specification plc_spec_new made; its `project` stays as the tool wrote it."""
    spec = json.loads(spec_file.read_text(encoding="utf-8"))
    spec.update(_mechanisms(pairs))
    spec_file.write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
    return spec["project"]


def _spec(proj: Path, controller: str, pairs: list, name: str = "project") -> Path:
    """A specification written by hand, as the agent wrote it before: with the controller string it was given."""
    file = proj / "_work" / "spec" / f"{name}.spec.json"
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(json.dumps({"project": {"name": "Line", "controller": controller, "link": "opcua"}, **_mechanisms(pairs)},
                               ensure_ascii=False), encoding="utf-8")
    return file


def _st(tmp_path: Path, controller: str, rows: list) -> Path:
    """A program folder with one program and an io map — what plc_generate leaves for the build."""
    st = tmp_path / "proj" / "_work" / "st"
    st.mkdir(parents=True)
    (st / "project.json").write_text(json.dumps({"name": "Line", "controller": controller,
                                                 "tasks": [{"name": "MAST", "interval": "20ms", "pous": ["Main"]}]}))
    (st / "Main.st").write_text("PROGRAM Main\nVAR\n\tx: BOOL;\nEND_VAR\n\nx := NOT x;\n", encoding="utf-8")
    (st / "io_map.json").write_text(json.dumps(rows))
    return st


ROWS = [{"device": f"Module_{m}", "channel": f"I{c}", "variable": f"IO.x_Module_{m}_I{c}"} for m in (1, 2) for c in (0, 1)]


# ------------------------------------------------------------------ the scheme -> the specification -> the project
def test_the_modules_of_the_scheme_reach_the_project_and_every_channel_gets_its_variable(tmp_path):
    """The regression of 07.12, the whole way through the server: nobody writes the modules by hand."""
    proj, env = _object(tmp_path, {"ShU1.pdf": [[(100, 100, "TM241CE40T"), (300, 100, "CMT3072XH")], _sheet("TM3DI32K", "I", 32),
                                                _sheet("TM3DI32K", "I", 32), _sheet("TM3DQ32TK", "Q", 32)]})
    d = str(proj)
    (units,) = _server([("plc_units", {"project_dir": d})], env)
    data = units["structuredContent"]
    assert data["facts"]["units"][0]["controller"] == CABINET, _text(units)
    assert [(m["device"], m["model"], m["pages"]) for m in data["bus"][SCHEME]] == [
        ("Module_1", "TM3DI32K", [2]), ("Module_2", "TM3DI32K", [3]), ("Module_3", "TM3DQ32TK", [4])]
    # the agent is told what was read and where to say otherwise — and is not asked to write the modules himself
    assert "Module_2 — TM3DI32K (лист 3)" in _text(units) and "записаны в controller" in _text(units)
    assert not [a for a in data["ask_scheme"] if "модул" in a]

    _stage, new = _server([("plc_stage_update", {"project_dir": d, "facts": data["facts"]}),
                           ("plc_spec_new", {"project_dir": d})], env)
    assert not new.get("isError") and f"(контроллер {CABINET})" in _text(new)
    spec_file = proj / "_work" / "spec" / "project.spec.json"
    assert _fill(spec_file, PAIRS)["controller"] == CABINET

    out = proj / "plc" / "PLC1.project"
    check, gen, build = _server([("plc_spec_check", {"project_dir": d}), ("plc_generate", {"project_dir": d}),
                                 ("plc_project_build", {"src_dir": str(proj / "_work" / "st"), "out_file": str(out)})], env)
    summary = json.loads(_text(check))["summary"]
    assert summary["errors"] == 0 and summary["complete"] and "absent_modules" not in summary
    assert not gen.get("isError"), _text(gen)
    said = _text(build)
    assert not build.get("isError"), said
    assert "Переменные программы поставлены на каналы: 12 из 12." in said and "ОШИБКА" not in said
    assert plctpl.describe(str(out))["modules"] == ["TM3DI32K", "TM3DI32K", "TM3DQ32TK"]
    held = {f"{r['device']}.{r['channel']}" for r in plcproj.io(str(out)) if r["variable"]}
    assert set(ON_MODULES) <= held and len(held) == 12


def test_a_channel_on_a_module_the_controller_does_not_name_stops_the_check_and_the_program(tmp_path):
    """The specification of 07.12: the processor alone and channels on Module_1 … Module_3. Before, the check said a
    remark and the program with io_map.json for all the 12 channels was written."""
    proj = tmp_path / "obj"
    spec_file = _spec(proj, "TM241CE40T", PAIRS)
    got = plcspec.check(plcspec.load(str(spec_file)))
    errors = [i["text"] for i in got["issues"] if i["level"] == "error"]
    assert len(errors) == 1 and got["summary"]["errors"] == 1 and not got["summary"]["complete"]
    assert got["summary"]["absent_modules"] == {"Module_1": ["I0", "I1"], "Module_2": ["I0", "I1"], "Module_3": ["Q0", "Q1", "Q2", "Q3"]}
    # one error: how many channels, which module, which channels of which mechanism, what to write and where it is said
    assert "(«TM241CE40T») нет: 8" in errors[0]
    assert "Module_1: I0 — C3.speed, I1 — C4.speed; Module_2: I0 — C5.speed, I1 — C6.speed; Module_3: Q0 — C3.run" in errors[0]
    assert "Запишите в project.controller все модули шкафа по порядку на шине" in errors[0] and "plc_units {project_dir}" in errors[0]

    check, gen = _server([("plc_spec_check", {"project_dir": str(proj)}), ("plc_generate", {"project_dir": str(proj)})],
                         _env(tmp_path))
    assert json.loads(_text(check))["summary"]["absent_modules"]["Module_3"] == ["Q0", "Q1", "Q2", "Q3"]
    assert gen.get("isError") and "Module_1: I0 — C3.speed" in _text(gen)
    assert not (proj / "_work" / "st" / "io_map.json").exists(), "no io map is left for a build to take"

    # with the modules named the same specification is whole
    spec_file = _spec(proj, CABINET, PAIRS)
    assert plcspec.check(plcspec.load(str(spec_file)))["summary"]["complete"]


def test_a_module_number_past_the_bus_is_the_same_error_and_a_wrong_channel_of_a_named_module_is_not(tmp_path):
    def errors(channel, controller):
        data = {"project": {"name": "x", "controller": controller, "link": "opcua"}, **_mechanisms([(channel, "DQ.Q0")])}
        got = plcspec.check(data)
        return [i["text"] for i in got["issues"] if i["level"] == "error"], got["summary"].get("absent_modules")
    said, absent = errors("Module_4.I0", CABINET)                # three modules on the bus, the fourth is named
    assert absent == {"Module_4": ["I0"]} and len(said) == 1 and f"«{CABINET}»" in said[0]
    said, absent = errors("Module_3.I0", CABINET)                # the module is there, it has no inputs
    assert absent is None and any("канала Module_3.I0 у" in t for t in said)
    said, absent = errors("module_1.i3", CABINET)                # the case of the letters is not a reason to stop
    assert absent is None and said == []
    # Module_10 after Module_2: the modules of the error go in the order of the bus, not of the alphabet
    data = {"project": {"name": "x", "controller": "TM241CE40T", "link": "opcua"},
            **_mechanisms([("Module_10.I0", "DQ.Q0"), ("Module_2.I0", "DQ.Q1")])}
    assert list(plcspec.check(data)["summary"]["absent_modules"]) == ["Module_2", "Module_10"]


# ----------------------------------------------------------------------------------------- the build writes nothing
def test_the_build_writes_no_file_when_the_io_map_names_a_module_the_project_does_not_hold(tmp_path):
    """Before: «Новый проект → …», the file on the disk, and after it «не поставлены на каналы: … в проекте нет
    устройства Module_1» — an answer that «went through», so the agent built it again."""
    st = _st(tmp_path, "TM241CE40T", ROWS)
    out = tmp_path / "proj" / "plc" / "Line.project"
    args = {"src_dir": str(st), "out_file": str(out)}
    first, again = _server([("plc_project_build", args), ("plc_project_build", args)], _env(tmp_path))
    for r in (first, again):
        assert r["isError"] and r["structuredContent"]["written"] is False
        assert r["structuredContent"]["absent_devices"] == {"Module_1": ["I0", "I1"], "Module_2": ["I0", "I1"]}
    said = _text(first)
    assert said.startswith("Файл проекта не записан: в проекте нет устройств")
    assert "Module_1: I0, I1; Module_2: I0, I1 — каналов 4" in said                  # which module, which channels
    assert "(сейчас «TM241CE40T»)" in said and "plc_units {project_dir}" in said    # what to change and where it is said
    assert "plc_spec_check, plc_generate и снова plc_project_build" in said
    assert said.count("нет устройств") == 1 and "не поставлены на каналы" not in said, "one error, not one per channel"
    assert _text(again) == said, "a rebuild gives the same refusal — the guard of the window counts it as the same error"
    assert not out.exists() and not list(out.parent.glob("*.project")), "nothing is left in plc/ for the engineer to take"


def test_the_build_leaves_a_finished_file_as_it_was_and_says_a_rebuild_does_not_add_devices(tmp_path):
    """The file is already there (made before the channels of the modules were in the io map): the build into it does
    not add devices, so it is not touched — the engineer may have worked in it."""
    st = _st(tmp_path, "TM241CE40T", ROWS)
    (st / "io_map.json").unlink()
    out = tmp_path / "proj" / "plc" / "Line.project"
    args = {"src_dir": str(st), "out_file": str(out), "overwrite": True}
    env = _env(tmp_path)
    (made,) = _server([("plc_project_build", args)], env)
    assert out.is_file(), _text(made)
    before = hashlib.sha256(out.read_bytes()).hexdigest()
    (st / "io_map.json").write_text(json.dumps(ROWS))
    (r,) = _server([("plc_project_build", args)], env)
    said = _text(r)
    assert r["isError"] and r["structuredContent"]["written"] is False
    assert "Module_1: I0, I1; Module_2: I0, I1" in said and "он не изменён" in said and "другой out_file" in said
    assert "спросите у него" in said, "which file to keep is the engineer's to say"
    assert hashlib.sha256(out.read_bytes()).hexdigest() == before


def test_the_build_on_a_template_names_only_the_module_the_template_does_not_hold(tmp_path):
    st = _st(tmp_path, "TM241CE40T + 2×TM3DI32K", ROWS)
    template = _template(tmp_path / "t" / "One.project", "TM241CE40T/U", ["TM3DI32K"])
    out = tmp_path / "proj" / "plc" / "Line.project"
    (r,) = _server([("plc_project_build", {"src_dir": str(st), "out_file": str(out), "template_file": str(template)})],
                   _env(tmp_path))
    assert r["isError"] and r["structuredContent"]["absent_devices"] == {"Module_2": ["I0", "I1"]}
    assert "в шаблоне One.project" in _text(r) and "plc_templates" in _text(r) and not out.exists()


def test_absent_devices_are_told_apart_from_a_channel_a_device_does_not_have(tmp_path):
    """The module is in the project, the channel is not (the device kit holds a part of the channels of a model):
    that is said after the file, as before — the engineer assigns it in Machine Expert."""
    template = _template(tmp_path / "t" / "Two.project", "TM241CE40T/U", ["TM3DI32K", "TM3DI32K"])
    p = plcproj.open_project(str(template))
    assert plcproj.absent_devices(p, ROWS) == {}
    assert plcproj.absent_devices(p, ROWS + [{"device": "Module_10", "channel": "I1", "variable": "IO.a"},
                                             {"device": "module_3", "channel": "I10", "variable": "IO.b"},
                                             {"device": "Module_3", "channel": "I2", "variable": "IO.c"}]) == {
        "module_3": ["I10"], "Module_3": ["I2"], "Module_10": ["I1"]}
    assert plcproj.absent_devices(p, None) == {}
    with pytest.raises(plcproj.AbsentDevices) as exc:
        plcproj._bind(p, [{"device": "Module_7", "channel": f"I{n}", "variable": f"IO.v{n}"} for n in range(15)])
    assert exc.value.absent == {"Module_7": [f"I{n}" for n in range(15)]}
    assert "Module_7: I0, I1, I2, I3, I4, I5, I6, I7, I8, I9, I10, I11 … ещё 3 — каналов 15" in str(exc.value)


# -------------------------------------------------------------------------- what the sheets do not say is asked once
def test_the_engineers_answer_about_the_modules_stands_in_the_controller_and_in_a_specification_already_begun(tmp_path):
    """Eight labels of thirty-two on a sheet: one module or two is not seen, so it is asked — and the answer reaches the
    controller of the cabinet and the specification the agent began before it, with what the person picked kept."""
    proj, env = _object(tmp_path, {"ShU1.pdf": [[(100, 100, "TM241CE40T")], _sheet("TM3DI32K", "I", 8), _sheet("TM3DQ32TK", "Q", 8)]})
    d, key = str(proj), "modules:" + SCHEME
    (units,) = _server([("plc_units", {"project_dir": d})], env)
    data = units["structuredContent"]
    assert data["facts"]["units"][0]["controller"] == "TM241CE40T" and data["bus"] == {}, "nothing is guessed"
    (question,) = [a for a in data["ask_scheme"] if "модул" in a]
    assert "подписано каналов 8 из 32" in question and f'key: "{key}"' in question and "plc_findings" in question

    facts = data["facts"]
    facts["units"][0].update(language="st", link="modbus_tcp")           # the person picked them in the cards
    _stage, new, asked = _server([("plc_stage_update", {"project_dir": d, "facts": facts}),
                                  ("plc_spec_new", {"project_dir": d}), ("plc_findings", {"project_dir": d})], env)
    spec_file = proj / "_work" / "spec" / "project.spec.json"
    assert json.loads(spec_file.read_text(encoding="utf-8"))["project"]["controller"] == "TM241CE40T"
    assert [q["key"] for q in asked["structuredContent"]["questions"]] == [key], "the question waits in the findings"

    _answered, units = _server([("plc_findings", {"project_dir": d, "answer": [{"key": key, "answer": "2×TM3DI32K + TM3DQ32TK"}]}),
                                ("plc_units", {"project_dir": d})], env)
    data = units["structuredContent"]
    assert data["facts"]["units"][0]["controller"] == CABINET
    assert [(m["device"], m["from"]) for m in data["bus"][SCHEME]] == [
        ("Module_1", "ответ инженера"), ("Module_2", "ответ инженера"), ("Module_3", "ответ инженера")]
    assert not [a for a in data["ask_scheme"] if "модул" in a], "asked once"

    (stage,) = _server([("plc_stage_update", {"project_dir": d, "facts": data["facts"]})], env)
    got = json.loads(_text(stage))
    assert got["spec_controller"] == {"project": CABINET}
    project = json.loads(spec_file.read_text(encoding="utf-8"))["project"]
    assert project["controller"] == CABINET and project["link"] == "modbus_tcp"
    unit = got["facts"]["units"][0]
    assert (unit["language"], unit["link"]) == ("st", "modbus_tcp"), "the modules of the same processor unpick nothing"


def test_a_controller_string_that_names_modules_is_never_replaced(tmp_path):
    assert plcunits.fuller("", CABINET) == CABINET
    assert plcunits.fuller("TM241CE40T", CABINET) == CABINET
    assert plcunits.fuller("tm241ce40t", CABINET) == CABINET
    assert plcunits.fuller("TM241CE40T + TM3DI16K", CABINET) == "TM241CE40T + TM3DI16K"      # the agent's own, kept
    assert plcunits.fuller("TM241CE40R", CABINET) == "TM241CE40R"                            # another processor
    assert plcunits.fuller(CABINET, "TM241CE40T") == CABINET and plcunits.fuller(CABINET, "") == CABINET
    assert plcunits.config_of("TM241CE40T", ["TM3DI32K", "TM3DI32K", "TM3DQ32TK", "TM3DI32K"]) == \
        "TM241CE40T + 2×TM3DI32K + TM3DQ32TK + TM3DI32K"
    assert plcunits.config_of("TM241CE40T", []) == "TM241CE40T"
    # the file of a specification: only project.controller changes
    spec_file = _spec(tmp_path, "TM241CE40T", PAIRS)
    before = json.loads(spec_file.read_text(encoding="utf-8"))
    assert plcspec.set_controller(str(spec_file), CABINET) == "TM241CE40T"
    after = json.loads(spec_file.read_text(encoding="utf-8"))
    assert after["project"]["controller"] == CABINET
    after["project"]["controller"] = "TM241CE40T"
    assert after == before


def _digest(channels: list, parts: dict, sheets=()) -> dict:
    return {"version": 1, "files": [{"file": "materials/Э3.pdf", "title": "Элеватор", "sheets": list(sheets), "parts": parts,
                                     "channels": channels}]}


def _labels(page: int, model: str, letter: str, numbers) -> list:
    return [{"page": page, "module": model, "channel": f"{letter}{n}"} for n in numbers]


def test_the_bus_is_read_from_the_sheets_only_where_they_say_it_one_way():
    parts = {"TM241CE40T": {"count": 1, "pages": [1]}, "TM3DI32K": {"count": 2, "pages": [2, 3, 4]},
             "TM3DQ16TK": {"count": 1, "pages": [5]}}
    # one module drawn on two sheets (I0…I15, I16…I31), the next one of the same model on one, then the outputs
    whole = (_labels(2, "TM3DI32K", "I", range(16)) + _labels(3, "TM3DI32K", "I", range(16, 32))
             + _labels(4, "TM3DI32K", "I", range(32)) + _labels(5, "TM3DQ16TK", "Q", range(16)))
    got = plcunits.from_digest(_digest(whole, parts))
    assert got["units"][0]["controller"] == "TM241CE40T + 2×TM3DI32K + TM3DQ16TK" and not got["questions"]
    assert [(m["device"], m["pages"]) for m in got["bus"]["materials/Э3.pdf"]] == [
        ("Module_1", [2, 3]), ("Module_2", [4]), ("Module_3", [5])]

    def asked(channels, with_parts=parts):
        got = plcunits.from_digest(_digest(channels, with_parts))
        assert got["units"][0]["controller"] == "TM241CE40T" and got["bus"] == {}, "what is not read is not guessed"
        (q,) = got["questions"]
        assert q["key"] == "modules:materials/Э3.pdf"
        return q["question"]
    assert "подписано каналов 16 из 32" in asked(_labels(2, "TM3DI32K", "I", range(16)))
    assert "каналы двух модулей" in asked(_labels(2, "TM3DI32K", "I", range(32)) + _labels(2, "TM3DQ16TK", "Q", range(16)))
    assert "которых у этой модели нет" in asked(_labels(2, "TM3DI32K", "I", range(32)) + _labels(2, "TM3DI32K", "I", [40]))
    assert "его каналов на листах нет" in asked(_labels(2, "TM3DI32K", "I", range(32)) + _labels(4, "TM3DI32K", "I", range(32)))
    nine = {"TM241CE40T": {"count": 1, "pages": [1]}, "TM3DI32K": {"count": 9, "pages": list(range(2, 11))}}
    over = [c for page in range(2, 11) for c in _labels(page, "TM3DI32K", "I", range(32))]
    assert "их не больше 7" in asked(over, nine)

    # an answer that does not read is said, and the processor stays alone
    for answer, why in (("TM3XX99", "в каталоге нет"), ("TM241CE24T + TM3DI32K", "другой процессор"), ("TM241CE40T", "не названы")):
        got = plcunits.from_digest(_digest(whole, parts), {"modules:materials/Э3.pdf": answer})
        assert got["units"][0]["controller"] == "TM241CE40T" and any(why in a for a in got["ask"]), answer
    # the engineer's answer goes before the sheets; «нет» is an answer too
    got = plcunits.from_digest(_digest(whole, parts), {"modules:materials/Э3.pdf": "TM3DI32K"})
    assert got["units"][0]["controller"] == "TM241CE40T + TM3DI32K" and not got["questions"]
    got = plcunits.from_digest(_digest(whole, parts), {"modules:materials/Э3.pdf": "нет"})
    assert got["units"][0]["controller"] == "TM241CE40T" and not got["questions"] and not got["ask"]


# ------------------------------------------------------------------------------------------------ several cabinets
def test_two_cabinets_each_get_their_own_modules_and_their_own_specification(tmp_path):
    proj, env = _object(tmp_path, {
        "ShU1.pdf": [[(100, 100, "TM241CE40T")], _sheet("TM3DI32K", "I", 32), _sheet("TM3DQ32TK", "Q", 32)],
        "ShU2.pdf": [[(100, 100, "TM241CE40T")], _sheet("TM3DI16K", "I", 16)]})
    d = str(proj)
    (units,) = _server([("plc_units", {"project_dir": d})], env)
    facts = units["structuredContent"]["facts"]
    assert [(u["id"], u["controller"]) for u in facts["units"]] == [
        ("PLC1", "TM241CE40T + TM3DI32K + TM3DQ32TK"), ("PLC2", "TM241CE40T + TM3DI16K")], _text(units)
    _stage, one, two = _server([("plc_stage_update", {"project_dir": d, "facts": facts}),
                                ("plc_spec_new", {"project_dir": d, "unit": "PLC1"}),
                                ("plc_spec_new", {"project_dir": d, "unit": "PLC2"})], env)
    assert not one.get("isError") and not two.get("isError"), _text(one) + _text(two)
    spec = proj / "_work" / "spec"
    assert _fill(spec / "PLC1.spec.json", [("Module_1.I0", "Module_2.Q0")])["controller"] == "TM241CE40T + TM3DI32K + TM3DQ32TK"
    # the second cabinet has one module: a channel on Module_2 is its own error, the first cabinet is not asked
    assert _fill(spec / "PLC2.spec.json", [("Module_1.I0", "DQ.Q0"), ("Module_2.I0", "DQ.Q1")])["controller"] == "TM241CE40T + TM3DI16K"
    good, bad, gen = _server([("plc_spec_check", {"project_dir": d, "unit": "PLC1"}),
                              ("plc_spec_check", {"project_dir": d, "unit": "PLC2"}),
                              ("plc_generate", {"project_dir": d, "unit": "PLC2"})], env)
    assert json.loads(_text(good))["summary"]["complete"]
    assert json.loads(_text(bad))["summary"]["absent_modules"] == {"Module_2": ["I0"]}
    assert gen.get("isError") and "Module_2: I0 — C2.speed" in _text(gen)

    out = proj / "plc" / "PLC1.project"
    gen, build = _server([("plc_generate", {"project_dir": d, "unit": "PLC1"}),
                          ("plc_project_build", {"src_dir": str(proj / "_work" / "st" / "PLC1"), "out_file": str(out)})], env)
    assert not gen.get("isError"), _text(gen)
    assert not build.get("isError") and "поставлены на каналы: 2 из 2." in _text(build), _text(build)
    assert plctpl.describe(str(out))["modules"] == ["TM3DI32K", "TM3DQ32TK"]


def test_two_cabinets_on_one_scheme_are_asked_about_their_modules_each():
    """Which sheets are whose cabinet the pass does not say: the modules of each are asked under the key of its src,
    and each answer stands in its own controller."""
    dig = {"version": 1, "files": [{"file": "materials/Э3.pdf", "title": "Элеватор",
                                    "sheets": [{"page": 1, "title": "ШУ-1 Питание"}, {"page": 5, "title": "ШУ-2 Питание"}],
                                    "parts": {"TM241CE40T": {"count": 2, "pages": [1, 5]},
                                              "TM3DI32K": {"count": 3, "pages": [2, 3, 6]}}}]}
    got = plcunits.from_digest(dig)
    assert [u["controller"] for u in got["units"]] == ["TM241CE40T", "TM241CE40T"]
    assert [q["key"] for q in got["questions"]] == ["modules:materials/Э3.pdf · ШУ-1", "modules:materials/Э3.pdf · ШУ-2"]
    got = plcunits.from_digest(dig, {"modules:materials/Э3.pdf · ШУ-1": "2×TM3DI32K", "modules:materials/Э3.pdf · ШУ-2": "TM3DI32K"})
    assert [(u["cabinet"], u["controller"]) for u in got["units"]] == [("ШУ-1", "TM241CE40T + 2×TM3DI32K"), ("ШУ-2", "TM241CE40T + TM3DI32K")]
    assert not got["questions"] and [len(got["bus"][u["src"]]) for u in got["units"]] == [2, 1]


# --------------------------------------------------------------------------------------------------------- Haiwell
def test_haiwell_takes_the_answer_about_its_modules_and_never_wrote_a_project_without_them(tmp_path):
    """The neighbour path. Haiwell names a channel by its address, so a module that is not named is an address that
    does not exist: the check and hawell_export refused it before 07.12 as well — only the modules did not reach the
    controller string by themselves. The sheets of a Haiwell cabinet are not read for the bus (its X/Y labels are not
    attributed to a module): the modules are asked."""
    dig = {"version": 1, "files": [{"file": "materials/HW.pdf", "title": "ШУ", "sheets": [],
                                    "parts": {"T60S0T": {"count": 1, "pages": [1]}, "H16DI": {"count": 2, "pages": [2, 3]}}}]}
    got = plcunits.from_digest(dig)
    assert got["units"][0]["controller"] == "T60S0T" and [q["key"] for q in got["questions"]] == ["modules:materials/HW.pdf"]
    got = plcunits.from_digest(dig, {"modules:materials/HW.pdf": "2×H16DI"})
    assert got["units"][0]["controller"] == "T60S0T + 2×H16DI"
    assert [(m["device"], m["model"]) for m in got["bus"]["materials/HW.pdf"]] == [("M1", "H16DI"), ("M2", "H16DI")]

    def spec(controller):
        return {"project": {"name": "x", "controller": controller, "link": "modbus_tcp"}, **_mechanisms([("X50", "Y0")])}
    alone = plcspec.check(spec("T60S0T"))
    assert alone["summary"]["errors"] == 1 and any("канала X50 у T60S0T нет" in i["text"] for i in alone["issues"])
    assert plcspec.check(spec("T60S0T + H16DI"))["summary"]["errors"] == 0

    loader = importlib.util.spec_from_file_location("hawell_modules", ROOT / "hub" / "seed" / "haiwell-happy" / "hawell.py")
    hawell = importlib.util.module_from_spec(loader)
    loader.loader.exec_module(hawell)
    file = tmp_path / "hw.spec.json"
    file.write_text(json.dumps(spec("T60S0T"), ensure_ascii=False), encoding="utf-8")
    with pytest.raises(hawell.HawellError, match="канала X50 нет у контроллера и модулей объекта"):
        hawell.export(str(file), str(tmp_path / "hw"))
    assert not (tmp_path / "hw").exists()
