"""Замечания ревью PR #54 (LD/CFC Machine Expert): каждое — тихая потеря данных или ложный результат проверки.

Каждый тест падает на коде до правки: текст лестницы с мусором после катушки принимался, контакт по фронту
становился обычным, `NOT TRUE` читался как `TRUE`, пустой выход блока сдвигал следующие, флаги блока терялись,
`EN`/`ENO` не записывались, `T1, T2 : TON` давал блоку тип `T2`, недостающий `Get`/`Set` свойства не создавался,
`GVL.Run` считался необъявленным, а `TRUE_ALARM` — литералом; в CFC комментарий становился выходом, номер нового
вывода совпадал с сохранённым, рамка элемента подменялась рамкой его вывода, параметры блока пропадали.
"""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.append(str(ROOT / "hub" / "seed" / "plc-kit"))     # at the end: other seed tools have a `server` module of their own

import mearchive as M  # noqa: E402
import mecfc  # noqa: E402
import meld  # noqa: E402
import meproject  # noqa: E402
import plcbuild  # noqa: E402
import plcld  # noqa: E402
import plcme  # noqa: E402

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "me_engine_samples.project"


def _through_archive(obj):
    storage = M.SharedStorage()
    return M.Archive.parse(M.dump(obj, storage), storage).root


# ---- лестница текстом -------------------------------------------------------------------------------------
@pytest.mark.parametrize("line", ["A -> B C", "A -> B -> C", "A -> (S) B D"])
def test_anything_after_the_last_coil_is_refused_not_dropped(line):
    with pytest.raises(plcld.LdSourceError) as exc:
        plcld.parse(line)
    assert "после катушки" in str(exc.value)


def test_an_edge_contact_is_not_written_as_a_plain_one():
    nets = [{"coils": [{"var": "X", "flags": None, "negated": False, "expr": ("edge", "START", meld.RISING)}]}]
    with pytest.raises(plcld.LdUnsupported):
        plcld.render(nets)


def test_a_folder_export_keeps_a_block_the_text_cannot_say_as_drawn(tmp_path):
    p = plcme.Project(name="T")
    p.pous.append({"name": "Main", "kind": "program", "declaration": "PROGRAM Main\nVAR\n\tSTART : BOOL;\nEND_VAR",
                   "body": "", "language": "ld", "folder": "", "children": [], "returns": None, "extends": None,
                   "ladder": [{"coils": [{"var": "X", "flags": None, "negated": False,
                                          "expr": ("edge", "START", meld.RISING)}]}]})
    plcbuild.write_dir(p, str(tmp_path))
    text = (tmp_path / "Main.st").read_text(encoding="utf-8")
    assert "{LD}" not in text and "START" not in text.split("END_VAR", 1)[1].split("//", 1)[0]


# ---- тело LD ------------------------------------------------------------------------------------------------
def test_a_negated_literal_keeps_its_value():
    for literal, value in (("TRUE", False), ("FALSE", True)):
        contact = meld._contact(literal, negated=True, id_=900, opid=901)
        body, _, _ = meld.build([{"coils": [{"var": "X", "expr": contact}]}])
        assert meld.read(body)[0]["coils"][0]["expr"] == ("const", value)


def _box_rung(**spec):
    box = {"type": "TON", "instance": "TON_1", "instance_type": "TON", "pins": ["IN"], "pin_types": ["BOOL"],
           "inputs": [("var", "A")], **spec}
    return [{"coils": [{"var": "Y", "expr": ("box", box)}]}]


def _first_box(rungs):
    expr = rungs[0]["coils"][0]["expr"]
    while expr[0] == "and":          # the rung hangs the box on the rail through an AND
        expr = [x for x in expr[1] if x[0] != "rail"][0]
    assert expr[0] == "box"
    return expr[1]


def test_an_unconnected_output_keeps_its_slot():
    body, _, _ = meld.build(_box_rung(outputs=["", "ET_OUT"]))
    spec = _first_box(meld.read(body))
    assert spec["outputs"] == ["", "ET_OUT"]
    again, _, _ = meld.build(meld.read(body))
    assert _first_box(meld.read(again))["outputs"] == ["", "ET_OUT"]


def test_box_flags_survive_a_read_and_a_rebuild():
    body, _, _ = meld.build(_box_rung(bits=meld.NEG))
    assert _first_box(meld.read(body))["bits"] == meld.NEG
    again, _, _ = meld.build(meld.read(body))
    assert _first_box(meld.read(again))["bits"] == meld.NEG


def test_a_box_whose_text_would_lose_a_flag_or_an_output_slot_is_not_rendered():
    for rung in (_box_rung(bits=meld.NEG), _box_rung(outputs=["", "ET_OUT"])):
        with pytest.raises(plcld.LdUnsupported):
            plcld.render(rung)


def test_a_box_with_en_and_eno_is_written():
    en = meld._contact("ENABLE", id_=950, opid=951)
    box = meld._box("TON", id_=960, opid=961, instance="TON_1", en=en, eno=None)
    back = _through_archive(box)
    assert meld._operand_text(back["EN"]["Operand"]) == "ENABLE"


def test_every_name_of_a_shared_declaration_gets_the_type():
    decl = "PROGRAM P\nVAR\n\tT1, T2 : TON;\n\tX AT %IX0.0 : BOOL;\nEND_VAR"
    nets = [{"coils": [{"var": "Y", "expr": ("box", {"type": "T2", "instance": "T2", "pins": ["IN"],
                                                     "inputs": [("var", "X")]})}]}]
    spec = meproject._resolve_types(nets, decl)[0]["coils"][0]["expr"][1]
    assert (spec["type"], spec["instance"], spec["instance_type"]) == ("TON", "T2", "TON")


