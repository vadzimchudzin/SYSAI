"""OD-1, пункт 7: выбор шкафа из «Выбора» доходит до генератора, проверки и сборки.

Язык, связь и стиль, выбранные в окне, лежат в pipeline.json. До этой правки plc_generate читал оттуда один стиль:
связь брал из спецификации (после смены в окне она там оставалась старой), о языке молчал. plc_check принимал только
путь и о шкафе не знал. plc_project_build о выбранном языке не говорил.

* plc_generate читает язык, связь, стиль и панель своего шкафа и называет в ответе, что взято и откуда;
* связь, сменённая в окне, доходит до существующей спецификации: когда выбор записал агент (plc_stage_update) и когда
  его записало само окно (pipeline.json) — тогда её переносит следующий plc_generate;
* plc_check принимает project_dir и unit, сам находит папку программы шкафа и называет, чем программа расходится с
  выбором; вызов с одним path отвечает как раньше;
* plc_project_build называет расхождение выбранного языка и языка блоков.
"""
import json
import sys
from pathlib import Path

sys.path.append(str(Path(__file__).resolve().parent))
from test_plc_modules_reach_build import ROWS, _env, _server, _spec, _st, _text  # noqa: E402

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
    _pipeline(proj, _unit("PLC1", language="ld", link="modbus_tcp"), _unit("PLC2", language="st", link="opcua"))
    spec1 = _spec(proj, CPU, PAIRS, "PLC1")
    _spec(proj, CPU, PAIRS, "PLC2")
    d = str(proj)
    one, two = _server([("plc_generate", {"project_dir": d, "unit": "PLC1"}),
                        ("plc_generate", {"project_dir": d, "unit": "PLC2"})], _env(tmp_path))
    assert not one.get("isError") and not two.get("isError"), _text(one) + _text(two)

    choice = one["structuredContent"]["choice"]
    assert (choice["language"]["value"], choice["language"]["from"]) == ("ld", "choice")
    assert choice["link"] == {"value": "modbus_tcp", "from": "choice", "spec_was": "opcua"}
    assert choice["style"] == {"value": "", "from": ""}
    # the model of the panel comes from the materials or from the engineer's answer, not from a tile of «Выбор»
    assert choice["panel"] == {"value": "cMT3072X", "from": "facts", "program": "EasyBuilder Pro"}
    said = _text(one)
    assert "Выбор шкафа PLC1" in said and "язык LD — из «Выбора»" in said, said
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
