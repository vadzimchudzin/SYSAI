"""Стиль из «Выбора», весь каталог Schneider и сохранённые стили в карточках (просьба владельца 06.12).

* plc_generate без style берёт стиль, выбранный в «Выборе» для шкафа: раньше выбор писался в проект и не доходил;
* стиль-образец (проект из библиотеки) не ломает генерацию, а говорит, по какому образцу писать;
* сохранённый стиль (plc_style_save) — карточка в «Выборе» и без библиотеки образцов;
* каталог знает M241, M251, M262 и коды устройств Machine Expert у каждого контроллера и модуля TM3.

OD-1, пункт 6 — то, что в этом переносе было не так:

* шкаф находится без учёта регистра: «plc1» и «PLC1» дают один стиль;
* имя стиля с опечаткой — ошибка со списком доступных, а не «проект-образец»;
* plc_refs_show по номеру проекта показывает карточку стиля, так что подсказка генератора остаётся верной;
* plc_style_save отказывает на имени, которое меню «Выбор» не принимает; сохранённый раньше такой стиль назван с
  пометкой «в меню не попадёт»;
* повреждённый pipeline.json и повреждённая библиотека образцов — ошибка с именем файла, а не «ничего не выбрано».

Карточки стиля здесь придуманные и лежат во временной папке: настоящие собирает другая часть работы.
"""
import json
import sys
from pathlib import Path

import pytest

SEED = Path(__file__).resolve().parent.parent / "hub" / "seed" / "plc-kit"
sys.path.append(str(SEED))
sys.path.append(str(Path(__file__).resolve().parent))
import hwcat  # noqa: E402
import plccard  # noqa: E402
import plcrefs  # noqa: E402
import plcstyle  # noqa: E402
import plcunits  # noqa: E402
from test_hub_seed_plc_style import FIXTURE, PROFILE, SPEC, _server  # noqa: E402

# An invented card: the blocks of no customer. One block has a kind guessed from its name, one has none.
CARD = {"id": "630-01-ST", "language": "st", "controller": "TM241CE40R", "made_by": "test",
        "blocks": [{"name": "Noria_class", "kind": "noria", "kind_source": "name", "inputs": ["speed"]},
                   {"name": "Helper_class", "kind": ""}]}


@pytest.fixture(autouse=True)
def _only_what_the_test_made(tmp_path, monkeypatch):
    """The styles, the cards and the library of the PC the tests run on are not the test's: each is a folder of its
    own, empty until the test fills it."""
    monkeypatch.setenv("SYSAI_STYLES", str(tmp_path / "styles"))
    monkeypatch.setenv("SYSAI_STYLE_CARDS", str(tmp_path / "cards"))
    monkeypatch.setenv("SYSAI_REFERENCES", str(tmp_path / "refs"))


def _cards(tmp_path, *cards):
    folder = tmp_path / "cards"
    folder.mkdir(exist_ok=True)
    for card in cards:
        (folder / f"{card['id']}.json").write_text(json.dumps(card, ensure_ascii=False), encoding="utf-8")
    return folder


def _library(tmp_path, *project_ids):
    """The index of a reference library as plc_refs_build leaves it, with one example per project and no texts."""
    lib = tmp_path / "refs" / plcrefs.LIBRARY
    lib.mkdir(parents=True, exist_ok=True)
    projects = [{"id": pid, "number": pid[:6], "name": "Тест", "file": "Test.project", "controller": "TM241CE40R",
                 "language": pid[-2:], "numbered": True,
                 "examples": [{"id": f"{pid}.01", "name": "Noria_class", "kind": "function_block", "language": pid[-2:],
                               "folder": "", "tags": ["noria"], "mentions": [], "lines": 12, "file": f"{pid}/01.txt"}]}
                for pid in project_ids]
    (lib / plcrefs.INDEX).write_text(json.dumps({"mark": "sysai-refs", "projects": projects, "skipped": []},
                                                ensure_ascii=False), encoding="utf-8")
    return lib


