"""CFC (схема) в `.project` Machine Expert: сборка тела из сети элементов, чтение обратно, запись в блок.

Настоящего Machine Expert здесь нет, поэтому проверяется то, что видно без него: собранная сеть разбирается
архивом обратно в те же элементы и те же провода, блок ложится в проект и читается из него, а связь на
несуществующий вывод отказывается. Модель формата снята с `CFCObject.plugin.dll` 4.3.0.0 и сверена на трёх
блоках проектов ОПО (docs/opo/MACHINE_EXPERT.md, раздел про CFC).
"""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.append(str(ROOT / "hub" / "seed" / "plc-kit"))     # at the end: other seed tools have a `server` module of their own

import mecfc  # noqa: E402
import meproject  # noqa: E402

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "me_engine_samples.project"

DECL = """PROGRAM CfcDemo
VAR
\tTON_1 : TON;
\tM_RUN : BOOL;
\tSTART_TIMER : BOOL;
END_VAR"""

# M_RUN -> TON_1.IN, TON_1.Q -> START_TIMER; у TON ещё вход PT с приписанным значением
NET = {
    "items": [
        {"k": "in", "text": "M_RUN"},
        {"k": "box", "texts": ["TON", "IN", "PT", "Q"],
         "inputs": [{"value": ""}, {"value": "T#2S"}], "outputs": [{}]},
        {"k": "out", "text": "START_TIMER"},
    ],
    "conns": [((0, "out", 0), (1, "in", 0)), ((1, "out", 0), (2, "in", 0))],
}


def _wires(net):
    """Связи как пары путей (`(элемент, сторона, вывод)` откуда → куда) — без номеров, которые выдаёт счётчик.

    Пары, а не два отдельно отсортированных списка: иначе перекрещённые провода (A→2, B→1 вместо A→1, B→2)
    давали бы тот же ответ."""
    path = net["pins"]
    return sorted((path[a], path[b]) for a, b in net["conns"])


def test_net_is_built_and_read_back_with_the_same_wires():
    body, next_id = mecfc.build(NET, start_id=1)
    net = mecfc.read(body)
    assert [i["k"] for i in net["items"]] == ["in", "box", "out"]
    assert _wires(net) == [((0, "out", 0), (1, "in", 0)), ((1, "out", 0), (2, "in", 0))]
    assert net["items"][1]["texts"] == ["TON", "IN", "PT", "Q"]
    assert net["items"][1]["inputs"][1]["value"] == "T#2S"
    assert next_id > max(list(net["pins"]) + [i["id"] for i in net["items"] if "id" in i])


def test_operand_elements_keep_their_text_and_side():
    net = mecfc.read(mecfc.build(NET)[0])
    assert [(i["k"], i.get("text")) for i in net["items"]] == [("in", "M_RUN"), ("box", None), ("out", "START_TIMER")]


def test_wire_to_a_pin_that_does_not_exist_is_refused():
    bad = {"items": NET["items"], "conns": [((0, "out", 0), (1, "in", 7))]}
    with pytest.raises(mecfc.CfcError) as exc:
        mecfc.build(bad)
    assert "вывод" in str(exc.value)


def test_names_lists_operands_and_box_texts():
    assert mecfc.names(mecfc.build(NET)[0]) == ["M_RUN", "TON", "IN", "PT", "Q", "START_TIMER"]


def test_cfc_pou_is_put_into_a_project_and_read_back():
    p = meproject.MEProject.open(FIXTURE)
    p.add_cfc_pou("CfcDemo", DECL, NET)
    q = meproject.MEProject.open(p.to_bytes())
    node = [n for n in q.objects() if n.name == "CfcDemo"][0]
    decl, impl, lang = q.text(node)
    assert lang == mecfc.T_CFC and impl is None     # тела текстом нет: оно нарисовано
    assert decl == DECL
    net = mecfc.read(q.object(node)["Implementation"])
    assert _wires(net) == [((0, "out", 0), (1, "in", 0)), ((1, "out", 0), (2, "in", 0))]
    counter = int(q.object(node)["UniqueIdGenerator"])
    assert counter >= max(list(net["pins"]) + [i["id"] for i in net["items"] if "id" in i])


def test_existing_cfc_can_be_rewritten():
    p = meproject.MEProject.open(FIXTURE)
    node = p.add_cfc_pou("CfcDemo", DECL, NET)
    p.set_cfc(node, {"items": [{"k": "in", "text": "M_RUN"}, {"k": "out", "text": "START_TIMER"}],
                     "conns": [((0, "out", 0), (1, "in", 0))]})
    net = mecfc.read(p.object(node)["Implementation"])
    assert [i["k"] for i in net["items"]] == ["in", "out"]
    assert _wires(net) == [((0, "out", 0), (1, "in", 0))]


