"""OD-1, пункт 8: свой блок вместо FB_Mech и два замечания plc_check.

До этой правки plc_generate ставил общий FB_Mech каждому виду механизма, который не назвал своего блока, — и тогда,
когда у выбранного стиля для этого вида есть свой блок. plc_check не замечал ни блока, который объявлен и нигде не
использован, ни механизмов одного вида на разных блоках.

* выбран стиль, в его карточке у вида есть свой блок, а спецификация блока не называет, называет FB_Mech или файла
  блока в папке нет — ошибка: вид, блок из карточки, номер стиля; FB_Mech не ставится;
* стиль не выбран или в карточке блока для вида нет — генератор работает как раньше и говорит: «блок общий, образца
  для вида нет»; блок карточки без вида отказа не даёт, и ответ это называет;
* plc_check называет блок, который объявлен и не использован (имя и файл); использованием считается экземпляр,
  наследование, тип элемента массива, поле структуры, вход другого блока;
* plc_check {project_dir, unit} называет механизмы одного вида на разных блоках: вид и оба блока.

Карточка стиля здесь придуманная и лежит во временной папке: настоящие собирает другая часть работы.
"""
import json
import sys
from pathlib import Path

import pytest

sys.path.append(str(Path(__file__).resolve().parent))
from test_plc_modules_reach_build import _env, _server, _text  # noqa: E402

import plcbuild  # noqa: E402  (the plc-kit seed folder is on sys.path after the import above)
import plccard  # noqa: E402
import plcgen  # noqa: E402

CPU = "TM241CE40R"
STYLE = "900-01-ST"
# An invented card: the blocks of no customer. One block has a kind guessed from its name, one has none.
CARD = {"id": STYLE, "language": "st", "controller": CPU,
        "blocks": [{"name": "Noria_class", "kind": "noria", "kind_source": "name"},
                   {"name": "Helper_class", "kind": ""}]}
BLOCK = "FUNCTION_BLOCK {name}\nVAR_INPUT\n\tspeed: BOOL;\nEND_VAR\nVAR_OUTPUT\n\trun: BOOL;\nEND_VAR\n\nrun := speed;\n"
GENERAL = "блок общий, образца для вида нет"


def _spec(noria_fb: str = "") -> dict:
    """Two norias and a conveyor. The noria names a block of its own only when the test says so."""
    noria = {"title": "Нория", "in": ["speed"], "out": ["run"], **({"fb": noria_fb} if noria_fb else {})}
    mech = lambda mid, kind, title, n: {"id": mid, "type": kind, "title": title, "src": "Э3",  # noqa: E731
                                        "in": {"speed": f"DI.I{n}"}, "out": {"run": f"DQ.Q{n}"}}
    return {"project": {"name": "Line", "controller": CPU, "panel": "cMT3072X", "link": "opcua"},
            "expected": {"mechanisms": 3, "signals": 6},
            "types": {"noria": noria, "conveyor": {"title": "Конвейер", "in": ["speed"], "out": ["run"]}},
            "mechanisms": [mech("N1", "noria", "Нория 1", 0), mech("N2", "noria", "Нория 2", 1),
                           mech("C1", "conveyor", "Конвейер 1", 2)],
            "signals": [], "routes": [{"id": "R1", "title": "Подача", "mechanisms": ["N1", "N2", "C1"]}]}


def _cards(tmp_path: Path, *cards) -> Path:
    folder = tmp_path / "cards"
    folder.mkdir(exist_ok=True)
    for card in cards:
        (folder / f"{card['id']}.json").write_text(json.dumps(card, ensure_ascii=False), encoding="utf-8")
    return folder


def _styles_env(tmp_path: Path) -> dict:
    """The styles, the cards and the library of the PC the tests run on are not the test's."""
    return {**_env(tmp_path), "SYSAI_STYLE_CARDS": str(tmp_path / "cards"), "SYSAI_STYLES": str(tmp_path / "styles"),
            "SYSAI_REFERENCES": str(tmp_path / "refs")}