def _project(tmp_path, style, unit="u1"):
    base = tmp_path / "proj"
    (base / "_work").mkdir(parents=True)
    unit = {"id": unit, "title": "ШУ1", "controller": "TM241CE40R", "language": "st", "style": style}
    other = {"id": "other", "title": "ШУ2", "controller": "TM241CE40R", "language": "st"}
    (base / "pipeline.json").write_text(json.dumps({"stages": {}, "facts": {"units": [unit, other]}}, ensure_ascii=False),
                                        encoding="utf-8")
    spec = tmp_path / "project.spec.json"
    spec.write_text(json.dumps(SPEC, ensure_ascii=False), encoding="utf-8")
    out = tmp_path / "st"
    out.mkdir()
    (out / "FB_Noria_class.st").write_text(
        "FUNCTION_BLOCK FB_Noria_class\nVAR_INPUT\n\tspeed: BOOL;\nEND_VAR\nVAR_OUTPUT\n\trun: BOOL;\nEND_VAR\n\nrun := speed;\n",
        encoding="utf-8")
    (out / "FB_Noria.st").write_text((out / "FB_Noria_class.st").read_text(encoding="utf-8")
                                     .replace("FB_Noria_class", "FB_Noria"), encoding="utf-8")
    return base, spec, out


def _generate(base, spec, out, unit="u1", **more):
    return ("plc_generate", {"project_dir": str(base), "unit": unit, "spec_file": str(spec), "out_dir": str(out), **more})


def _said(result) -> str:
    return result["content"][0]["text"]


def test_the_style_picked_in_the_choice_reaches_the_generator(tmp_path):
    plcstyle.save(PROFILE, "Vendor", "", str(tmp_path / "styles"))
    base, spec, out = _project(tmp_path, "Vendor")
    got = _server([("plc_generate", {"project_dir": str(base), "unit": "u1",
                                     "spec_file": str(spec), "out_dir": str(out)})])[0]
    assert got["structuredContent"]["style"]["name"] == "Vendor"
    assert "взят из «Выбора»" in got["content"][0]["text"]
    assert "noria1" in (out / "Mechs.st").read_text(encoding="utf-8")


def test_the_cabinet_is_found_without_regard_to_case(tmp_path):
    """«plc1» and «PLC1» are one cabinet for the specification and for the window. The style of the cabinet was looked
    for by the exact case, so «plc1» wrote the program without the style and said nothing."""
    plcstyle.save(PROFILE, "Vendor", "", str(tmp_path / "styles"))
    base, spec, out = _project(tmp_path, "Vendor", unit="PLC1")
    for said in ("PLC1", "plc1"):
        got = _server([_generate(base, spec, out, unit=said)])[0]
        assert not got.get("isError"), said
        assert got["structuredContent"]["style"]["name"] == "Vendor", said
        assert "взят из «Выбора»" in _said(got), said


def test_a_misspelt_style_is_an_error_with_what_there_is(tmp_path):
    """A name that is no saved style passed for «a reference project»: the program came out without the style and the
    answer praised a project nobody has."""
    plcstyle.save(PROFILE, "Vendor", "", str(tmp_path / "styles"))
    _cards(tmp_path, CARD)
    _library(tmp_path, "612-01-LD")
    base, spec, out = _project(tmp_path, "Vendr")
    picked, named = _server([_generate(base, spec, out), _generate(base, spec, out, style="NoSuchStyle")])
    for got, name in ((picked, "Vendr"), (named, "NoSuchStyle")):
        assert got.get("isError") is True, name
        assert f"стиля «{name}» нет" in _said(got), name
        for there_is in ("Vendor", "630-01-ST", "612-01-LD"):     # a saved style, a card, a project of the library
            assert there_is in _said(got), (name, there_is)
    assert not (out / "Mechs.st").exists()                         # nothing was written past the error


def test_the_number_of_a_project_shows_its_style_card(tmp_path):
    """The generator sends the agent to plc_refs_show with the number of the project, and plc_refs_show took only the
    number of an example: the agent that obeyed got «образца нет». Now the number of a project shows its card — and
    the card needs no library on this PC."""
    _cards(tmp_path, CARD)
    base, spec, out = _project(tmp_path, "630-01-st")              # the case of the pick is not the case of the file
    made, shown = _server([_generate(base, spec, out), ("plc_refs_show", {"id": "630-01-ST"})])
    assert not made.get("isError")
    assert made["structuredContent"]["style"] == {"name": "630-01-ST", "kind": "card", "from": "choice"}
    assert "plc_refs_show {id: 630-01-ST}" in _said(made)
    assert not shown.get("isError")
    data = shown["structuredContent"]
    assert data["kind"] == "card" and data["id"] == "630-01-ST" and data["language"] == "ST"
    assert data["blocks"] == [{"name": "Noria_class", "kind": "noria", "kind_source": "name"},
                              {"name": "Helper_class", "kind": "", "kind_source": ""}]
    assert data["undetermined"] == ["Helper_class"]
    assert "| noria | `Noria_class` | по имени блока" in _said(shown)
    assert "Вид не определён (1): `Helper_class`" in _said(shown)


