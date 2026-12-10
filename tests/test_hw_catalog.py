"""Каталог оборудования plc-kit: панели Weintek/ONI с разрешением, контроллеры Haiwell/Schneider с пределом модулей.

Разрешение экранов проекта берётся по модели панели из ТЗ, а не вопросом инженеру; модели, которой нет («15к42»),
не угадываем — отдаём похожие. Конфигурация контроллера проверяется по пределу модулей серии.
"""
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SEED = ROOT / "hub" / "seed" / "plc-kit"
sys.path.append(str(SEED))

import hwcat  # noqa: E402

CAT = SEED / "catalog"


@pytest.mark.parametrize("name", ["panels_weintek.json", "panels_oni.json", "plc_haiwell.json", "plc_schneider.json"])
def test_every_catalog_row_says_where_it_comes_from(name):
    doc = json.loads((CAT / name).read_text(encoding="utf-8"))
    rows = doc.get("models", []) if name.startswith("panels") else doc["cpus"]
    assert rows
    if name.startswith("panels"):
        assert all(r.get("source") for r in rows)
    else:
        assert doc["source"]


def test_easybuilder_models_carry_their_screen():
    doc = json.loads((CAT / "panels_weintek.json").read_text(encoding="utf-8"))
    new = [m for m in doc["models"] if m["new_project"]]
    assert len(new) >= 60          # «Новый проект» EasyBuilder Pro 6.10
    known = [m for m in new if m.get("resolution") or m.get("resolutions") or m.get("headless")]
    assert len(known) >= len(new) - 2
    assert "template_800x480.cmtp" in doc["templates"]


@pytest.mark.parametrize("text, model, res", [
    ("cMT3072XH", "cMT3072XH", "1024x600"),
    ("МТ8071iЕ", "MT8071iE", "800x480"),             # Cyrillic look-alikes from a Russian document
    ("Панель Weintek MT8101iE 10\"", "MT8071iE", "800x480"),   # an alias of the same EasyBuilder entry
    ("ЕТG CP 070", "ETG-CP-070", "800x480"),
    ("ETC-A8TS-HSSE-P-220", "ETC-A8TS-HSSE-P-220", "1920x1080"),
    ("eMT3105", "eMT3105", "800x600"),
])
def test_a_panel_is_found_by_how_a_document_writes_it(text, model, res):
    r = hwcat.find_panel(text)
    assert r["found"] and r["panel"]["model"] == model and r["panel"]["resolution"] == res


def test_a_panel_that_does_not_exist_is_not_guessed():
    r = hwcat.find_panel('15к42 15"')
    assert not r["found"] and r["panel"] is None
    assert r["candidates"] and all(c.get("inch") == 15 for c in r["candidates"][:2])
    assert "не угадывать" in r["note"]


def test_a_headless_panel_offers_the_project_resolutions():
    r = hwcat.find_panel("cMT-SVR-100")
    assert r["found"] and "1920x1080" in r["panel"]["resolutions"]


@pytest.mark.parametrize("config, ok, limit, problem", [
    ("T60S0T + H40DI + 2×H64XDT", True, 7, None),
    ("T60S0T + 8×H16DI", False, 7, "не больше 7"),
    ("C60S0T + H16DI", False, 0, "без модулей расширения"),
    ("Т60S0Т + Н16DI", True, 7, None),                          # Cyrillic in the document
    ("TM241CE40T, 2×TM3DI16, TM3DQ16T", True, 7, None),
    ("TM241CE40T + 8×TM3DI16", False, 7, "TM3XTRA1"),
    ("TM241CE40T + 8×TM3DI16 + TM3XTRA1 + TM3XREC1", False, 7, "в каждой части"),
    ("TM241CE40T + 7×TM3DI16 + TM3XTRA1 + TM3XREC1 + TM3DI16", True, 14, None),
    ("T60S0T + TM3DI16", False, 7, "другой марки"),
    ("T60S0T + H99XX", False, 7, "нет в каталоге"),
])
def test_controller_configuration_is_checked_against_the_series_limit(config, ok, limit, problem):
    r = hwcat.find_controller(config)
    assert r["ok"] is ok and r["limit"] == limit
    if problem:
        assert any(problem in p for p in r["problems"])


def test_the_channels_of_a_configuration_add_up():
    r = hwcat.find_controller("TM241CE40T + TM3DM24R + TM3AM6")
    assert r["io"] == {"di": 24 + 16, "do": 16 + 8, "ai": 4, "ao": 2}