def _project(tmp_path: Path, spec: dict, style: str = "") -> tuple:
    """A project of one cabinet with its specification -> (the project, the folder of its program)."""
    proj = tmp_path / "proj"
    unit = {"id": "PLC1", "title": "Шкаф PLC1", "controller": CPU, "panel": "cMT3072X", **({"style": style} if style else {})}
    (proj / "_work" / "spec").mkdir(parents=True)
    (proj / "pipeline.json").write_text(json.dumps({"stages": {}, "facts": {"units": [unit]}}, ensure_ascii=False),
                                        encoding="utf-8")
    (proj / "_work" / "spec" / "PLC1.spec.json").write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
    return proj, proj / "_work" / "st" / "PLC1"


def _block(out: Path, name: str, folder: str = "") -> Path:
    file = out / folder / f"{name}.st"
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(BLOCK.format(name=name), encoding="utf-8")
    return file


def _generate(proj: Path) -> tuple:
    return ("plc_generate", {"project_dir": str(proj), "unit": "PLC1"})


def _names(out: Path) -> list:
    return sorted(p.name for p in out.rglob("*.st")) if out.is_dir() else []


# ------------------------------------------------------------------ the generator: the block of the style, not FB_Mech
@pytest.mark.parametrize("noria_fb", ["", "FB_Mech", "fb_mech"])
def test_a_kind_the_style_has_a_block_for_is_not_written_with_the_general_block(tmp_path, noria_fb):
    """The style has a block for the noria; the specification names none, or names the general one as its own."""
    _cards(tmp_path, CARD)
    proj, out = _project(tmp_path, _spec(noria_fb), STYLE)
    (got,) = _server([_generate(proj)], _styles_env(tmp_path))
    said = _text(got)
    assert got.get("isError"), said
    assert "«noria»" in said and "Noria_class" in said and STYLE in said      # the kind, the block of the card, the style
    assert "N1" in said and "N2" in said                                       # the mechanisms it is about
    assert _names(out) == []                                                   # nothing was written, FB_Mech among it


def test_a_block_of_the_kind_that_is_not_in_the_folder_names_the_block_of_the_card(tmp_path):
    """The specification names the block of the style, but nobody laid its file into the folder of the program."""
    _cards(tmp_path, CARD)
    proj, out = _project(tmp_path, _spec("Noria_class"), STYLE)
    (got,) = _server([_generate(proj)], _styles_env(tmp_path))
    said = _text(got)
    assert got.get("isError"), said
    assert "«noria»" in said and "Noria_class" in said and STYLE in said
    assert "уберите fb" not in said        # without the block the general one would come, and the style refuses that
    assert _names(out) == []


def test_the_block_of_the_style_is_the_block_of_the_mechanism_and_the_rest_is_said_to_be_general(tmp_path):
    """The block lies in a subfolder, as in the sample project. The conveyor has no block in the card: it gets the
    general one as before, and the answer says so."""
    _cards(tmp_path, CARD)
    proj, out = _project(tmp_path, _spec("Noria_class"), STYLE)
    _block(out, "Noria_class", "Mechanisms")
    (got,) = _server([_generate(proj)], _styles_env(tmp_path))
    said = _text(got)
    assert not got.get("isError"), said
    mechs = (out / "Mechs.st").read_text(encoding="utf-8")
    assert "N1: Noria_class;" in mechs and "N2: Noria_class;" in mechs and "C1: FB_Mech;" in mechs
    rows = {r["kind"]: r for r in got["structuredContent"]["blocks"]}
    assert rows["noria"]["block"] == "Noria_class" and not rows["noria"]["general"]
    assert rows["noria"]["mechanisms"] == ["N1", "N2"] and rows["noria"]["style_blocks"] == ["Noria_class"]
    assert rows["conveyor"]["block"] == "FB_Mech" and rows["conveyor"]["general"] and rows["conveyor"]["style_blocks"] == []
    line = next(x for x in said.splitlines() if "«conveyor»" in x)
    assert GENERAL in line and STYLE in line and "C1" in line
    assert not any(GENERAL in x for x in said.splitlines() if "«noria»" in x)
    # a block of the card no kind is known for refuses nothing — and the answer says which blocks those are
    assert "Helper_class" in said and "вид не определён" in said


