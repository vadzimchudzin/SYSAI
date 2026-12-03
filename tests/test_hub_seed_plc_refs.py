"""hub/seed/plc-kit — the reference library: the finished projects of the company taken apart into numbered examples.

The field, 03.12: the agent wrote a program without looking at how the company writes it; the engineer wants every
past project (LD and ST, Machine Expert and Haiwell) taken apart and named by number — «630-01-LD» — so the agent
finds the noria of a past object and writes the new one in the same manner. Customer projects are not in the
repository: here a project is made from the test sample with an LD block, and a Haiwell project from the builder."""
import json
import importlib.util
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SEED = ROOT / "hub" / "seed" / "plc-kit"
HW = ROOT / "hub" / "seed" / "haiwell-happy"
sys.path.append(str(SEED))
import plcld  # noqa: E402
import plcproj  # noqa: E402
import plcrefs  # noqa: E402

from test_hub_seed_plc import _server  # noqa: E402

NORIA = """FUNCTION_BLOCK Noria_class
VAR_INPUT
    START: BOOL;
    ERR: BOOL;
    RESET_ERR: BOOL;
END_VAR
VAR_OUTPUT
    RUN: BOOL;
    DA: BOOL;
END_VAR
VAR
    TON_START: TON;
END_VAR
"""
LADDER = """(* Пуск нории *)
TON_START(IN := START AND NOT ERR, PT := T#3S) -> RUN
(* Сброс ошибок *)
RESET_ERR -> (R) DA
"""


def _me_project(path: Path):
    from test_hub_seed_plc_templates import _template
    _template(path, "TM241CE40T/U", ["TM3DI16K"])       # a controller model, as the projects of the company hold
    p = plcproj.open_project(str(path))
    p.add_ld_pou("Noria_class", NORIA, plcld.parse(LADDER))
    p.add_ld_pou("Norias", "PROGRAM Norias\nVAR\n    Noria_4: Noria_class;\n    X: BOOL;\n    Y: BOOL;\nEND_VAR\n",
                 plcld.parse("Noria_4(START := X) -> Y"))
    p.add_ld_pou("Conveyors", "PROGRAM Conveyors\nVAR\n    X: BOOL;\nEND_VAR\n", plcld.parse("X -> X"))
    plcproj._save(p, str(path), overwrite=True)


def _gpc(path: Path):
    sys.path.append(str(HW))
    spec = importlib.util.spec_from_file_location("gpcprog_t", HW / "gpcprog.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    data = mod.build_project([{"name": "Нория 4", "networks": [["LD X0", "ANI X1", "OUT Y0"]]},
                              {"name": "Шибер 2", "networks": [["LD X2", "OUT Y1"]]}],
                             project="Тест", comments={"X0": "пуск нории 4", "Y0": "нория 4"})
    path.write_bytes(data)


def _sources(tmp: Path) -> Path:
    src = tmp / "references"
    (src / "ЕФБШ-630.01-ЛПЗС-Тест" / "PLC").mkdir(parents=True)
    _me_project(src / "ЕФБШ-630.01-ЛПЗС-Тест" / "PLC" / "Test.project")
    (src / "ЕФБШ-600.01 Тест").mkdir()
    _gpc(src / "ЕФБШ-600.01 Тест" / "test.gpc")
    (src / "без номера").mkdir()
    shutil.copy(ROOT / "tests" / "fixtures" / "me_engine_samples.project", src / "без номера" / "Bugry.project")
    return src


def test_every_project_becomes_numbered_examples_with_ld_as_rungs(tmp_path):
    src = _sources(tmp_path)
    got = plcrefs.build([str(src)], str(tmp_path / "lib"), numbers={"Bugry.project": "612-01"})
    ids = {p["id"]: p for p in got["projects"]}
    assert set(ids) == {"630-01-LD", "600-01-LD", "612-01-ST"} and got["skipped"] == []
    me = ids["630-01-LD"]
    noria = next(e for e in me["examples"] if e["name"] == "Noria_class")
    assert noria["id"].startswith("630-01-LD.") and noria["language"] == "LD" and noria["tags"] == ["noria"]
    assert any(e["language"] == "ST" for e in me["examples"])          # a ST block of an LD project stays ST
    text = plcrefs.show(noria["id"], str(tmp_path / "lib"))["text"]
    assert "FUNCTION_BLOCK Noria_class" in text and "(* Пуск нории *)" in text
    assert "TON_START(IN := START AND NOT ERR, PT := T#3S) -> RUN" in text
    assert "RESET_ERR -> (R) DA" in text                                 # the reset coil is not lost
    hw = ids["600-01-LD"]
    assert [e["name"] for e in hw["examples"]] == ["Нория 4", "Шибер 2"]
    assert [e["tags"] for e in hw["examples"]] == [["noria"], ["gate"]]
    hw_text = plcrefs.show("600-01-LD.01", str(tmp_path / "lib"))["text"]
    assert "LD X0" in hw_text and "пуск нории 4" in hw_text             # the address with its name
    assert ids["612-01-ST"]["numbered"] is True