def test_the_knowledge_base_articles_are_the_catalog():
    """references/panels.md и controllers.md — вид каталога: собранные заново, они не меняются."""
    before = {p.name: p.read_text(encoding="utf-8") for p in (ROOT / "hub/seed/asutp-kb/references").glob("*.md")}
    subprocess.run([sys.executable, str(ROOT / "tools/re/hw_catalog_md.py")], check=True, capture_output=True)
    after = {p.name: p.read_text(encoding="utf-8") for p in (ROOT / "hub/seed/asutp-kb/references").glob("*.md")}
    assert before == after
    assert "cMT3072XH" in after["panels.md"] and "TM3XTRA1" in after["controllers.md"]


# What ONI Visual Studio 3.0.15569 says of these articles (Device/HMI/Custom/315.xml → HMI_index_new.CFG): the model
# template a project starts from, its ID in ConnectInfo and the screen size. Copied out by hand so the test does not
# need the installation; the installation itself stays out of the repository.
ONI_VS = {
    "ETG-CP-070": ("FE4070", 1005, "800x480"),
    "ETG-CP-043": ("FE4043", 1004, "480x272"),
    "ETG-CP-150": ("FE9150M", 1053, "1024x768"),
    "ETC-A8TS-HSSE-P-220": ("FE5220", 1250, "1920x1080"),
    "ETC-250-EMH-101-0000": ("F110", 2300, "800x1280"),
    "ETG-150-NPL-070-B000": ("FE6070C", 1020, "800x480"),
    "ETG-150-EMH-156-0000": ("FE6156H", 1040, "1920x1080"),
    "OEM-A8TS-HSSN-S-070": ("FE4070", 1005, "800x480"),
    "OEM-A8TS-HSSN-S-050": ("FE4070", 1005, "800x480"),
}


@pytest.mark.parametrize("article", sorted(ONI_VS))
def test_an_oni_panel_carries_the_template_it_is_made_from(article):
    """Regression: the catalog knew the ONI article but not the model ONI Visual Studio makes its project from, and
    OEM-A8TS-HSSN-S-070 had no resolution at all, so a project for it could not start."""
    row = next(r for r in json.loads((CAT / "panels_oni.json").read_text(encoding="utf-8"))["models"]
               if r["article"] == article)
    assert (row["oni_model"], row["oni_id"], row["resolution"]) == ONI_VS[article]


def test_every_oni_panel_but_the_text_panel_has_a_template_and_a_resolution():
    rows = json.loads((CAT / "panels_oni.json").read_text(encoding="utf-8"))["models"]
    missing = sorted(r["article"] for r in rows if not (r.get("oni_model") and r.get("resolution")))
    assert missing == ["TD-MP-043"]   # a text panel: ONI Visual Studio does not program it
    assert len({r["article"] for r in rows}) == len(rows)


@pytest.mark.parametrize('quantity', ['0', '129', '9' * 5000])
def test_invalid_quantity_cannot_erase_or_expand_original_bom(quantity):
    bom = f'T60S0T + {quantity}×FAKE'
    result = hwcat.compare_config(bom, {'di': 1})
    assert result['given']['config'] == bom
    assert any('Недопустимое количество' in p for p in result['notes'])
    assert result['capacity_candidate'] is None


def test_undocumented_suffix_is_not_an_alias():
    bom = 'T60S0T + H40DI-e'
    result = hwcat.compare_config(bom, {'di': 1})
    assert result['given']['unknown'] == ['H40DI-e']
    assert result['given']['config'] == bom and result['status'] == 'blocked'
    assert not hwcat.pick_modules(bom, {'di': 1})['capacity_ok']


def test_expanded_limit_is_diagnostic_and_requires_one_ordered_pair():
    cpu = 'TM241CE40T'
    valid = hwcat.find_controller(cpu + ' + 7×TM3DI16 + TM3XTRA1 + TM3XREC1 + 7×TM3DI16')
    assert valid['limit'] == 14 and valid['ok'] and not valid['approved']
    for tail in ('2×TM3XTRA1 + TM3XREC1', 'TM3XREC1 + TM3XTRA1', 'TM3XTRA1 + TM3DI16 + TM3XREC1'):
        invalid = hwcat.find_controller(f'{cpu} + {tail}')
        assert invalid['limit'] == 7 and not invalid['ok'] and not invalid['approved']