def test_without_a_style_the_generator_works_as_before_and_says_the_block_is_general(tmp_path):
    _cards(tmp_path, CARD)                     # the card is there, but nobody picked the style
    proj, out = _project(tmp_path, _spec())
    (got,) = _server([_generate(proj)], _styles_env(tmp_path))
    said = _text(got)
    assert not got.get("isError"), said
    assert "FB_Mech.st" in _names(out)
    assert "N1: FB_Mech;" in (out / "Mechs.st").read_text(encoding="utf-8")
    assert all(r["general"] and r["block"] == "FB_Mech" for r in got["structuredContent"]["blocks"])
    for kind in ("«noria»", "«conveyor»"):
        line = next(x for x in said.splitlines() if kind in x)
        assert GENERAL in line and "стиль не выбран" in line


def test_a_card_without_a_block_for_the_kind_refuses_nothing(tmp_path):
    """Only kinds with a mark refuse: a card whose blocks have no kind lets the general block through, with a word."""
    card = {**CARD, "blocks": [{"name": "Helper_class", "kind": ""}]}
    _cards(tmp_path, card)
    proj, out = _project(tmp_path, _spec(), STYLE)
    (got,) = _server([_generate(proj)], _styles_env(tmp_path))
    said = _text(got)
    assert not got.get("isError"), said
    assert "FB_Mech.st" in _names(out)
    assert GENERAL in said and "Helper_class" in said and "вид не определён" in said


def test_the_generator_itself_refuses_by_the_card_it_is_given(tmp_path):
    """The rule is the generator's, not the server's: plcgen.generate with a card refuses, without one it does not."""
    spec = tmp_path / "x.spec.json"
    spec.write_text(json.dumps(_spec(), ensure_ascii=False), encoding="utf-8")
    card = plccard.load(STYLE, str(_cards(tmp_path, CARD)))
    with pytest.raises(plcgen.GenError) as refused:
        plcgen.generate(str(spec), str(tmp_path / "with"), card=card)
    assert "Noria_class" in str(refused.value) and STYLE in str(refused.value)
    rep = plcgen.generate(str(spec), str(tmp_path / "without"))
    assert "FB_Mech.st" in rep["written"]
    assert [(r["kind"], r["block"], r["general"]) for r in rep["blocks"]] == [("noria", "FB_Mech", True),
                                                                             ("conveyor", "FB_Mech", True)]


# ------------------------------------------------------------------ plc_check: a block declared and not used
MAIN = "PROGRAM Main\nVAR\n\tx: BOOL;\n{vars}END_VAR\n\nx := NOT x;\n"
SPARE = "FUNCTION_BLOCK Spare_class\nVAR_INPUT\n\ta: BOOL;\nEND_VAR\nVAR_OUTPUT\n\tq: BOOL;\nEND_VAR\n\nq := a;\n"
UNUSED = "объявлен и не использован"


def _folder(tmp_path: Path, files: dict) -> Path:
    st = tmp_path / "st"
    for name, text in {"Spare_class.st": SPARE, **files}.items():
        (st / name).parent.mkdir(parents=True, exist_ok=True)
        (st / name).write_text(text, encoding="utf-8")
    (st / "project.json").write_text(json.dumps({"name": "Line", "tasks": [{"name": "MAST", "interval": "20ms", "pous": ["Main"]}]}))
    return st


def _unused(st: Path) -> list:
    return [i for i in plcbuild.load_dir(str(st)).check() if UNUSED in i["text"]]


def test_a_block_declared_and_used_nowhere_is_named_with_its_file(tmp_path):
    st = _folder(tmp_path, {"Main.st": MAIN.format(vars="")})
    (issue,) = _unused(st)
    assert issue["level"] == "warning" and issue["where"] == "Spare_class"
    assert "Spare_class" in issue["text"] and "Spare_class.st" in issue["text"]
    # through the server: the same remark, and the file is named from the folder — with its subfolder
    (st / "Mechanisms").mkdir()
    (st / "Spare_class.st").rename(st / "Mechanisms" / "Spare_class.st")
    (got,) = _server([("plc_check", {"path": str(st)})], _styles_env(tmp_path))
    found = [i for i in json.loads(_text(got))["issues"] if UNUSED in i["text"]]
    assert len(found) == 1 and "Mechanisms/Spare_class.st" in found[0]["text"]