def test_a_block_written_as_text_is_not_given_a_scheme():
    p = meproject.MEProject.open(FIXTURE)
    node = [n for n in p.objects() if n.name == "FB_Motor"][0]
    with pytest.raises(meproject.ProjectError) as exc:
        p.set_cfc(node, NET)
    assert "CFC" in str(exc.value)


def test_a_net_read_from_a_project_can_be_written_back_unchanged():
    p = meproject.MEProject.open(FIXTURE)
    node = p.add_cfc_pou("CfcDemo", DECL, NET)
    before = mecfc.read(p.object(node)["Implementation"])
    rebuilt, _ = mecfc.build(before, start_id=int(p.object(node)["UniqueIdGenerator"]) + 1)
    after = mecfc.read(rebuilt)
    assert _wires(after) == _wires(before)
    assert [i["k"] for i in after["items"]] == [i["k"] for i in before["items"]]


def test_crossed_wires_are_told_apart():
    """Два входа блока поменяли местами — `_wires` это видит (раньше сравнивал отдельно источники и приёмники)."""
    net = {"items": [{"k": "in", "text": "A"}, {"k": "in", "text": "B"},
                     {"k": "box", "texts": ["AND"], "inputs": [{}, {}], "outputs": [{}]}],
           "conns": [((0, "out", 0), (2, "in", 0)), ((1, "out", 0), (2, "in", 1))]}
    crossed = dict(net, conns=[((0, "out", 0), (2, "in", 1)), ((1, "out", 0), (2, "in", 0))])
    assert _wires(mecfc.read(mecfc.build(net)[0])) != _wires(mecfc.read(mecfc.build(crossed)[0]))


def _with_group_and_page(body, group, page):
    """Положить в каждый элемент, вывод и текст тела ту группу и ту страницу, что ставит Machine Expert."""
    import mearchive as M

    def walk(v):
        if isinstance(v, M.Obj) and not v.is_null:
            if "ElementGroupId" in v.names and v.type_guid != mecfc.T_CONN:
                v.set("ElementGroupId", group, M.F_INT)
            if "OwningPageId" in v.names:
                v["OwningPageId"] = page
            for x in v.values:
                walk(x)
        elif isinstance(v, M.Coll):
            for x in v.items:
                walk(x)
    walk(body)
    return body


def _groups_and_pages(body):
    import mearchive as M
    found = []

    def walk(v):
        if isinstance(v, M.Obj) and not v.is_null:
            if "ElementGroupId" in v.names and v.type_guid != mecfc.T_CONN:
                found.append(("group", v["ElementGroupId"]))
            if "OwningPageId" in v.names:
                found.append(("page", v["OwningPageId"]))
            for x in v.values:
                walk(x)
        elif isinstance(v, M.Coll):
            for x in v.items:
                walk(x)
    walk(body)
    return found


def test_rebuilt_net_keeps_element_groups_and_pages():
    """read → build не теряет `ElementGroupId` и `OwningPageId`: иначе схема выпадает из групп и со страниц."""
    body = _with_group_and_page(mecfc.build(NET)[0], 7, 3)
    before = _groups_and_pages(body)
    assert ("group", 7) in before and ("page", 3) in before
    rebuilt, _ = mecfc.build(mecfc.read(body), start_id=100)
    assert _groups_and_pages(rebuilt) == before


def test_wire_to_a_pin_of_a_removed_element_is_refused():
    """Провод на вывод элемента, которого больше нет, не пишется со старым номером — это ошибка."""
    net = mecfc.read(mecfc.build(NET)[0])
    net["items"] = net["items"][:2]            # START_TIMER убран, провод TON_1.Q -> START_TIMER остался
    with pytest.raises(mecfc.CfcError) as exc:
        mecfc.build(net, start_id=100)
    assert "вывод" in str(exc.value)


def test_a_wire_of_a_removed_first_element_does_not_move_to_its_neighbour():
    """Ревью #58: убран первый элемент — его провод не должен лечь на соседа, сдвинувшегося на его место."""
    net = {"items": [{"k": "in", "text": "A"}, {"k": "in", "text": "B"},
                     {"k": "out", "text": "Y"}, {"k": "out", "text": "Z"}],
           "conns": [((0, "out", 0), (2, "in", 0)), ((1, "out", 0), (3, "in", 0))]}
    read = mecfc.read(mecfc.build(net)[0])
    read["items"] = read["items"][1:]                # A убран, провод A -> Y остался
    with pytest.raises(mecfc.CfcError):
        mecfc.build(read, start_id=100)
    read["conns"] = [c for c in read["conns"] if read["pin_owner"][c[0]][0] != mecfc.read(mecfc.build(net)[0])["items"][0]["id"]]
    kept = mecfc.read(mecfc.build(read, start_id=100)[0])
    texts = [i.get("text") for i in kept["items"]]
    assert [(texts[a[0]], texts[b[0]]) for a, b in _wires(kept)] == [("B", "Z")]
