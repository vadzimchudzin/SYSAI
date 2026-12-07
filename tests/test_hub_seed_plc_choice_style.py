"""Стиль из «Выбора», весь каталог Schneider и сохранённые стили в карточках (просьба владельца 06.12).

* plc_generate без style берёт стиль, выбранный в «Выборе» для шкафа: раньше выбор писался в проект и не доходил;
* стиль-образец (проект из библиотеки) не ломает генерацию, а говорит, по какому образцу писать;
* сохранённый стиль (plc_style_save) — карточка в «Выборе» и без библиотеки образцов;
* каталог знает M241, M251, M262 и коды устройств Machine Expert у каждого контроллера и модуля TM3.
"""
import json
import sys
from pathlib import Path

SEED = Path(__file__).resolve().parent.parent / "hub" / "seed" / "plc-kit"
sys.path.append(str(SEED))
sys.path.append(str(Path(__file__).resolve().parent))
import hwcat  # noqa: E402
import plcstyle  # noqa: E402
import plcunits  # noqa: E402
from test_hub_seed_plc_style import PROFILE, SPEC, _server  # noqa: E402


def _project(tmp_path, style):
    base = tmp_path / "proj"
    (base / "_work").mkdir(parents=True)
    unit = {"id": "u1", "title": "ШУ1", "controller": "TM241CE40R", "language": "st", "style": style}
    (base / "pipeline.json").write_text(json.dumps({"stages": {}, "facts": {"units": [unit]}}, ensure_ascii=False),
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


def test_the_style_picked_in_the_choice_reaches_the_generator(tmp_path, monkeypatch):
    monkeypatch.setenv("SYSAI_STYLES", str(tmp_path / "styles"))
    plcstyle.save(PROFILE, "Vendor", "", str(tmp_path / "styles"))
    base, spec, out = _project(tmp_path, "Vendor")
    got = _server([("plc_generate", {"project_dir": str(base), "unit": "u1",
                                     "spec_file": str(spec), "out_dir": str(out)})])[0]
    assert got["structuredContent"]["style"]["name"] == "Vendor"
    assert "взят из «Выбора»" in got["content"][0]["text"]
    assert "noria1" in (out / "Mechs.st").read_text(encoding="utf-8")


def test_a_reference_project_style_says_which_example_to_follow(tmp_path, monkeypatch):
    monkeypatch.setenv("SYSAI_STYLES", str(tmp_path / "styles"))
    base, spec, out = _project(tmp_path, "630-01-ST")
    got = _server([("plc_generate", {"project_dir": str(base), "unit": "u1",
                                     "spec_file": str(spec), "out_dir": str(out)})])[0]
    assert not got.get("isError")
    assert got["structuredContent"]["style"] == {"name": "630-01-ST", "kind": "reference", "from": "choice"}
    assert "plc_refs_show" in got["content"][0]["text"]


def test_a_saved_style_is_a_card_without_the_reference_library(tmp_path, monkeypatch):
    monkeypatch.setenv("SYSAI_STYLES", str(tmp_path / "styles"))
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
