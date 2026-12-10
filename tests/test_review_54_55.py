"""Открытые замечания ревью PR #54 (LD/CFC Machine Expert) и #55 (каталоги ОПО, hwcat, связь, Happy).

Каждый тест падает на коде до правки: `apply()` падал с NameError на существующей LD-программе, позиционный
аргумент вызова переезжал на чужой вывод, `F()` читался обратно контактом, EN/ENO, отрицание у фронта, переходы,
возвраты и отключённые сети при чтении лестницы терялись, два процессора давали ok=True, «TM3DI16 ×2» был
неизвестным модулем, cMT3072X находился как cMT3072, один TM3XTRA1 открывал 14 модулей, неизвестная поддержка
OPC UA называлась «не умеет», комментарий над сетью Happy ломал её вид, а генератор каталога затирал Schneider.
"""
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.append(str(ROOT / "hub" / "seed" / "plc-kit"))     # at the end: other seed tools have a `server` module of their own

import hwcat  # noqa: E402
import meld  # noqa: E402
import meproject  # noqa: E402
import plcbuild  # noqa: E402
import plcld  # noqa: E402
import plclink  # noqa: E402
import plcme  # noqa: E402

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "me_engine_samples.project"


# ---- #54: проект Machine Expert ---------------------------------------------------------------------------
def test_apply_updates_an_existing_ladder_program(tmp_path):
    """Было: NameError: name 'meld' is not defined — LD-программа, которая уже есть в проекте, не обновлялась."""
    p = meproject.MEProject.open(FIXTURE)
    decl = "PROGRAM Noria\nVAR\n\tA : BOOL;\n\tB : BOOL;\n\tX : BOOL;\nEND_VAR"
    p.add_ld_pou("Noria", decl, plcld.parse("A -> X"))
    src = tmp_path / "plc"
    src.mkdir()
    (src / "Noria.st").write_text(decl + "\n{LD}\nA AND NOT B -> X\n{/LD}\n", encoding="utf-8")
    rep = p.apply(plcbuild.load_dir(str(src)))
    assert "Noria" in " ".join(map(str, rep["updated"]))
    node = [n for n in p.objects() if n.name == "Noria"][0]
    rungs = meld.read(p.object(node)["Implementation"])
    assert plcld.render(rungs) == "A AND NOT B -> X"


def test_a_network_given_as_its_own_coil_gets_the_box_type():
    """Сеть без `coils` (сама — катушка): тип блока по объявлению ставится и ей, не только спискам `coils`."""
    decl = "PROGRAM P\nVAR\n\tT1 : TON;\nEND_VAR"
    nets = meproject._resolve_types([{"var": "Y", "expr": ("box", {"type": "T1", "inputs": [("var", "A")]})}], decl)
    assert nets[0]["expr"][1]["type"] == "TON"


# ---- #54: лестница текстом ----------------------------------------------------------------------------------
def _box(text):
    expr = plcld.parse(text)[0]["coils"][0]["expr"]
    assert expr[0] == "box"
    return expr[1]


def test_a_positional_argument_stays_on_its_own_pin():
    """Было: `F(A, IN2 := B)` -> `F(IN2 := A, B)` — A уезжал на вывод IN2."""
    assert plcld.render(plcld.parse("F(A, IN2 := B) -> X")) == "F(A, IN2 := B) -> X"
    assert _box("F(A, IN2 := B) -> X")["pins"] == [None, "IN2"]


def test_a_positional_argument_keeps_its_empty_pin_in_the_body():
    body, _, _ = meld.build(plcld.parse("F(A, IN2 := B) -> X"))
    expr = meld.read(body)[0]["coils"][0]["expr"]
    while expr[0] == "and":
        expr = [x for x in expr[1] if x[0] != "rail"][0]
    assert expr[1]["pins"] == ["", "IN2"]


def test_a_call_without_arguments_stays_a_call():
    """Было: `F() -> X` -> `F -> X`, а `F` читается обратно контактом."""
    text = plcld.render(plcld.parse("F() -> X"))
    assert text == "F() -> X"
    assert plcld.parse(text)[0]["coils"][0]["expr"][0] == "box"


def _box_rung(**spec):
    box = {"type": "TON", "instance": "TON_1", "instance_type": "TON", "pins": ["IN"], "pin_types": ["BOOL"],
           "inputs": [("var", "A")], **spec}
    return [{"coils": [{"var": "Y", "expr": ("box", box)}]}]


def _first_box(rungs):
    expr = rungs[0]["coils"][0]["expr"]
    while expr[0] == "and":
        expr = [x for x in expr[1] if x[0] != "rail"][0]
    return expr[1]