def test_a_project_of_the_library_without_a_card_is_still_a_style(tmp_path):
    """The menu «Выбор» offers the projects of the library of this PC; until every one of them has a card, the
    generator must not refuse what the menu offered."""
    _library(tmp_path, "612-01-ST")
    base, spec, out = _project(tmp_path, "612-01-ST")
    made, shown, example = _server([_generate(base, spec, out), ("plc_refs_show", {"id": "612-01-st"}),
                                    ("plc_refs_show", {"id": "999-01-ST.01"})])
    assert not made.get("isError")
    assert made["structuredContent"]["style"] == {"name": "612-01-ST", "kind": "reference", "from": "choice"}
    assert "plc_refs_show {id: 612-01-ST}" in _said(made) and "карточки стиля у этого проекта нет" in _said(made)
    assert not shown.get("isError")
    assert shown["structuredContent"]["kind"] == "reference"
    assert [e["id"] for e in shown["structuredContent"]["examples"]] == ["612-01-ST.01"]
    assert "Карточки стиля у него нет" in _said(shown)
    assert example.get("isError") is True and "образца 999-01-ST.01 нет" in _said(example)


def test_a_card_that_does_not_read_is_an_error_with_its_file(tmp_path):
    folder = _cards(tmp_path, CARD, {"id": "640-01-ST", "blocks": [{"name": "Gate_class", "kind": "gate"}]})
    (folder / "650-01-ST.json").write_text("{not json", encoding="utf-8")
    (folder / "Объект.json").write_text("{}", encoding="utf-8")     # not a number of a style: not a card
    assert plccard.ids() == ["630-01-ST", "640-01-ST", "650-01-ST"]
    assert plccard.find("630-01-st") == "630-01-ST" and plccard.find("630-01") == ""
    card = plccard.load("630-01-st")
    assert card["made_by"] == "test" and card["blocks"][0]["inputs"] == ["speed"]    # what is not read is carried along
    assert [b["name"] for b in plccard.blocks_for(card, "noria", "Нория")] == ["Noria_class"]
    assert [b["name"] for b in plccard.blocks_for(card, "elevator", "Нория ковшовая")] == ["Noria_class"]   # by the title
    assert plccard.blocks_for(card, "gate", "Задвижка") == []
    with pytest.raises(plccard.CardError, match="kind_source"):      # a kind nobody answers for is not taken
        plccard.load("640-01-ST")
    with pytest.raises(plccard.CardError, match="650-01-ST.json"):
        plccard.load("650-01-ST")
    with pytest.raises(plccard.CardError, match="630-01-ST, 640-01-ST, 650-01-ST"):
        plccard.load("660-01-ST")
    shown = _server([("plc_refs_show", {"id": "650-01-ST"})])[0]
    assert shown.get("isError") is True and "650-01-ST.json" in _said(shown) and "повреждена" in _said(shown)


def test_a_pipeline_that_does_not_read_is_not_nothing_picked(tmp_path):
    plcstyle.save(PROFILE, "Vendor", "", str(tmp_path / "styles"))
    base, spec, out = _project(tmp_path, "Vendor")
    for broken in ('{"facts": {"units": [', '[1, 2]'):
        (base / "pipeline.json").write_text(broken, encoding="utf-8")
        got = _server([_generate(base, spec, out)])[0]
        assert got.get("isError") is True, broken
        assert str(base / "pipeline.json") in _said(got) and "повреждён" in _said(got), broken
    assert not (out / "Mechs.st").exists()
    (base / "pipeline.json").unlink()                               # no file at all: nothing was picked, as before
    got = _server([_generate(base, spec, out)])[0]
    assert not got.get("isError") and "style" not in got["structuredContent"]


def test_a_library_that_does_not_read_is_not_an_empty_one(tmp_path):
    lib = _library(tmp_path, "612-01-ST")
    (lib / plcrefs.INDEX).write_text("{not json", encoding="utf-8")
    with pytest.raises(plcrefs.RefsError, match="повреждена"):
        plcrefs.styles("machine_expert", "TM241CE40R")
    base, spec, out = _project(tmp_path, "612-01-ST")
    got = _server([_generate(base, spec, out)])[0]
    assert got.get("isError") is True and plcrefs.INDEX in _said(got) and "повреждена" in _said(got)
    (lib / plcrefs.INDEX).unlink()                                  # never built: no styles, and that is no error
    assert plcrefs.styles("machine_expert", "TM241CE40R") == []


