"""Haiwell: весь каталог через запись `.gpc`.

Для каждой модели каталога (`plc-kit/catalog/plc_haiwell.json`: процессоры и модули) экспорт либо даёт проект,
который собственное чтение инструмента читает обратно без потерь, либо останавливается одной ошибкой, называющей
модель и недостающие данные, — и ничего не пишет. Списки моделей без поддержки названы здесь поимённо: новая
заготовка или блок настроек меняют список в тесте, а не молча.

Открытие в Haiwell Happy здесь не проверяется: «читается обратно» — это чтение самим инструментом.
"""
import importlib.util
import json
import struct
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
KIT = ROOT / "hub" / "seed" / "haiwell-happy"
CATALOG = json.loads((ROOT / "hub" / "seed" / "plc-kit" / "catalog" / "plc_haiwell.json").read_text(encoding="utf-8"))
CPUS = [c["model"] for c in CATALOG["cpus"]]
MODULES = [m["model"] for m in CATALOG["modules"]]
DO_OF = {c["model"]: c["do"] for c in CATALOG["cpus"]}


def _load(name, path):
    """Загрузить модуль по пути, не трогая sys.path: в соседних seed-папках тоже есть `server.py`."""
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


hawell = _load("hawell_catalog_under_test", KIT / "hawell.py")
gpchw = sys.modules["haiwell_happy_gpchw"]
gpcprog = sys.modules["haiwell_happy_gpcprog"]

# Процессоры без секции конфигурации: Happy на стенде не сохранял на них проект, а строка справочника ни с одним
# снятым процессором не совпадает (AB — порт CAN, AL — LoRa, B/D/KT — свои серии).
CPUS_NOT_WRITTEN = {"AB16S0R", "AB16S0T", "AL16S0R", "AL16S0T", "KT30M0R", "B16S0R/T", "B30M0R/T", "B38M0R/T",
                    "D16S0R/T"}
# Модули без блока настроек: нет проекта Happy, в котором такой модуль стоит.
MODULES_NOT_WRITTEN = {
    "S04AO024N", "S08AI024N", "S08AO", "S08XA024N", "A04AI", "A04AO", "A04XA", "A08AI", "A08AO", "A08XA",
    "LR04AI", "LR04AO", "LR04XA",                                                               # аналоговые
    "S04TC024N", "S08TC024N", "S08RC024N", "A04TC", "A08TC", "A04RC", "A04DT", "H04DT", "H32DT", "LR04DT",
    "LR04TC", "LR04RC",                                                                         # температурные
    "H02PW", "H01WG", "H02WG", "H01DL", "A01WG", "A02WG", "H01GF",                              # специальные
    "A02RS", "H01ZB", "S01RS", "A01RS"}                                                         # связи
CARRIER = "T60S0T"                 # процессор, за которым в тестах стоит проверяемый модуль
OUTPUTS = "A08DOR"                 # выходной модуль для процессора без своих выходов (A8)
REFUSED = "контроллер нельзя записать в проект .gpc — проект не собран"


def _controller(model: str) -> str:
    """Состав контроллера, в котором стоит модель каталога. Совместимость модулей с процессором запись не
    проверяет — здесь важно только, что модель попадает в конфигурацию."""
    if model in DO_OF:
        return model if DO_OF[model] else f"{model} + {OUTPUTS}"
    return f"{CARRIER} + {model}"


def _spec(controller: str) -> dict:
    return {"project": {"name": "Каталог", "controller": controller},
            "types": {"noria": {"title": "Нория", "faults": ["belt"]}},
            "mechanisms": [{"id": "N1", "type": "noria", "title": "Нория 1",
                            "in": {"start": "", "stop": "", "belt": ""}, "out": {"run": ""}}],
            "signals": []}


def _spec_file(tmp_path: Path, controller: str) -> Path:
    path = tmp_path / "project.spec.json"
    path.write_text(json.dumps(_spec(controller), ensure_ascii=False), encoding="utf-8")
    return path