def test_en_and_eno_survive_a_read_and_a_rebuild():
    """Было: при чтении EN/ENO блока пропадали, после записи блок работал без условия."""
    en = meld._contact("ENABLE", id_=950, opid=951)
    body, _, _ = meld.build(_box_rung(en=en))
    spec = _first_box(meld.read(body))
    assert meld._operand_text(spec["en"]["Operand"]) == "ENABLE"
    again, _, _ = meld.build(meld.read(body))
    assert meld._operand_text(_first_box(meld.read(again))["en"]["Operand"]) == "ENABLE"
    with pytest.raises(plcld.LdUnsupported):
        plcld.render(meld.read(body))


def test_kept_en_ids_are_not_given_out_again():
    """Ревью #58: EN/ENO, сохранённые при чтении, держат свои Id — новые номера идут выше, счётчик их покрывает."""
    en = meld._contact("ENABLE", id_=950, opid=951)
    body, next_id, _ = meld.build(_box_rung(en=en))
    assert next_id > meld.last_id(body) >= 951
    rebuilt, next2, _ = meld.build(meld.read(body), start_id=1)
    assert next2 > meld.last_id(rebuilt)
    seen = []

    def walk(v):
        import mearchive as M
        if isinstance(v, M.Obj) and not v.is_null:
            for k, x in zip(v.names, v.values):
                if k == "Id" and isinstance(x, int):
                    seen.append(x)
                walk(x)
        elif isinstance(v, M.Coll):
            for x in v.items:
                walk(x)
    walk(rebuilt)
    assert len(seen) == len(set(seen))


def test_box_outputs_are_not_written_as_contacts():
    """Было: `TON_1(IN := A) AND ET_OUT -> Y` — выход блока становился контактом, блок переставал его писать."""
    with pytest.raises(plcld.LdUnsupported):
        plcld.render(_box_rung(outputs=["Q_OUT"]))


def test_output_types_and_names_survive_a_rebuild():
    body, _, _ = meld.build(_box_rung(outputs=["", "ET_OUT"], output_types=["", "TIME"],
                                      out_pins=["Q", "ET"], out_pin_types=["BOOL", "TIME"]))
    spec = _first_box(meld.read(meld.build(meld.read(body))[0]))
    assert spec["output_types"][1] == "TIME"
    assert spec["out_pins"] == ["Q", "ET"]


def test_a_negated_edge_contact_keeps_its_negation():
    """Было: `NEG | RISING` читался как обычный фронт — отрицание терялось."""
    contact = meld._contact("START", negated=True, edge=meld.RISING, id_=900, opid=901)
    body, _, _ = meld.build([{"coils": [{"var": "X", "expr": contact}]}])
    expr = meld.read(body)[0]["coils"][0]["expr"]
    while expr[0] == "and":
        expr = [x for x in expr[1] if x[0] != "rail"][0]
    assert expr[0] == "edge" and expr[2] & meld.NEG and expr[2] & meld.RISING
    rebuilt, _, _ = meld.build(meld.read(body))
    expr2 = meld.read(rebuilt)[0]["coils"][0]["expr"]
    while expr2[0] == "and":
        expr2 = [x for x in expr2[1] if x[0] != "rail"][0]
    assert expr2 == expr


@pytest.mark.parametrize("flags", ["jump", "return"])
def test_jump_and_return_are_not_written_as_coils(flags):
    """Было: переход и возврат выводились текстом как обычная катушка `-> L1`."""
    body, _, _ = meld.build([{"coils": [{"var": "L1", "flags": flags, "expr": ("var", "A")}]}])
    rungs = meld.read(body)
    assert rungs[0]["coils"][0]["flags"] == flags
    with pytest.raises(plcld.LdUnsupported):
        plcld.render(rungs)


def test_a_disabled_network_is_not_written_as_an_active_one():
    """Было: отключённая сеть (OutCommented) выводилась текстом как рабочая."""
    body, _, _ = meld.build([{"out_commented": True, "coils": [{"var": "X", "expr": ("var", "A")}]}])
    rungs = meld.read(body)
    assert rungs[0]["out_commented"] is True
    with pytest.raises(plcld.LdUnsupported):
        plcld.render(rungs)


def test_a_raw_element_inside_a_box_is_seen():
    """Элемент, которого текст не знает, на входе блока — тоже повод оставить блок как есть."""
    rung = _box_rung(inputs=[("raw", object())])
    with pytest.raises(plcld.LdUnsupported):
        plcld.render(rung)


# ---- #54: проверка имён ---------------------------------------------------------------------------------
def _ladder_project(expr_text, gvl="VAR_GLOBAL\n\tRun : BOOL;\nEND_VAR"):
    p = plcme.Project(name="T")
    p.gvls.append({"name": "GVL", "declaration": gvl})
    p.pous.append({"name": "Main", "kind": "program", "declaration": "PROGRAM Main\nVAR\n\tX : BOOL;\nEND_VAR",
                   "body": "", "language": "ld", "folder": "", "children": [], "returns": None, "extends": None,
                   "ladder": expr_text})
    return p


