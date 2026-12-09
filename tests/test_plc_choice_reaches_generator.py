"""OD-1, пункт 7: выбор шкафа из «Выбора» доходит до генератора, проверки и сборки.

Язык, связь и стиль, выбранные в окне, лежат в pipeline.json. До этой правки plc_generate читал оттуда один стиль:
связь брал из спецификации (после смены в окне она там оставалась старой), о языке молчал. plc_check принимал только
путь и о шкафе не знал. plc_project_build о выбранном языке не говорил.

* plc_generate читает язык, связь, стиль и панель своего шкафа и называет в ответе, что взято и откуда;
* связь, сменённая в окне, доходит до существующей спецификации: когда выбор записал агент (plc_stage_update) и когда
  его записало само окно (pipeline.json) — тогда её переносит следующий plc_generate;
* plc_check принимает project_dir и unit, сам находит папку программы шкафа и называет, чем программа расходится с
  выбором; вызов с одним path отвечает как раньше;
* plc_project_build называет расхождение выбранного языка и языка блоков;
* четвёртая группа «Выбора» — среда панели: plc_units называет две среды со связями каждой, plc_stage_update
  хранит их и выбор инженера, plc_generate называет выбранную среду и откуда она.
"""
import json
import re
import sys
from pathlib import Path

import pytest

sys.path.append(str(Path(__file__).resolve().parent))
from test_plc_modules_reach_build import ROWS, _env, _server, _spec, _st, _text  # noqa: E402

import hwcat  # noqa: E402  (the plc-kit seed folder is on sys.path after the import above)
import plclink  # noqa: E402
import plcstage  # noqa: E402
import plcunits  # noqa: E402

CPU = "TM241CE40T"
PAIRS = [("DI.I0", "DQ.Q0"), ("DI.I1", "DQ.Q1")]


def _unit(uid: str = "PLC1", **picked) -> dict:
    return {"id": uid, "title": f"Шкаф {uid}", "controller": CPU, "panel": "cMT3072X", **picked}


def _pipeline(proj: Path, *units) -> Path:
    (proj / "_work").mkdir(parents=True, exist_ok=True)
    file = proj / "pipeline.json"
    file.write_text(json.dumps({"stages": {}, "facts": {"units": list(units)}}, ensure_ascii=False), encoding="utf-8")
    return file


def _pick(file: Path, unit: str, **picked) -> None:
    """What the window does when the engineer clicks a tile: the pick goes into pipeline.json, no tool is called."""
    data = json.loads(file.read_text(encoding="utf-8"))
    row = next(u for u in data["facts"]["units"] if u["id"] == unit)
    row.update(picked)
    file.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def _link(spec_file: Path) -> str:
    return json.loads(spec_file.read_text(encoding="utf-8"))["project"]["link"]


def test_generate_names_what_it_took_from_the_choice_and_where_from(tmp_path):
    proj = tmp_path / "proj"
    _pipeline(proj, _unit("PLC1", language="st", link="modbus_tcp"), _unit("PLC2", language="st", link="opcua"))
    spec1 = _spec(proj, CPU, PAIRS, "PLC1")
    _spec(proj, CPU, PAIRS, "PLC2")
    d = str(proj)
    one, two = _server([("plc_generate", {"project_dir": d, "unit": "PLC1"}),
                        ("plc_generate", {"project_dir": d, "unit": "PLC2"})], _env(tmp_path))
    assert not one.get("isError") and not two.get("isError"), _text(one) + _text(two)

    choice = one["structuredContent"]["choice"]
    assert (choice["language"]["value"], choice["language"]["from"]) == ("st", "choice")
    assert choice["link"] == {"value": "modbus_tcp", "from": "choice", "spec_was": "opcua"}
    assert choice["style"] == {"value": "", "from": ""}
    # the model of the panel comes from the materials or from the engineer's answer, not from a tile of «Выбор»
    assert choice["panel"] == {"value": "cMT3072X", "from": "facts", "program": "EasyBuilder Pro"}
    said = _text(one)
    assert "Выбор шкафа PLC1" in said and "язык ST — из «Выбора»" in said, said
    assert "связь Modbus TCP — из «Выбора» (в спецификации была OPC UA, исправлено)" in said, said
    assert "стиль не выбран" in said and "панель cMT3072X (EasyBuilder Pro) — из фактов проекта" in said, said
    # the pick is stronger than the specification: the program and the specification are on the picked link
    assert _link(spec1) == "modbus_tcp"
    assert json.loads((proj / "_work" / "st" / "PLC1" / "project.json").read_text(encoding="utf-8"))["link"]["kind"] == "modbus_tcp"

    other = two["structuredContent"]["choice"]
    assert other["language"] == {"value": "st", "from": "choice"}
    assert other["link"] == {"value": "opcua", "from": "choice"}, "the same link as the specification: nothing was changed"
    assert "язык ST — из «Выбора»" in _text(two) and "исправлено" not in _text(two)


