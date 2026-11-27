"""Лестница (LD) в `.project` Machine Expert: разбор текста, сборка тела, запись в проект и чтение обратно.

Настоящего Machine Expert здесь нет, поэтому проверяется то, что видно без него: рung-текст читается и пишется
обратно без потерь, собранное тело разбирается архивом обратно, объект ложится в проект и читается из него,
а `check()` называет имена, которых в проекте нет. Разбор самого формата снят с `NWLObject.plugin.dll` и сверен
на четырёх проектах ОПО (docs/opo/MACHINE_EXPERT.md, раздел про LD).
"""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.append(str(ROOT / "hub" / "seed" / "plc-kit"))     # at the end: other seed tools have a `server` module of their own

import mearchive as M  # noqa: E402
import meld  # noqa: E402
import meproject  # noqa: E402
import plcld  # noqa: E402
import plcbuild  # noqa: E402

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "me_engine_samples.project"

TEXT = """(* Пуск нории *)
BUTTON_NORIA_1 AND NOT AZ_NORIA_1 -> (S) M_NORIA_1
(* Останов *)
AZ_NORIA_1 OR TON_1.Q -> (R) M_NORIA_1
TON_1(IN := M_RUN AND NOT AZ_NORIA_1, PT := T#2S) -> START_TIMER
-> M_NORIA_1
"""


def test_ladder_text_parses_to_rungs():
    nets = plcld.parse(TEXT)
    assert [n.get("comment") for n in nets] == ["Пуск нории", "Останов", None, None]
    first = nets[0]["coils"][0]
    assert first == {"var": "M_NORIA_1", "flags": "set", "negated": False,
                     "expr": ("and", [("var", "BUTTON_NORIA_1"), ("not", "AZ_NORIA_1")])}
    assert nets[1]["coils"][0]["flags"] == "reset"
    assert nets[2]["coils"][0]["expr"]["k"] if isinstance(nets[2]["coils"][0]["expr"], dict) else True
    assert nets[2]["coils"][0]["expr"][0] == "box"
    assert nets[3]["coils"][0]["expr"] is None          # цепь без условия: катушка на шине


def test_text_round_trip_is_stable():
    nets = plcld.parse(TEXT)
    again = plcld.parse(plcld.render(nets))
    assert plcld.render(again) == plcld.render(nets)


def test_series_and_parallel_must_be_bracketed():
    with pytest.raises(plcld.LdSourceError):
        plcld.parse("A AND B OR C -> X")


def test_rung_without_arrow_is_refused():
    with pytest.raises(plcld.LdSourceError):
        plcld.parse("A AND B")


def test_build_writes_the_objects_machine_expert_writes():
    nets = plcld.parse(TEXT)
    body, next_id, next_branch = meld.build(nets, start_id=1, start_branch=1)
    assert body.type_guid == meld.T_LD
    assert body["DefaultViewMode"] == "Ld"
    assert body["ValidIds"] is True
    assert body["BranchCounter"] == next_branch == 5          # четыре шины: 1..4, счётчик смотрит за последнюю
    nets_out = body["NetworkList"]
    assert len(nets_out) == 4
    ids = []
    for net in nets_out:
        assert net["Comment"] in ("Пуск нории", "Останов", "")
        items = net["NetworkItems"]
        assert items[0].type_guid == meld.T_BRANCH          # цепь начинается на шине
        assign = [x for x in items if x.type_guid == meld.T_ASSIGN]
        assert assign, "в сети нет катушки"
        ids += [x["Id"] for x in items]
    assert len(ids) == len(set(ids)), "номера элементов повторяются"
    assert max(ids) < next_id


def test_coil_flags_follow_the_bit_set():
    nets = plcld.parse(TEXT)
    body, _, _ = meld.build(nets)
    bits = [x["Flags"]["Flags"] for net in body["NetworkList"] for x in net["NetworkItems"]
            if x.type_guid == meld.T_ASSIGN]
    assert bits == [meld.SET, meld.RESET, 0, 0]             # (S) = 2, (R) = 3, обычная = 0


def test_body_survives_the_archive():
    body, _, _ = meld.build(plcld.parse(TEXT))
    storage = M.SharedStorage()
    data = M.dump(body, storage)
    back = M.Archive.parse(data, storage).root
    assert meld.read(back) == meld.read(body)


def test_read_gives_the_same_rungs_back():
    """Текст -> объекты -> текст: ни цепь, ни катушка, ни знак не меняются."""
    text = plcld.render(plcld.parse(TEXT))
    body, _, _ = meld.build(plcld.parse(text))
    assert plcld.render(meld.read(body)) == text