def _hardware(mods: list) -> list:
    return [(m["name"], m["di"], m["first_x"], m["do"], m["first_y"], m["ai"], m["first_ai"], m["aq"],
             m["first_aq"]) for m in mods]


def _server(calls):
    lines = [json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})]
    for i, (name, args) in enumerate(calls, start=2):
        lines.append(json.dumps({"jsonrpc": "2.0", "id": i, "method": "tools/call",
                                 "params": {"name": name, "arguments": args}}))
    out = subprocess.run([sys.executable, str(KIT / "server.py")], input="\n".join(lines) + "\n",
                         capture_output=True, text=True, encoding="utf-8", timeout=120)
    return [json.loads(line) for line in out.stdout.splitlines() if line.strip()][1:]


# --------------------------------------------------------------------------------------- каталог и таблица записи
def test_the_catalog_and_the_table_of_the_writer_name_the_same_models():
    rows = CATALOG["cpus"] + CATALOG["modules"]
    assert (len(CPUS), len(MODULES)) == (104, 74)
    assert {r["happy_code"] for r in rows} == set(gpchw.MODULES)
    for r in rows:
        name, di, do, ai, ao, _, kind = gpchw.MODULES[r["happy_code"]][:7]
        assert (name, di, do, ai, ao, gpchw.KINDS[kind]) == (r["model"], r["di"], r["do"], r["ai"], r["ao"],
                                                               r["kind"])
        assert [m["name"] for m in gpchw.find_models(r["model"])] == [r["model"]], "модель не находится по имени"


def test_the_models_that_are_not_written_are_exactly_the_named_ones():
    cpus = {m for m in CPUS if gpchw.unsupported(gpchw.plan(gpchw.find_models(m)))}
    mods = {m for m in MODULES if gpchw.unsupported(gpchw.plan(gpchw.find_models(f"{CARRIER} + {m}")))}
    assert cpus == CPUS_NOT_WRITTEN
    assert mods == MODULES_NOT_WRITTEN


# -------------------------------------------------------------------------- экспорт из спецификации: весь каталог
@pytest.mark.parametrize("model", CPUS + MODULES)
def test_the_export_of_every_model_reads_back_whole_or_stops_with_one_error(model, tmp_path):
    controller = _controller(model)
    spec_file = _spec_file(tmp_path, controller)
    if model in CPUS_NOT_WRITTEN | MODULES_NOT_WRITTEN:
        with pytest.raises(hawell.HawellError) as err:
            hawell.export(spec_file, tmp_path)
        said = str(err.value)
        assert said.startswith(REFUSED) and said.count(REFUSED) == 1
        assert model in said and "программа не укладывается" not in said
        assert not (tmp_path / "hawell").exists(), "отказ не должен оставлять папку экспорта"
        return
    prog = hawell.build(_spec(controller))
    out = hawell.export(spec_file, tmp_path)
    assert out["ok"] is True
    read = hawell.read_export(tmp_path)
    assert read["gpc"]["matches_il"] is True and read["unknown_instructions"] == []
    back = gpcprog.read(Path(read["gpc"]["file"]).read_bytes())
    assert back["complete"] is True and back["project"] == "Каталог"
    assert _hardware(back["modules"]) == _hardware(prog["modules"])
    assert model in [m["name"] for m in back["modules"]]
    assert back["comments"] == {r["address"]: r["comment"] or r["id"] for r in prog["io"] if r.get("address")}
    assert sum(len(b["networks"]) for b in back["blocks"]) == len(prog["rungs"])


# ------------------------------------------------------------------------------ запись из сетей: тот же каталог
BLOCKS = [{"name": "Пуск", "networks": [["LD X0", "OR M0", "OUT M0"]], "network_comments": {1: "Самоподхват"}}]
COMMENTS = {"X0": "Пуск", "M0": "Работа"}