def test_generate_says_so_when_nothing_was_picked(tmp_path):
    proj = tmp_path / "proj"
    _pipeline(proj, {"id": "PLC1", "title": "Шкаф", "controller": CPU})
    spec = _spec(proj, CPU, PAIRS)
    (got,) = _server([("plc_generate", {"project_dir": str(proj)})], _env(tmp_path))
    assert not got.get("isError"), _text(got)
    choice = got["structuredContent"]["choice"]
    assert choice["language"] == {"value": "st", "from": "default"}
    assert choice["link"] == {"value": "opcua", "from": "spec"}
    assert choice["panel"] == {"value": "", "from": ""}
    said = _text(got)
    assert "язык ST — в «Выборе» не выбран, генератор пишет ST" in said, said
    assert "связь OPC UA — из спецификации (в «Выборе» не выбрана)" in said and "панель не названа" in said, said
    assert _link(spec) == "opcua"


def test_a_link_changed_in_the_window_reaches_the_specification(tmp_path):
    proj = tmp_path / "proj"
    file = _pipeline(proj, _unit("PLC1", language="st", link="opcua"))
    spec = _spec(proj, CPU, PAIRS)
    d, env = str(proj), _env(tmp_path)

    # the agent writes the pick: the specification follows in the same call
    facts = {"units": [_unit("PLC1", language="st", link="modbus_tcp")]}
    (stage,) = _server([("plc_stage_update", {"project_dir": d, "facts": facts})], env)
    assert json.loads(_text(stage))["spec_link"] == {"project": "modbus_tcp"}, _text(stage)
    assert _link(spec) == "modbus_tcp"

    # the window writes the pick itself, no tool is called: the next plc_generate carries it into the specification
    _pick(file, "PLC1", link="modbus_rtu")
    (gen,) = _server([("plc_generate", {"project_dir": d})], env)
    assert not gen.get("isError"), _text(gen)
    assert _link(spec) == "modbus_rtu"
    assert "связь Modbus RTU — из «Выбора» (в спецификации была Modbus TCP, исправлено)" in _text(gen), _text(gen)
    assert json.loads((proj / "_work" / "st" / "project.json").read_text(encoding="utf-8"))["link"]["kind"] == "modbus_rtu"


def test_check_takes_the_project_and_the_cabinet_and_names_what_differs_from_the_choice(tmp_path):
    proj = tmp_path / "proj"
    file = _pipeline(proj, _unit("PLC1", language="st", link="opcua"), _unit("PLC2"))
    _spec(proj, CPU, PAIRS, "PLC1")
    d, env = str(proj), _env(tmp_path)
    gen, same = _server([("plc_generate", {"project_dir": d, "unit": "PLC1"}),
                         ("plc_check", {"project_dir": d, "unit": "PLC1"})], env)
    assert not gen.get("isError") and not same.get("isError"), _text(gen) + _text(same)
    got = json.loads(_text(same))
    assert got["summary"]["error"] == 0
    assert got["path"] == str(proj / "_work" / "st" / "PLC1")
    assert got["choice"]["language"] == {"value": "st", "from": "choice"}
    assert got["choice"]["link"] == {"value": "opcua", "from": "choice"}
    assert not [i for i in got["issues"] if i["where"] == "выбор"], "the program is what was picked"

    _pick(file, "PLC1", language="ld", link="modbus_tcp")       # picked after the program was written
    (after,) = _server([("plc_check", {"project_dir": d, "unit": "PLC1"})], env)
    differs = [i for i in json.loads(_text(after))["issues"] if i["where"] == "выбор"]
    assert {i["level"] for i in differs} == {"warning"}
    texts = [i["text"] for i in differs]
    assert any("язык LD" in t and "на ST" in t for t in texts), texts
    assert any("связь Modbus TCP" in t and "OPC UA" in t and "plc_generate" in t for t in texts), texts

    # the path alone answers as before: no word about a choice the call did not name
    (plain,) = _server([("plc_check", {"path": str(proj / "_work" / "st" / "PLC1")})], env)
    plain = json.loads(_text(plain))
    assert "choice" not in plain and "path" not in plain
    assert not [i for i in plain["issues"] if i["where"] == "выбор"]