def test_ld_pou_is_put_into_a_project_and_read_back():
    p = meproject.MEProject.open(FIXTURE)
    decl = "PROGRAM Noria\nVAR\n\tTON_1 : TON;\n\tM_RUN : BOOL;\nEND_VAR"
    p.add_ld_pou("Noria", decl, plcld.parse(TEXT))
    data = p.to_bytes()
    q = meproject.MEProject.open(data)
    node = [n for n in q.objects() if n.name == "Noria"][0]
    d, impl, lang = q.text(node)
    assert lang == meld.T_LD and d.startswith("PROGRAM Noria")
    assert impl is None                                # тела текстом нет: оно нарисовано
    rungs = meld.read(q.object(node)["Implementation"])
    assert [c["var"] for n in rungs for c in n["coils"]] == ["M_NORIA_1", "M_NORIA_1", "START_TIMER", "M_NORIA_1"]
    counter = int(q.object(node)["UniqueIdGenerator"])
    assert counter >= meld.last_id(q.object(node)["Implementation"])


def test_existing_ladder_can_be_rewritten():
    p = meproject.MEProject.open(FIXTURE)
    node = p.add_ld_pou("Noria", "PROGRAM Noria\nVAR\n\tA : BOOL;\nEND_VAR", plcld.parse("A -> X"))
    p.set_ld(node, plcld.parse("A AND NOT B -> X, Y"))
    rungs = meld.read(p.object(node)["Implementation"])
    assert len(rungs) == 1
    assert [c["var"] for c in rungs[0]["coils"]] == ["X", "Y"]


def test_ladder_block_in_a_folder(tmp_path):
    src = tmp_path / "plc"
    src.mkdir()
    (src / "Main.st").write_text("PROGRAM Main\nVAR\n\tM_RUN : BOOL;\nEND_VAR\n{LD}\n" + TEXT + "{/LD}\n",
                                 encoding="utf-8")
    p = plcbuild.load_dir(str(src))
    pou = p.pous[0]
    assert pou["language"] == "ld" and pou["ladder"].startswith("(* Пуск нории *)")
    out = tmp_path / "out"
    plcbuild.write_dir(p, str(out))
    text = (out / "Main.st").read_text(encoding="utf-8")
    assert "{LD}" in text and "(S) M_NORIA_1" in text
    again = plcbuild.load_dir(str(out))
    assert again.pous[0]["ladder"] == pou["ladder"]


def test_ladder_with_st_code_after_the_block_is_refused(tmp_path):
    src = tmp_path / "plc"
    src.mkdir()
    (src / "Main.st").write_text("PROGRAM Main\nVAR\n\tA : BOOL;\nEND_VAR\n{LD}\nA -> X\n{/LD}\nA := TRUE;\n",
                                 encoding="utf-8")
    with pytest.raises(Exception) as exc:
        plcbuild.load_dir(str(src))
    assert "лестница" in str(exc.value)


def test_check_names_what_the_project_does_not_have():
    import plcme
    p = plcme.Project(name="T")
    p.pous.append({"name": "Main", "kind": "program", "declaration": "PROGRAM Main\nVAR\n\tA : BOOL;\nEND_VAR",
                   "body": "", "language": "ld", "ladder": "A AND NOPE_1 -> (S) MISSING_COIL", "folder": "",
                   "children": [], "returns": None, "extends": None})
    texts = [i["text"] for i in p.check() if i["level"] in ("warning", "error")]
    assert any("NOPE_1" in t for t in texts)
    assert any("MISSING_COIL" in t for t in texts)


def test_property_is_written_with_both_accessors():
    p = meproject.MEProject.open(FIXTURE)
    fb = [n for n in p.objects() if n.name == "FB_Motor"][0]
    p.add_property(fb, "Level", "PROPERTY Level : INT", "Level := _level;", "_level := Level;")
    q = meproject.MEProject.open(p.to_bytes())
    node = [n for n in q.objects() if n.name == "Level" and n.kind == "property"][0]
    assert q.text(node)[0] == "PROPERTY Level : INT"
    sides = {a.name.lower(): q.text(a) for a in q.children(node)}
    assert set(sides) == {"get", "set"}
    assert sides["get"][1] == "Level := _level;"
    assert sides["set"][1] == "_level := Level;"
    is_get = {a.name.lower(): q.object(a)["IsGet"] for a in q.children(node)}
    assert is_get == {"get": True, "set": False}


def test_interface_is_written_at_project_level():
    p = meproject.MEProject.open(FIXTURE)
    p.add_interface("I_Run", "INTERFACE I_Run\nMETHOD Run\nEND_METHOD\nEND_INTERFACE")
    q = meproject.MEProject.open(p.to_bytes())
    node = [n for n in q.objects() if n.name == "I_Run"][0]
    assert node.kind == "interface"
    assert q.text(node)[0].startswith("INTERFACE I_Run")


def test_existing_property_is_updated_not_duplicated():
    p = meproject.MEProject.open(FIXTURE)
    before = len([n for n in p.objects() if n.name == "Speed"])
    prop = [n for n in p.objects() if n.name == "Speed" and n.kind == "property"][0]
    p.set_text(prop, "PROPERTY Speed : REAL", None)
    q = meproject.MEProject.open(p.to_bytes())
    assert len([n for n in q.objects() if n.name == "Speed"]) == before
    assert q.text([n for n in q.objects() if n.name == "Speed"][0])[0] == "PROPERTY Speed : REAL"