@pytest.mark.parametrize("model", CPUS + MODULES)
def test_write_of_every_model_reads_back_whole_or_leaves_no_file(model, tmp_path):
    controller, path = _controller(model), tmp_path / "p.gpc"
    if model in CPUS_NOT_WRITTEN | MODULES_NOT_WRITTEN:
        with pytest.raises(hawell.HawellError, match=REFUSED):
            hawell.write(path, blocks=BLOCKS, project="Каталог", comments=COMMENTS, controller=controller)
        assert not path.exists()
        return
    out = hawell.write(path, blocks=BLOCKS, project="Каталог", comments=COMMENTS, controller=controller)
    assert out["read_back_matches"] is True
    back = gpcprog.read(path.read_bytes())
    assert back["complete"] is True and back["project"] == "Каталог" and back["comments"] == COMMENTS
    assert [(b["name"], b["networks"], b["network_comments"]) for b in back["blocks"]] == [
        (b["name"], b["networks"], b["network_comments"]) for b in BLOCKS]
    assert _hardware(back["modules"]) == _hardware(gpchw.plan(gpchw.find_models(controller)))


# ------------------------------------------------------------------------------------------------ отказ по сути
def test_one_error_names_every_model_once_and_what_is_missing(tmp_path):
    path = tmp_path / "p.gpc"
    with pytest.raises(hawell.HawellError) as err:
        hawell.write(path, blocks=BLOCKS, controller="KT30M0R + S04TC024N + H01ZB + S04TC024N")
    said = str(err.value)
    assert said.count("процессор KT30M0R: нет его секции конфигурации") == 1
    assert said.count("модуль S04TC024N (температурный): неизвестен его блок настроек") == 1
    assert said.count("модуль H01ZB (связи): неизвестен его блок настроек") == 1
    assert "S04AI024N, S04RC024N, S04XA024N" in said, "какие блоки настроек известны"
    assert not path.exists()


def test_a_refusal_for_the_processor_does_not_talk_about_module_blocks():
    with pytest.raises(gpchw.HardwareError) as err:
        gpchw.build_s1(gpchw.plan(gpchw.find_models("AB16S0R + A16DI")))
    assert "AB16S0R" in str(err.value) and "Блоки настроек известны" not in str(err.value)


def test_a_named_processor_is_never_replaced_by_the_template_one():
    """Раньше процессор без заготовки молча давал проект под шаблон AC10S0R."""
    for cpu in sorted(CPUS_NOT_WRITTEN):
        plan = gpchw.plan(gpchw.find_models(cpu))
        assert gpchw.cpu_base(cpu) is None
        with pytest.raises(gpchw.HardwareError, match="нет его секции конфигурации"):
            gpchw.build_s1(plan)
    assert gpchw.build_s1([]) is None, "контроллер не назван — остаётся шаблон"


def test_a_second_processor_in_the_line_is_refused():
    with pytest.raises(hawell.HawellError, match="процессор AT16S0T стоит не первым"):
        hawell.write(Path("unused.gpc"), blocks=BLOCKS, controller="T60S0T + AT16S0T")


def test_the_program_and_the_models_say_it_before_the_export():
    notes = hawell.build(_spec("AN16S0T + S04TC024N"))["notes"]
    assert any("hawell_export остановится" in n and "S04TC024N" in n for n in notes)
    said = hawell.models("ПЛК KT30M0R, модуль S04TC024N")
    assert said["controller_model_in_project"] is False and said["hardware_from"] is None
    assert [w.split(":")[0] for w in said["unsupported"]] == ["процессор KT30M0R", "модуль S04TC024N (температурный)"]
    assert "проект .gpc под этот состав не запишется" in said["note"]
    fine = hawell.models("T60S0T + H40DI")
    assert fine["controller_model_in_project"] is True and fine["unsupported"] == [] and fine["hardware_from"] is None


def test_the_server_answers_a_refusal_as_an_error_and_writes_nothing(tmp_path):
    spec_file = _spec_file(tmp_path, "B30M0R/T")
    export, write = _server([
        ("hawell_export", {"spec_file": str(spec_file), "out_dir": str(tmp_path)}),
        ("hawell_write", {"path": str(tmp_path / "p.gpc"), "networks": [["LD X0", "OUT Y0"]],
                          "controller": "T60S0T + H01ZB"})])
    for answer, model in ((export, "B30M0R/T"), (write, "H01ZB")):
        assert answer["result"]["isError"] is True
        text = answer["result"]["content"][0]["text"]
        assert text.startswith(REFUSED) and model in text
    assert sorted(p.name for p in tmp_path.iterdir()) == ["project.spec.json"]