def test_find_puts_the_block_named_after_the_mechanism_and_the_language_first(tmp_path):
    src = _sources(tmp_path)
    plcrefs.build([str(src)], str(tmp_path / "lib"))
    rows = plcrefs.find("нория", language="LD", library=str(tmp_path / "lib"))
    assert rows[0]["name"] == "Noria_class" and rows[0]["kind"] == "function_block"
    assert {r["project"] for r in rows} == {"630-01-LD", "600-01-LD"}
    assert plcrefs.find("сушилка", library=str(tmp_path / "lib")) == []


def test_the_server_builds_finds_and_shows(tmp_path):
    src = _sources(tmp_path)
    lib = str(tmp_path / "lib")
    r = _server([("plc_refs_build", {"sources": [str(src)], "library": lib}),
                 ("plc_refs_find", {"mechanism": "шибер", "library": lib}),
                 ("plc_refs_show", {"id": "600-01-LD.02", "library": lib}),
                 ("plc_refs_show", {"id": "999-01-LD.01", "library": lib})])
    built = r[2]["result"]
    assert not built.get("isError") and "630-01-LD" in built["content"][0]["text"]
    assert "номера объекта в пути нет" in built["content"][0]["text"]   # Bugry without a number says so
    assert "600-01-LD.02" in r[3]["result"]["content"][0]["text"]
    assert "LD X2" in r[4]["result"]["content"][0]["text"]
    assert r[5]["result"].get("isError") is True


def test_the_first_pass_offers_the_projects_of_the_same_program_as_style_cards(tmp_path):
    """The engineer: «это нужно использовать как стиль, у нас есть такое поле, и к нему карточку к каждому» — the
    field «Стиль» of the window offers a card per reference project; a Haiwell project is no style for Machine Expert."""
    import plcunits
    src = _sources(tmp_path)
    lib = str(tmp_path / "lib")
    plcrefs.build([str(src)], lib, numbers={"Bugry.project": "612-01"})
    got = plcunits.plan([{"controller": "TM241CE40R"}, {"controller": "T60S0T"}], library=lib)
    me, hw = got["facts"]["units"]
    assert [x["id"] for x in me["choices"]["styles"]] == ["630-01-LD", "612-01-ST"]
    assert me["choices"]["style_recommended"] == "630-01-LD"           # numbered, same series, more examples
    # the card is the number and the language only, no object names (просьба владельца 03.12)
    assert me["choices"]["styles"][0] == {"id": "630-01-LD", "language": "LD", "examples": me["choices"]["styles"][0]["examples"]}
    assert "ЛПЗС" not in json.dumps(got["facts"], ensure_ascii=False)
    assert [x["id"] for x in hw["choices"]["styles"]] == ["600-01-LD"]
    assert "стиль: 630-01-LD (рекомендую), 612-01-ST" in plcunits.text(got)
    bad = plcunits.plan([{"controller": "TM241CE40R", "style": "600-01-LD"}], library=lib)
    assert any("стиля 600-01-LD нет" in p for p in bad["problems"])
    # a style of one language: an LD style is not for ST and the other way round
    st = plcunits.plan([{"controller": "TM241CE40R", "language": "st"}], library=lib)
    assert [(x["id"], x["available"], x["recommended"]) for x in st["units"][0]["styles"]] == [
        ("612-01-ST", True, True), ("630-01-LD", False, False)]
    assert "630-01-LD (не для этого языка)" in plcunits.text(st)
    bad = plcunits.plan([{"controller": "TM241CE40R", "language": "st", "style": "630-01-LD"}], library=lib)
    assert any("стиль 630-01-LD на LD — для ST недоступен" in p for p in bad["problems"])
    # the chosen style leads the examples of a mechanism
    assert plcrefs.find(query="FB_Motor", library=lib, style="630-01-LD")[0]["project"] == "630-01-LD"
    assert plcrefs.find(query="FB_Motor", library=lib, style="612-01-ST")[0]["project"] == "612-01-ST"
    assert plcunits.plan([{"controller": "TM241CE40R"}], library=str(tmp_path / "нет"))["units"][0]["styles"] == []