def test_a_name_the_menu_does_not_keep_is_refused_and_an_old_one_is_named(tmp_path):
    """plcstage and the window keep only style numbers of Latin letters, digits, «.», «-», «_». A style saved as
    «Достоево» was saved, listed — and never became a card of «Выбор»."""
    folder = tmp_path / "styles"
    refused = _server([("plc_style_save", {"path": str(FIXTURE), "name": "Достоево", "folder": str(folder)})])[0]
    assert refused.get("isError") is True
    assert "имя стиля «Достоево» не подходит" in _said(refused) and "латинские буквы, цифры" in _said(refused)
    assert not folder.exists() or not list(folder.iterdir())
    folder.mkdir(exist_ok=True)                                     # one saved before the rule
    (folder / "Достоево.json").write_text(json.dumps({"mark": plcstyle.MARK, "name": "Достоево", "note": "",
                                                      "style": PROFILE}, ensure_ascii=False), encoding="utf-8")
    plcstyle.save(PROFILE, "Vendor", "", str(folder))
    listed = _server([("plc_style_list", {"folder": str(folder)})])[0]
    assert {s["name"]: s["in_menu"] for s in listed["structuredContent"]["styles"]} == {"Vendor": True, "Достоево": False}
    lines = {name: next(x for x in _said(listed).splitlines() if x.startswith(f"- {name} ")) for name in ("Vendor", "Достоево")}
    assert "в меню «Выбор» не попадёт" in lines["Достоево"] and "не попадёт" not in lines["Vendor"]
    assert [c["id"] for c in plcunits.saved_styles("machine_expert", "TM241CE40T")] == ["Vendor"]


def test_a_saved_style_is_a_card_without_the_reference_library(tmp_path):
    plcstyle.save(PROFILE, "OPO_TM241_ST", "", str(tmp_path / "styles"))
    cards = plcunits.saved_styles("machine_expert", "TM241CE40T")
    assert [c["id"] for c in cards] == ["OPO_TM241_ST"]
    assert cards[0]["language"] == "ST" and cards[0]["same_controller"] and cards[0]["saved"]
    assert plcunits.saved_styles("haiwell", "C32S0R") == []
    assert plcunits.saved_styles("machine_expert", "TM241CE40T", ["OPO_TM241_ST"]) == []


def test_the_catalog_knows_every_schneider_controller_with_its_device_code():
    cpus = {c["model"]: c for c in hwcat._load("plc_schneider.json")["cpus"]}
    for m in ("TM241CE40T", "TM251MESE", "TM251MESC", "TM262L10MESE8T", "TM262M35MESS8T"):
        assert cpus[m]["me_device"]["id"], m
    tree = hwcat.me_device_tree("TM262L10MESE8T", ["TM3AI8G", "TM3DQ16R", "TM3TI4"])
    assert tree["controller"]["id"] == cpus["TM262L10MESE8T"]["me_device"]["id"]
    assert [m["model"] for m in tree["io_bus"]] == ["TM3AI8G", "TM3DQ16R", "TM3TI4"]
    assert all(m["id"] for m in tree["io_bus"])


LIMIT_ROWS = [c for c in hwcat._load("plc_schneider.json")["cpus"] if c.get("family") in ("M251", "M262")]


def test_the_module_limit_of_m251_and_m262_says_which_document_it_comes_from():
    """The device repository of Machine Expert gives the code of a device and says nothing of how many modules stand
    on its bus: the limit has a source of its own, and that source names the family."""
    assert sorted(c["model"] for c in LIMIT_ROWS) == [
        "TM251MESC", "TM251MESE", "TM262L01MESE8T", "TM262L10MESE8T", "TM262L20MESE8T", "TM262M05MESS8T",
        "TM262M15MESS8T", "TM262M25MESS8T", "TM262M35MESS8T"]
    for c in LIMIT_ROWS:
        assert (c["max_modules"], c["max_modules_with_bus_expansion"]) == (7, 14), c["model"]
        assert "device repository" in c["source"], c["model"]          # the code of the device: still said
        assert "DIA3ED2140109EN" in c["limit_source"] and c["family"] in c["limit_source"], c["model"]
        assert "device repository" not in c["limit_source"], c["model"]
    m262 = next(c for c in LIMIT_ROWS if c["family"] == "M262")
    assert "M262 Hardware Guide" in m262["limit_source"]
    m251 = next(c for c in LIMIT_ROWS if c["family"] == "M251")
    assert "руководство на M251 не читалось" in m251["limit_source"]