def test_check_says_what_it_needs_when_it_cannot_find_the_program(tmp_path):
    proj = tmp_path / "proj"
    _pipeline(proj, _unit("PLC1"), _unit("PLC2"))
    d, env = str(proj), _env(tmp_path)
    nothing, no_unit, no_folder = _server([("plc_check", {}), ("plc_check", {"project_dir": d}),
                                           ("plc_check", {"project_dir": d, "unit": "PLC2"})], env)
    assert nothing["isError"] and "path" in _text(nothing) and "project_dir" in _text(nothing)
    assert no_unit["isError"] and "unit" in _text(no_unit) and "PLC1, PLC2" in _text(no_unit)
    assert no_folder["isError"] and "plc_generate" in _text(no_folder) and "PLC2" in _text(no_folder)


def test_the_build_names_a_picked_language_the_blocks_are_not_written_in(tmp_path):
    st = _st(tmp_path, CPU, ROWS)
    (st / "io_map.json").unlink()
    proj = tmp_path / "proj"
    file = _pipeline(proj, _unit("PLC1", language="ld"))
    env = _env(tmp_path)
    (r,) = _server([("plc_project_build", {"src_dir": str(st), "out_file": str(proj / "plc" / "Line-PLC1.project")})], env)
    assert r["structuredContent"]["written"] is True, _text(r)
    assert r["structuredContent"]["language"] == {"picked": "ld", "st": 1, "ld": 0, "differs": True}
    assert "язык LD" in _text(r) and "на ST" in _text(r), _text(r)

    _pick(file, "PLC1", language="st")
    (r,) = _server([("plc_project_build", {"src_dir": str(st), "out_file": str(proj / "plc" / "Line-PLC1b.project")})], env)
    assert r["structuredContent"]["language"] == {"picked": "st", "st": 1, "ld": 0, "differs": False}
    assert "язык LD" not in _text(r)


# --- the fourth group of «Выбор»: the program the panel is made in (spec OD-1, item 7) --------------------------------

EASY = {"id": "easybuilder", "available": True, "links": ["opcua", "modbus_tcp", "modbus_rtu"],
        "link_recommended": "opcua", "materials": True, "model": "cMT3072X"}
# the catalog does not say whether an ONI panel is an OPC UA client: «unknown», not «cannot»
ONI = {"id": "oni", "available": True, "links": ["modbus_tcp", "modbus_rtu"], "links_unknown": ["opcua"],
       "link_recommended": "modbus_tcp"}


def test_the_programs_of_the_panel_are_one_list_for_the_tool_and_the_window():
    js = (Path(__file__).resolve().parents[1] / "agents" / "desktop" / "lib" / "projects.js").read_text(encoding="utf-8")
    block = re.search(r"const PANEL_PROGRAMS = \{([^}]+)\};", js).group(1)
    assert dict(re.findall(r"(\w+): '([^']+)'", block)) == plcunits.PANEL_PROGRAMS
    assert tuple(plcunits.PANEL_PROGRAMS) == plcstage.PANEL_PROGRAMS
    # a program is found by the name the catalog of panels gives it: the two lists name the same programs
    assert set(plcunits.PANEL_PROGRAMS.values()) == {p["program"] for p in hwcat.panels()}