# ---- свойства ------------------------------------------------------------------------------------------------
def test_a_property_side_missing_in_the_project_is_created_from_the_source():
    p = meproject.MEProject.open(FIXTURE)
    fb = [n for n in p.objects() if n.name == "FB_Motor"][0]
    speed = [n for n in p.children(fb) if n.name == "Speed"][0]
    p.remove([a for a in p.children(speed) if a.name == "Get"][0])
    decl, body, _ = p.text(fb)
    src = plcme.Project(name="T")
    src.pous.append({"name": "FB_Motor", "kind": "function_block", "declaration": decl, "body": body or "",
                     "language": "st", "folder": "", "returns": None, "extends": None,
                     "children": [{"name": "Speed", "part": "property", "declaration": p.text(speed)[0],
                                   "get_body": "Speed := _speed;", "set_body": None}]})
    p.apply(src)
    q = meproject.MEProject.open(p.to_bytes())
    fb = [n for n in q.objects() if n.name == "FB_Motor"][0]
    speed = [n for n in q.children(fb) if n.name == "Speed"][0]
    sides = {a.name: q.text(a)[1] for a in q.children(speed)}
    assert sides.get("Get") == "Speed := _speed;"
    assert "Set" in sides


# ---- проверка лестницы ---------------------------------------------------------------------------------------
def _checked(ladder, gvl="VAR_GLOBAL\n\tRun : BOOL;\nEND_VAR"):
    p = plcme.Project(name="T")
    p.gvls.append({"name": "GVL", "declaration": gvl, "folder": ""})
    p.pous.append({"name": "Main", "kind": "program", "declaration": "PROGRAM Main\nVAR\n\tA : BOOL;\nEND_VAR",
                   "body": "", "language": "ld", "ladder": ladder, "folder": "", "children": [],
                   "returns": None, "extends": None})
    return [i["text"] for i in p.check() if i["level"] in ("warning", "error") and i["where"] == "Main"]


def test_a_qualified_coil_of_a_global_list_is_known():
    assert not any("GVL.Run" in t for t in _checked("A -> GVL.Run"))
    assert any("GVL.Nope" in t for t in _checked("A -> GVL.Nope"))


def test_names_that_only_start_like_a_literal_are_checked():
    texts = _checked("A AND TRUE_ALARM AND FALSE_START AND TRUE -> GVL.Run")
    assert any("TRUE_ALARM" in t for t in texts) and any("FALSE_START" in t for t in texts)
    assert not any(t.startswith("TRUE:") for t in texts)


# ---- CFC -----------------------------------------------------------------------------------------------------
NET = {
    "items": [
        {"k": "in", "text": "M_RUN", "bounds": "10, 20, 0, 0"},
        {"k": "box", "texts": [{"text": "TON", "bounds": "40, 20, 0, 0", "modifiable": False}, "IN", "PT", "Q"],
         "inputs": [{"value": ""}, {"value": "T#2S"}], "outputs": [{}],
         "parameters": mecfc._inner([mecfc._text("P1", id_=500)])},
        {"k": "out", "text": "START_TIMER", "bounds": "90, 20, 0, 0"},
    ],
    "conns": [((0, "out", 0), (1, "in", 0)), ((1, "out", 0), (2, "in", 0))],
}


def _comment(text, id_):
    return M.Obj(mecfc.T_COMMENT, [("Text", M.F_STRING, None, text), ("Id", M.F_UINT, None, id_)])


def test_a_comment_stays_a_comment():
    net = dict(NET, items=NET["items"] + [{"k": "raw", "obj": _comment("Пуск", 700)}])
    read = mecfc.read(mecfc.build(net, start_id=1)[0])
    rebuilt = mecfc.read(mecfc.build(read, start_id=1)[0])
    assert [(i["k"], i.get("text")) for i in rebuilt["items"]][-1] == ("comment", "Пуск")


def test_a_new_comment_is_refused_rather_than_written_as_an_output():
    with pytest.raises(mecfc.CfcError):
        mecfc.build({"items": [{"k": "comment", "text": "x"}], "conns": []})


def test_rebuilding_a_read_net_never_reuses_an_id():
    read = mecfc.read(mecfc.build(NET, start_id=1)[0])
    read["items"].append({"k": "in", "text": "EXTRA"})
    body, _ = mecfc.build(read, start_id=1)
    ids = []

    def walk(v):
        if isinstance(v, M.Obj) and not v.is_null:
            ids.extend(x for k, x in zip(v.names, v.values) if k == "Id")
            for x in v.values:
                walk(x)
        elif isinstance(v, M.Coll):
            for x in v.items:
                walk(x)
    walk(body)
    assert len(ids) == len(set(ids))


def test_element_and_text_placement_and_box_parameters_survive_a_round_trip():
    read = mecfc.read(mecfc.build(NET)[0])
    again = mecfc.read(mecfc.build(read)[0])
    for net in (read, again):
        assert [i["bounds"] for i in net["items"]] == ["10, 20, 0, 0", "0, 0, 0, 0", "90, 20, 0, 0"]
        box = net["items"][1]
        assert box["texts"] == ["TON", "IN", "PT", "Q"]
        assert box["text_meta"][0] == {"bounds": "40, 20, 0, 0", "modifiable": False, "group": None}
        params = box["parameters"]["InnerList"]
        assert [t["Text"] for t in params] == ["P1"]
