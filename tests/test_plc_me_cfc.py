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
    """Связи как пути элементов (`(элемент, сторона, вывод)`) — без номеров, которые выдаёт счётчик."""
    path = net["pins"]
    return sorted(path[a] for a, b in net["conns"]), sorted(path[b] for a, b in net["conns"])


def test_net_is_built_and_read_back_with_the_same_wires():
    body, next_id = mecfc.build(NET, start_id=1)
    net = mecfc.read(body)
    assert [i["k"] for i in net["items"]] == ["in", "box", "out"]
    assert _wires(net) == ([(0, "out", 0), (1, "out", 0)], [(1, "in", 0), (2, "in", 0)])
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
    assert _wires(net) == ([(0, "out", 0), (1, "out", 0)], [(1, "in", 0), (2, "in", 0)])
    counter = int(q.object(node)["UniqueIdGenerator"])
    assert counter >= max(list(net["pins"]) + [i["id"] for i in net["items"] if "id" in i])


def test_existing_cfc_can_be_rewritten():
    p = meproject.MEProject.open(FIXTURE)
    node = p.add_cfc_pou("CfcDemo", DECL, NET)
    p.set_cfc(node, {"items": [{"k": "in", "text": "M_RUN"}, {"k": "out", "text": "START_TIMER"}],
                     "conns": [((0, "out", 0), (1, "in", 0))]})
    net = mecfc.read(p.object(node)["Implementation"])
    assert [i["k"] for i in net["items"]] == ["in", "out"]
    assert _wires(net) == ([(0, "out", 0)], [(1, "in", 0)])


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