def test_plc_units_offers_two_programs_of_the_panel_and_the_pipeline_keeps_them(tmp_path):
    plan = plcunits.plan([{"id": "PLC1", "controller": CPU, "panel": "cMT3072X"}])
    panels = plan["facts"]["units"][0]["choices"]["panels"]
    assert panels == [EASY, ONI]
    assert "среда панели: EasyBuilder Pro (из материалов), ONI Visual Studio" in plcunits.text(plan)
    # the materials name no panel: both programs are offered, neither is «из материалов»
    bare = plcunits.plan([{"id": "PLC1", "controller": CPU}])["facts"]["units"][0]["choices"]["panels"]
    assert bare == [{k: v for k, v in EASY.items() if k not in ("materials", "model")}, ONI]
    # a controller plclink has no facts about: nothing is made up, the group is not offered
    assert plcunits.panel_programs("NoSuchCPU") == []

    # plc_stage_update keeps the group as plc_units wrote it …
    plcstage.update(str(tmp_path), facts={"units": plan["facts"]["units"]})
    assert plcstage.read(str(tmp_path))["facts"]["units"][0]["choices"]["panels"] == panels
    # … and drops what it does not know: a program outside the list, a second row of the same program, a link outside
    # the list, a model that is not from the materials
    kept = plcstage._choices({"panels": [
        {"id": "winstudio", "available": True, "links": ["opcua"]},
        {"id": "oni", "available": False, "why": "  причина  ", "links": ["opcua", "profinet"],
         "links_unknown": ["opcua", "modbus_rtu"], "model": "ETG-CP-070"},
        {"id": "oni", "available": True, "links": ["modbus_tcp"]}]})
    assert kept == {"panels": [{"id": "oni", "available": False, "links": ["opcua"], "why": "причина",
                                "links_unknown": ["modbus_rtu"]}]}


def test_a_program_no_panel_of_which_can_link_with_the_controller_is_unavailable(monkeypatch):
    """With the tables of today every controller has a serial line, so Modbus RTU is always left and neither program
    is grey. The rule is checked on a controller made up for the test: no Ethernet, no OPC UA, no serial line."""
    real = plclink.controller
    monkeypatch.setattr(plclink, "controller",
                        lambda model: dict(real(model), ethernet=False, opcua=False, serial=False))
    rows = plcunits.panel_programs(CPU)
    assert [(r["program"], r["available"], r["links"], r["links_unknown"]) for r in rows] == [
        ("easybuilder", False, [], []), ("oni", False, [], [])]
    why = f"ни одна панель ONI Visual Studio из каталога не умеет связь с {CPU}"
    assert rows[1]["why"] == why
    plan = plcunits.plan([{"id": "PLC1", "controller": CPU, "panel_program": "oni"}])
    assert f"PLC1: среда панели ONI Visual Studio недоступна: {why}" in plan["problems"]
    assert plan["facts"]["units"][0]["choices"]["panels"][1] == {"id": "oni", "available": False, "links": [], "why": why}


def test_a_picked_program_of_the_panel_counts_the_links_and_asks_for_the_model(tmp_path):
    row = plcunits.plan([{"id": "PLC1", "controller": CPU, "panel": "cMT3072X", "panel_program": "oni",
                          "link": "opcua"}])["units"][0]
    assert [(o["link"], o["recommended"]) for o in row["links"]] == [("modbus_tcp", True), ("modbus_rtu", False)]
    assert any("связь opcua не умеют оба устройства; можно: Modbus TCP, Modbus RTU" in p for p in row["problems"])
    assert ("выбрана среда панели ONI Visual Studio, а панель из материалов cMT3072X — EasyBuilder Pro: "
            "какая модель панели ONI Visual Studio у этого шкафа?") in row["ask"]
    # the program of the panel of the materials picked: the links are those of that model, nothing is asked
    same = plcunits.plan([{"id": "PLC1", "controller": CPU, "panel": "cMT3072X", "panel_program": "easybuilder"}])
    assert [o["link"] for o in same["units"][0]["links"]] == ["opcua", "modbus_tcp", "modbus_rtu"]
    assert not any("какая модель панели" in a for a in same["units"][0]["ask"])
    assert same["facts"]["units"][0]["panel_program"] == "easybuilder"
    # a program outside the list is refused by both writers of the facts
    with pytest.raises(plcunits.UnitError, match="panel_program"):
        plcunits.plan([{"id": "PLC1", "controller": CPU, "panel_program": "winstudio"}])
    with pytest.raises(plcstage.StageError, match="panel_program"):
        plcstage.update(str(tmp_path), facts={"units": [{"id": "PLC1", "controller": CPU, "panel_program": "winstudio"}]})


def test_the_program_picked_in_the_window_survives_the_next_plc_units(tmp_path):
    plan = plcunits.plan([{"id": "PLC1", "controller": CPU, "panel": "cMT3072X"}])
    plcstage.update(str(tmp_path), facts={"units": plan["facts"]["units"]})
    _pick(tmp_path / "pipeline.json", "PLC1", panel_program="oni", link="modbus_tcp")
    plcstage.update(str(tmp_path), facts={"units": plan["facts"]["units"]})   # the plan again, without the pick
    unit = plcstage.read(str(tmp_path))["facts"]["units"][0]
    assert (unit["panel_program"], unit["link"], unit["panel"]) == ("oni", "modbus_tcp", "cMT3072X")