USES = {
    "an instance": {"Main.st": MAIN.format(vars="\ts: Spare_class;\n")},
    "a block that extends it": {
        "Child_class.st": "FUNCTION_BLOCK Child_class EXTENDS Spare_class\nVAR\n\tn: INT;\nEND_VAR\n\nn := n + 1;\n",
        "Main.st": MAIN.format(vars="\tc: Child_class;\n")},
    "the element of an array": {"Main.st": MAIN.format(vars="\trow: ARRAY [0..3] OF Spare_class;\n")},
    "a field of a structure": {
        "Pack.st": "TYPE Pack :\nSTRUCT\n\tpart: Spare_class;\n\tn: INT;\nEND_STRUCT\nEND_TYPE\n",
        "Main.st": MAIN.format(vars="")},
    "an input of another block": {
        "User_class.st": "FUNCTION_BLOCK User_class\nVAR_INPUT\n\tpart: Spare_class;\nEND_VAR\nVAR\n\tn: INT;\nEND_VAR\n\nn := n + 1;\n",
        "Main.st": MAIN.format(vars="\tu: User_class;\n")},
}


@pytest.mark.parametrize("how", sorted(USES))
def test_a_block_that_is_used_gets_no_remark(tmp_path, how):
    assert _unused(_folder(tmp_path, USES[how])) == [], how


def test_a_variable_of_the_block_inside_itself_is_not_a_use(tmp_path):
    """A block that only points to itself is still used by nobody."""
    own = SPARE.replace("VAR_OUTPUT", "VAR\n\tother: POINTER TO Spare_class;\nEND_VAR\nVAR_OUTPUT")
    st = _folder(tmp_path, {"Spare_class.st": own, "Main.st": MAIN.format(vars="")})
    assert [i["where"] for i in _unused(st)] == ["Spare_class"]


# ------------------------------------------------------------------ plc_check: one kind of mechanism, two blocks
def _kinds(result: dict) -> list:
    return [i for i in json.loads(_text(result))["issues"] if "на разных блоках" in i["text"]]


def test_mechanisms_of_one_kind_on_different_blocks_are_named_by_the_specification(tmp_path):
    """The generator gives one kind one block; a program corrected by hand may not. The kind is known to the
    specification only, so the remark needs project_dir and unit."""
    proj, out = _project(tmp_path, _spec("Noria_class"))
    _block(out, "Noria_class")
    env = _styles_env(tmp_path)
    by_project = ("plc_check", {"project_dir": str(proj), "unit": "PLC1", "limit": 200})
    made, clean = _server([_generate(proj), by_project], env)
    assert not made.get("isError"), _text(made)
    assert _kinds(clean) == []                                   # as the generator wrote it: one kind, one block
    # the engineer's hand: the second noria is moved to another block
    _block(out, "Other_class")
    mechs = out / "Mechs.st"
    text = mechs.read_text(encoding="utf-8")
    assert "N2: Noria_class;" in text
    mechs.write_text(text.replace("N2: Noria_class;", "N2: Other_class;"), encoding="utf-8")
    named, by_path = _server([by_project, ("plc_check", {"path": str(out), "limit": 200})], env)
    (issue,) = _kinds(named)
    assert issue["level"] == "warning"
    assert "«noria»" in issue["text"] and "Noria_class" in issue["text"] and "Other_class" in issue["text"]
    assert "N1" in issue["text"] and "N2" in issue["text"]
    assert "conveyor" not in issue["text"]                       # one conveyor, one block: nothing to say
    assert _kinds(by_path) == []                                 # a path alone knows no kinds: as it always answered
    # an instance that does not carry the id of its mechanism is not compared — and the answer says which
    mechs.write_text(mechs.read_text(encoding="utf-8").replace("N2: Other_class;", "Second: Other_class;"), encoding="utf-8")
    (renamed,) = _server([by_project], env)
    assert _kinds(renamed) == []
    skipped = [i for i in json.loads(_text(renamed))["issues"] if "не сравнивались" in i["text"]]
    assert len(skipped) == 1 and skipped[0]["level"] == "info" and "N2" in skipped[0]["text"]
    assert "N1" not in skipped[0]["text"]