# ------------------------------------------------------------------ процессор, записанный по секции другого
def _list_at(s1: bytes) -> int:
    """Где в секции стоит число модулей: первое место, с которого чтение инструмента видит список записей."""
    return next(p for p in range(20, min(len(s1), 120)) if gpchw._records(s1, p))


def _but_the_code(s1: bytes) -> bytes:
    p = _list_at(s1)
    return s1[:p + 1] + s1[p + 2:]


def _row(name: str) -> tuple:
    """Строка справочника Happy без названия модели."""
    return next(t[1:] for t in gpchw.MODULES.values() if t[0] == name)


def test_captured_processors_with_the_same_row_have_the_same_section_but_the_code():
    """На чём стоит правило CPU_TWINS: среди снятых с Happy заготовок процессоры с одинаковой строкой справочника
    (всё, кроме названия) отличаются в секции только байтом кода."""
    groups = {}
    for name in CPUS:
        if gpchw.cpu_s1(name) is not None:
            groups.setdefault(_row(name), []).append(name)
    pairs = [g for g in groups.values() if len(g) > 1]
    assert len(pairs) == 8
    for names in pairs:
        assert len({_but_the_code(gpchw.cpu_s1(n)) for n in names}) == 1, names


def test_a_twin_is_given_only_to_a_processor_with_the_same_row():
    for cpu, twin in gpchw.CPU_TWINS.items():
        assert gpchw.cpu_s1(cpu) is None and gpchw.cpu_s1(twin) is not None
        assert _row(cpu) == _row(twin), f"{cpu} и {twin} описаны в справочнике по-разному"
    assert set(gpchw.CPU_TWINS) == {"AN16S0T"}


def test_a_twin_project_carries_its_own_code_and_says_where_the_section_is_from(tmp_path):
    plan = gpchw.plan(gpchw.find_models("AN16S0T"))
    s1, src = gpchw.build_s1(plan), gpchw.cpu_s1("AH16S0T")
    assert _but_the_code(s1) == _but_the_code(src) and len(s1) == len(src)
    assert [m["name"] for m in gpchw.modules(s1)] == ["AN16S0T"]
    assert gpchw.cpu_twin("AN16S0T") == "AH16S0T" and gpchw.cpu_twin("AH16S0T") is None
    said = hawell.models("AN16S0T + A16DI")
    assert said["hardware_from"] == "AH16S0T" and said["unsupported"] == []
    assert "В Haiwell Happy это не проверялось" in said["note"]
    hawell.export(_spec_file(tmp_path, "AN16S0T"), tmp_path)
    readme = (tmp_path / "hawell" / "README.txt").read_text(encoding="utf-8")
    assert "секция взята с AH16S0T" in readme
    assert any("взята с AH16S0T" in n for n in hawell.build(_spec("AN16S0T"))["notes"])


# ------------------------------------------------------------------------- блок процессора без внутренней ссылки
def test_a_processor_block_with_no_inner_pointer_keeps_it_zero_when_modules_follow():
    """У C, AC и A8 слово по смещению 2 блока процессора — ноль (ссылаться не на что). С модулями блок переезжает;
    ноль должен остаться нулём, а не стать адресом."""
    own = gpchw.cpu_s1("AC16S0R")
    p = _list_at(own)
    old = struct.unpack_from("<H", own, p + 4)[0]
    block = own[old:old + own[old] + 1]
    assert struct.unpack_from("<H", block, 2)[0] == 0
    s1 = gpchw.build_s1(gpchw.plan(gpchw.find_models("AC16S0R + A16DI + A16XDT")))
    at = struct.unpack_from("<H", s1, _list_at(s1) + 4)[0]
    assert s1[at:at + s1[at] + 1] == block
    assert [m["name"] for m in gpchw.modules(s1)] == ["AC16S0R", "A16DI", "A16XDT"]