def test_the_answer_repeats_where_the_module_limit_comes_from():
    need = {"di": 40, "do": 20}
    picked, plain, checked, listed = _server([
        ("hw_modules", {"controller": "TM262L10MESE8T", **need}),
        ("hw_modules", {"controller": "TM241CE40T", **need}),
        ("hw_plc", {"config": "TM262L10MESE8T + 2×TM3DI16"}),
        ("hw_plc", {"vendor": "schneider", "limit": 200}),
    ])
    text = picked["content"][0]["text"]
    assert "Предел модулей (7)" in text and "DIA3ED2140109EN" in text and "M262 Hardware Guide" in text
    assert picked["structuredContent"]["limit_source"] == LIMIT_ROWS[-1]["limit_source"]
    # a row whose limit is the rule of the whole catalog says nothing more than it did
    assert "Предел модулей" not in plain["content"][0]["text"] and plain["structuredContent"]["limit_source"] == ""
    assert "Предел модулей — " in checked["content"][0]["text"] and "DIA3ED2140109EN" in checked["content"][0]["text"]
    rows = {r["model"]: r for r in listed["structuredContent"]["rows"]}
    assert "DIA3ED2140109EN" in rows["TM251MESE"]["limit_source"] and rows["TM241CE40T"]["limit_source"] is None


def test_the_skill_does_not_promise_that_machine_expert_puts_the_modules_in_by_itself():
    """The skill said «Machine Expert сам вставит контроллер и модули» of a catalog three modules of which have no
    device code: the agent went on with a project that had no modules."""
    body = (SEED.parent / "plc-project" / "SKILL.md").read_text(encoding="utf-8")
    assert "сам вставит" not in body and "все модули TM3 с их кодами" not in body
    assert "Состав встаёт целиком или это ошибка" in body and "дальше не иди" in body
    no_code = [m["model"] for m in hwcat._load("plc_schneider.json")["modules"] if not m.get("me_device")]
    assert no_code and all(f"`{m}`" in body for m in no_code)     # the skill names exactly what the catalog lacks


def test_the_tool_page_names_the_fields_of_a_style_card():
    """The cards are made by another part of the work: what is read here is written where its maker looks."""
    page = (SEED / "TOOL.md").read_text(encoding="utf-8")
    for field in ("`id`", "`language`", "`controller`", "`blocks[]`", "`blocks[].name`", "`blocks[].kind`",
                  "`blocks[].kind_source`"):
        assert field in page, field
    assert "catalog/styles/<номер>.json" in page
    # «Достоево» stays on the page as the name of a project; as an example of a style name it is gone: such a
    # name is refused by plc_style_save
    assert "`Достоево`" not in page and "`OPO_TM241_ST`" in page


def test_mixed_saved_style_refuses_before_any_write(tmp_path):
    plcstyle.save({**PROFILE, 'programs': [{'language': x} for x in ('ST', 'ST', 'LD')]},
                  'Mixed', '', str(tmp_path / 'styles'))
    base, spec, out = _project(tmp_path, 'Mixed')
    before = spec.read_bytes()
    files = {p.name: p.read_bytes() for p in out.iterdir()}
    got = _server([_generate(base, spec, out)])[0]
    assert got.get('isError') and 'выбран LD' in _said(got)
    assert spec.read_bytes() == before and {p.name: p.read_bytes() for p in out.iterdir()} == files


def test_card_reference_collision_requires_source(tmp_path):
    _cards(tmp_path, {**CARD, 'blocks': []})
    _library(tmp_path, CARD['id'].lower())
    base, spec, out = _project(tmp_path, CARD['id'])
    before = spec.read_bytes()
    files = {p.name: p.read_bytes() for p in out.iterdir()}
    name, args = _generate(base, spec, out)
    got = _server([(name, args)])[0]
    assert got.get('isError') and 'card:' in _said(got) and 'reference:' in _said(got)
    assert spec.read_bytes() == before and {p.name: p.read_bytes() for p in out.iterdir()} == files
    for source in ('card', 'reference'):
        got = _server([(name, {**args, 'style_source': source})])[0]
        assert not got.get('isError'), _said(got)
        assert got['structuredContent']['style']['kind'] == source


def test_named_uncatalogued_sku_is_not_generic_st(tmp_path):
    base, spec, out = _project(tmp_path, '')
    data = json.loads((base / 'pipeline.json').read_text())
    data['facts']['units'][0]['controller'] = 'NOT-IN-CATALOG'
    (base / 'pipeline.json').write_text(json.dumps(data))
    before = spec.read_bytes()
    files = {p.name: p.read_bytes() for p in out.iterdir()}
    got = _server([_generate(base, spec, out)])[0]
    assert got.get('isError') and 'NOT-IN-CATALOG' in _said(got)
    assert spec.read_bytes() == before and {p.name: p.read_bytes() for p in out.iterdir()} == files