def test_a_dotted_name_of_a_missing_list_is_reported():
    """Было: любое имя с точкой (`MissingGVL.Run`) считалось объявленным."""
    texts = [i["text"] for i in _ladder_project("MissingGVL.Run -> X").check()]
    assert any("MissingGVL.Run" in t for t in texts)
    texts = [i["text"] for i in _ladder_project("GVL.Run -> X").check()]
    assert not any("GVL.Run" in t for t in texts)


# ---- #55: каталог оборудования ------------------------------------------------------------------------------
def test_two_processors_are_not_a_valid_configuration():
    """Было: `TM241CE40T + TM241CE40T` — ok=True и каналы второго CPU в сумме (48/32)."""
    r = hwcat.find_controller("TM241CE40T + TM241CE40T")
    assert r["ok"] is False
    assert any("процессор" in x for x in r["problems"])
    assert r["io"]["di"] == 24 and r["io"]["do"] == 16


@pytest.mark.parametrize("text", ["TM241CE40T, TM3DI16 ×2", "TM241CE40T, TM3DI16 x2", "TM241CE40T + TM3DI16*2"])
def test_a_trailing_quantity_is_a_count(text):
    """Было: «TM3DI16 ×2» попадал в неизвестные модели."""
    r = hwcat.find_controller(text)
    assert r["unknown"] == []
    assert r["io"]["di"] == 24 + 2 * 16


def test_a_model_name_ending_in_x_and_digits_is_not_split():
    """«TM3DI16X2» — не «TM3DI16» два раза: без пробела или знака × это одно (неизвестное) название."""
    assert hwcat.find_controller("TM241CE40T, TM3DI16X2")["unknown"] == ["TM3DI16X2"]


def test_the_longest_panel_name_in_the_text_wins():
    """Было: «Панель cMT3072X 7"» находилась как cMT3072 (1024x600) вместо cMT3072X (800x480)."""
    r = hwcat.find_panel('Панель Weintek cMT3072X 7"')
    assert r["panel"]["model"] == "cMT3072X"
    assert r["panel"]["resolution"] == "800x480"
    assert hwcat.find_panel('Панель cMT3072 7"')["panel"]["model"] == "cMT3072"


@pytest.mark.parametrize("one", ["TM3XTRA1", "TM3XREC1"])
def test_one_bus_module_alone_does_not_open_fourteen_slots(one):
    """Было: один TM3XTRA1 (или один TM3XREC1) поднимал предел до 14 модулей."""
    r = hwcat.find_controller(f"TM241CE40T + 8x TM3DI16 + {one}")
    assert r["ok"] is False and r["limit"] == 7
    both = hwcat.find_controller("TM241CE40T + 7x TM3DI16 + TM3XTRA1 + TM3XREC1 + TM3DI16")
    assert both["ok"] is True and both["limit"] == 14


def test_grouped_haiwell_catalog_rows_do_not_resolve_exact_variants():
    for name in ("B20M0R", "B20M0T", "B20M0R/T"):
        r = hwcat.find_controller(name)
        assert r["unknown"] == [] and r["cpu"] is None
        assert r["ambiguous"] == [name] and not r["ok"]


def test_an_unknown_module_limit_is_not_a_silent_ok():
    r = hwcat.find_controller("AB16S0R + 20×H16DI")
    assert r["ok"] is False
    assert any("уточнить" in x for x in r["problems"])


# ---- #55: связь контроллера и панели ---------------------------------------------------------------------
def test_unknown_opcua_support_is_asked_not_reported_as_missing():
    """Было: у панели ONI (`opcua: None`) вместе с вопросом «умеет ли» писалось «OPC UA не умеет»."""
    r = plclink.decide("TM241CE40T", "ETC-250-EMH-070-0000", "opc ua")
    assert any("Умеет ли" in a for a in r["ask"])
    assert not any("не умеет" in a for a in r["ask"])
    # а про того, кто точно не умеет, говорится как раньше
    r = plclink.decide("TM241C40T", "cMT3072X", "opc ua")
    assert any("не умеет: контроллер TM241C40T" in a for a in r["ask"])


# ---- #55: генератор каталога ------------------------------------------------------------------------------
def test_catalog_script_refuses_half_of_the_schneider_sources(tmp_path):
    """Было: без --tm3 / --m241 plc_schneider.json перезаписывался пустым."""
    r = subprocess.run([sys.executable, str(ROOT / "tools" / "re" / "plc_catalog.py"), "--tm3", "x.pdf",
                        "--out", str(tmp_path)], capture_output=True, text=True, cwd=ROOT)
    assert r.returncode != 0 and "--m241" in r.stderr
    assert not (tmp_path / "plc_schneider.json").exists()