def test_generate_names_the_program_of_the_panel_and_where_it_is_from(tmp_path):
    proj = tmp_path / "proj"
    file = _pipeline(proj, _unit("PLC1", language="st", link="modbus_tcp"))
    _spec(proj, CPU, PAIRS)
    d, env = str(proj), _env(tmp_path)
    (got,) = _server([("plc_generate", {"project_dir": d})], env)
    assert not got.get("isError"), _text(got)
    # nothing picked: the program is the one the panel of the facts is made in, and the answer does not repeat it
    assert got["structuredContent"]["choice"]["panel_program"] == {"value": "easybuilder", "from": "facts"}
    assert "среда панели" not in _text(got)

    _pick(file, "PLC1", panel_program="oni")
    (got,) = _server([("plc_generate", {"project_dir": d})], env)
    assert got["structuredContent"]["choice"]["panel_program"] == {"value": "oni", "from": "choice"}
    assert ("среда панели ONI Visual Studio — из «Выбора» (панель из фактов cMT3072X — EasyBuilder Pro: "
            "модель панели ONI Visual Studio не названа)") in _text(got), _text(got)
    # the model of the panel is still the one the facts name: the pick of a program does not make up a model
    assert got["structuredContent"]["choice"]["panel"] == {"value": "cMT3072X", "from": "facts", "program": "EasyBuilder Pro"}


def test_ld_choice_refuses_before_writing_spec_or_program(tmp_path):
    proj = tmp_path / 'proj'
    _pipeline(proj, _unit(language='ld', link='modbus_tcp'))
    spec = _spec(proj, CPU, PAIRS, 'PLC1')
    before = spec.read_bytes()
    out = proj / '_work' / 'st' / 'PLC1'
    (result,) = _server([('plc_generate', {'project_dir': str(proj), 'unit': 'PLC1'})], _env(tmp_path))
    assert result.get('isError') and 'только ST' in _text(result)
    assert spec.read_bytes() == before and not out.exists()


def test_no_cross_cabinet_fallback(tmp_path):
    proj = tmp_path / 'proj'
    pipe = _pipeline(proj, _unit('PLC1', language='ld', style='wrong'), _unit('PLC2'))
    data = json.loads(pipe.read_text())
    data['facts'].update(language='ld', style='global-missing', link='modbus_tcp')
    pipe.write_text(json.dumps(data))
    spec = _spec(proj, CPU, PAIRS, 'PLC2')
    (got,) = _server([('plc_generate', {'project_dir': str(proj), 'unit': 'PLC2'})], _env(tmp_path))
    assert not got.get('isError'), _text(got)
    choice = got['structuredContent']['choice']
    assert choice['language'] == {'value': 'st', 'from': 'default'}
    assert choice['style']['value'] == ''
    assert choice['link'] == {'value': 'opcua', 'from': 'spec'} and _link(spec) == 'opcua'


def test_family_hint_never_confirms_unknown_sku(tmp_path):
    model = 'TM251MESE999'
    row = plcunits.plan([_unit(controller=model)])['units'][0]
    assert row['family_hint']['family'] == 'Modicon M251'
    assert not row['program'] and not row['languages'] and not row['links']
    (got,) = _server([('plc_link', {'controller': model, 'panel': 'cMT3072X'})], _env(tmp_path))
    data = got['structuredContent']
    assert not data['sure'] and not data['link'] and not data['controller']['known']
    assert data['project_json'] is None


def test_equipment_change_replaces_confirmed_choices(tmp_path):
    proj = tmp_path / 'proj'
    old = plcunits.plan([_unit(link='opcua')])['facts']
    assert 'opcua' in old['units'][0]['choices']['links']
    _pipeline(proj, *old['units'])
    (proposal,) = _server([('plc_units', {'project_dir': str(proj), 'units': [_unit(controller='TM251MESE999')]})], _env(tmp_path))
    facts = proposal['structuredContent']['facts']
    (saved,) = _server([('plc_stage_update', {'project_dir': str(proj), 'facts': facts})], _env(tmp_path))
    assert not saved.get('isError'), _text(saved)
    row = plcstage.read(str(proj))['facts']['units'][0]
    assert row['controller'] == 'TM251MESE999'
    assert not row.get('choices', {}).get('links') and not row.get('link') and not row.get('program')
