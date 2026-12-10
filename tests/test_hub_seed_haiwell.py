"""Haiwell Happy: программа из спецификации — готовым проектом `.gpc` и списком инструкций рядом.

`.gpc` разобран (docs/opo/HAIWELL_GPC_FORMAT.md, проверено открытием в Haiwell Happy V2.2.13): экспорт пишет проект,
который открывает среда, и файлы для чтения — program.il, лестницу, таблицу адресов. Здесь проверяется по существу:
какой адрес куда, какие инструкции, читается ли записанное обратно (и .gpc совпадает с program.il), повторяется ли
файл байт в байт.
"""
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
KIT = ROOT / "hub" / "seed" / "haiwell-happy"


def _load(name, path):
    """Загрузить модуль по пути, не трогая sys.path: в соседних seed-папках тоже есть `server.py`."""
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


hawell = _load("hawell", KIT / "hawell.py")
sys.modules.setdefault("hawell", hawell)

SPEC = {
    "project": {"name": "Эталон", "controller": "Haiwell", "panel": "cMT3072X", "link": "modbus_tcp"},
    "types": {"noria": {"title": "Нория", "in": ["speed", "belt"], "out": ["run"], "faults": ["belt"],
                        "input_roles": {"speed": "monitor"}},
              "conveyor": {"title": "Конвейер", "out": ["run"]}},
    "mechanisms": [
        {"id": "N1", "type": "noria", "title": "Нория 1",
         "in": {"start": "X0", "stop": "X1", "speed": "X2", "belt": "X3", "reset": "X4"},
         "out": {"run": "Y0"}, "params": {"start_delay_s": 5}, "src": "Э3 лист 7"},
        {"id": "C1", "type": "conveyor", "title": "Конвейер 1", "in": {"start": "X5", "stop": "X6"},
         "out": {"run": "Y1"}, "src": "Э3 лист 8"},
    ],
    "signals": [{"id": "EStop", "title": "Аварийный стоп", "dir": "in", "channel": "!X7", "role": "estop"}],
    "routes": [{"id": "R1", "title": "Приём", "mechanisms": ["N1", "C1"]}],
}


def _spec(tmp_path, spec=None) -> Path:
    path = tmp_path / "_work" / "spec" / "project.spec.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(spec if spec is not None else SPEC, ensure_ascii=False), encoding="utf-8")
    return path


def _gpc(path: Path, body: bytes | None = None) -> Path:
    """Файл с настоящим заголовком Haiwell и случайным телом: CRC блоков не сойдутся — файл не разобран."""
    path.write_bytes(hawell.MAGIC + (body if body is not None else os.urandom(8192)))
    return path


def _server(calls):
    lines = [json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})]
    for i, (name, args) in enumerate(calls, start=2):
        lines.append(json.dumps({"jsonrpc": "2.0", "id": i, "method": "tools/call",
                                 "params": {"name": name, "arguments": args}}))
    out = subprocess.run([sys.executable, str(KIT / "server.py")], input="\n".join(lines) + "\n",
                         capture_output=True, text=True, encoding="utf-8", timeout=120)
    return [json.loads(line) for line in out.stdout.splitlines() if line.strip()][1:]


# ------------------------------------------------------------------------------------------------- .gpc: чтение
def test_a_damaged_file_is_admitted_unread(tmp_path):
    p = _gpc(tmp_path / "Line.gpc")
    one = hawell.info(p)
    assert one["magic"] is True and one["environment"] == "Haiwell Happy" and one["language"] == "LD"
    assert one["decoded"] is False, "битый .gpc — инструмент не должен делать вид, что прочитал"
    assert "не разобран" in one["note"]
    assert hawell.check(p)["summary"]["error"] == 1


def test_a_real_project_is_read_with_its_program(tmp_path):
    hawell.export(_spec(tmp_path), tmp_path)
    one = hawell.info(next((tmp_path / "hawell").glob("*.gpc")))
    assert one["decoded"] is True and one["complete"] is True and one["project"] == "Эталон"
    # Ordered Main blocks, not alphabetic grouping: read commands, evaluate routes, then write supplier → consumer.
    assert [b["name"] for b in one["blocks"]] == ["Команды и защиты", "Маршруты", "Конвейер 1", "Нория 1"]
    assert one["comments"]["X0"] == "Нория 1: пуск"
    assert list(one["blocks"][-1]["network_comments"].values())[-1] == "Нория 1 — пуск/стоп"
    assert one["blocks"][-1]["program"][-1][-1] == "OUT Y0"


def test_a_file_of_another_program_is_named_as_such(tmp_path):
    p = tmp_path / "x.gpc"
    p.write_bytes(b"PK\x03\x04 not a haiwell file at all" + b"0" * 2048)
    one = hawell.info(p)
    assert one["magic"] is False
    assert "не файл Haiwell" in one["note"]
    res = hawell.check(p)
    assert res["summary"]["error"] == 1 and any("нет заголовка" in i["text"] for i in res["issues"])


def test_the_export_writes_a_gpc_that_reads_back_as_the_il(tmp_path):
    got = hawell.export(_spec(tmp_path), tmp_path)
    assert got["ok"] is True and Path(got["gpc"]).name == "Эталон.gpc"
    back = hawell.read_export(tmp_path)["gpc"]
    assert back["matches_il"] is True and back["networks"] == got["rungs"] and back["comments"] >= 8


def test_each_cabinet_gets_its_own_gpc_folder(tmp_path):
    # 04.12: два шкафа на Haiwell — у каждого свой .gpc (hawell/PLC1, hawell/PLC2), окно находит файл шкафа по id
    one = hawell.export(_spec(tmp_path), tmp_path, unit="PLC1")
    two = hawell.export(_spec(tmp_path), tmp_path, unit="PLC2")
    assert Path(one["gpc"]).parent == tmp_path / "hawell" / "PLC1"
    assert Path(two["gpc"]).parent == tmp_path / "hawell" / "PLC2"
    assert hawell.read_export(tmp_path, unit="PLC2")["gpc"]["matches_il"] is True
    assert not (tmp_path / "hawell" / "io.csv").exists(), "общей папки на два шкафа нет"
    with pytest.raises(hawell.HawellError, match="unit"):
        hawell.export(_spec(tmp_path), tmp_path, unit="../x")


def test_write_makes_a_gpc_from_networks_and_does_not_overwrite(tmp_path):
    p = tmp_path / "plc" / "Line.gpc"
    nets = [["LD X0", "OR M0", "ANI X1", "OUT M0"], ["LD M0", "TON T0, K50, 100ms"], ["LD T0", "OUT Y0"]]
    got = hawell.write(p, nets, comments={"X0": "Пуск"}, network_comments={"1": "Самоподхват"})
    assert got["read_back_matches"] is True and got["networks"] == 3 and got["comments"] == 1
    with pytest.raises(hawell.HawellError, match="уже есть"):
        hawell.write(p, nets)
    with pytest.raises(hawell.HawellError, match="ORB/ANB"):
        hawell.write(tmp_path / "bad.gpc", [["LD Y0", "TON T0, K5", "LD T0", "OUT M0"]])
    assert not (tmp_path / "bad.gpc").exists()


# ----------------------------------------------------------------------------------- программа: инструкции и адреса
def test_the_program_is_exported_as_instructions_a_ladder_and_an_io_table(tmp_path):
    got = hawell.export(_spec(tmp_path), tmp_path)
    folder = tmp_path / "hawell"
    assert sorted(p.name for p in folder.iterdir()) == [
        "README.txt", "comments.txt", "io.csv", "program.il", "program.ld.txt", "Эталон.gpc"]
    il = (folder / "program.il").read_text(encoding="utf-8")
    assert "OUT Y0" in il and "END" in il
    assert "Схема 1." in il and "Нория 1: пуск" in il
    assert got["rungs"] >= 4 and got["io"] >= 8


def test_only_instructions_haiwell_documents_are_written(tmp_path):
    """Мнемоники — из руководства Haiwell (Instruction set): выдуманная инструкция не соберётся в их среде."""
    hawell.export(_spec(tmp_path), tmp_path)
    il = (tmp_path / "hawell" / "program.il").read_text(encoding="utf-8")
    for line in il.splitlines():
        if not line.strip() or line.lstrip().startswith("//"):
            continue
        ins = line.split()[0]
        assert ins in hawell.INSTRUCTIONS, f"инструкция {ins!r} не из набора Haiwell: {line!r}"


def test_a_standalone_mechanism_seals_in_its_request_not_its_output():
    prog = hawell.build({**SPEC, "routes": []})
    a = prog["addresses"]
    local = a["local:N1"]
    nets = _native_nets(prog)
    hold = next(net for net in nets if net[-1] == ("OUT", local))
    assert list(hold) == [("LD", a["pulse:in:N1:start"]), ("OR", local), ("ANDI", "X1"),
                    ("AND", "X7"), ("ANDI", "X4"), ("ANDI", a["fault:N1"]), ("OUT", local)]
    assert ("OR", "Y0") not in hold


def test_the_start_delay_is_a_timer_with_a_constant_preset(tmp_path):
    """5 с = 50 × 100 мс; уставка — константа: регистр без MOV остался бы нулём и таймер сработал бы сразу."""
    hawell.export(_spec(tmp_path), tmp_path)
    il = (tmp_path / "hawell" / "program.il").read_text(encoding="utf-8")
    assert "TON T0, K50, 100ms" in il
    rung = il.split("задержка пуска", 1)[1].split("// ----", 1)[0]
    assert "LD  T0" not in rung, "второй рельс в той же сети Haiwell рисует ветвью — выход таймера в своей сети"


def test_every_signal_has_its_own_address_and_a_readable_table(tmp_path):
    got = hawell.export(_spec(tmp_path), tmp_path)
    rows = (tmp_path / "hawell" / "io.csv").read_text(encoding="utf-8").splitlines()
    assert rows[0].split(";")[:4] == ["адрес", "область", "сигнал", "направление"]
    addresses = [row.split(";")[0] for row in rows[1:]]
    assert len(addresses) == len(set(addresses)), "один адрес на два сигнала — монтаж спалит выход"
    assert all(a[0] in "XYMTV" for a in addresses)
    assert got["addresses"]["in:N1:start"] == "X0" and got["addresses"]["out:N1:run"] == "Y0"


def test_what_was_written_reads_back(tmp_path):
    """Обратное чтение: адреса из таблицы, только известные инструкции. Это проверка, что файл живой, а не отчёт."""
    hawell.export(_spec(tmp_path), tmp_path)
    back = hawell.read_export(tmp_path)
    assert back["signals"] >= 8 and back["unknown_instructions"] == []
    assert back["addresses"]["X0"] == "N1.start"


def test_the_same_specification_gives_the_same_files(tmp_path):
    """Детерминированный экспорт: повтор — тот же файл, его видно в диффе и он не «шумит» в git."""
    first = tmp_path / "one"
    second = tmp_path / "two"
    for folder in (first, second):
        folder.mkdir()
        hawell.export(_spec(folder), folder)
    for name in ("program.il", "program.ld.txt", "io.csv", "comments.txt", "README.txt", "Эталон.gpc"):
        assert (first / "hawell" / name).read_bytes() == (second / "hawell" / name).read_bytes(), name


def test_a_specification_without_mechanisms_is_an_honest_error(tmp_path):
    empty = {"project": {"name": "Пусто"}, "mechanisms": [], "signals": [], "routes": []}
    with pytest.raises(hawell.HawellError, match="нет механизмов"):
        hawell.export(_spec(tmp_path, empty), tmp_path)
    assert not (tmp_path / "hawell").exists()


def test_a_missing_specification_is_named(tmp_path):
    with pytest.raises(hawell.HawellError, match="нет файла спецификации"):
        hawell.export(tmp_path / "нет.json", tmp_path)


def test_the_notes_say_what_is_not_done_yet(tmp_path):
    """Датчик скорости и сброс аварии — то, что нельзя додумать за инженера: о них сказано в замечаниях."""
    spec = json.loads(json.dumps(SPEC))
    del spec["mechanisms"][0]["in"]["reset"]
    got = hawell.export(_spec(tmp_path, spec), tmp_path)
    said = " ".join(got["notes"])
    assert "сброса аварии" in said


# ------------------------------------------------------------------------------------------------------- сервер
def test_the_server_says_which_environment_it_is():
    out = subprocess.run([sys.executable, str(KIT / "server.py")],
                         input=json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}) + "\n",
                         capture_output=True, text=True, encoding="utf-8", timeout=120)
    got = json.loads(out.stdout.strip().splitlines()[0])["result"]
    assert got["serverInfo"] == {"name": "haiwell-happy", "title": "Haiwell Happy (.gpc, LD)", "version": "1.12.0"}
    assert "hawell_write" in got["instructions"] and "закрыт" not in got["instructions"]


def test_the_tools_read_a_gpc_and_export_a_program(tmp_path):
    p = _gpc(tmp_path / "Line.gpc")
    spec_file = _spec(tmp_path)
    written = tmp_path / "w.gpc"
    info, check, prog, export, read, write, again = _server([
        ("hawell_info", {"path": str(p)}), ("hawell_check", {"path": str(p)}),
        ("hawell_program", {"spec_file": str(spec_file)}),
        ("hawell_export", {"spec_file": str(spec_file), "out_dir": str(tmp_path)}),
        ("hawell_read", {"out_dir": str(tmp_path)}),
        ("hawell_write", {"path": str(written), "networks": [["LD X0", "OUT Y0"]], "comments": {"X0": "Пуск"}}),
        ("hawell_info", {"path": str(written)})])
    assert info["result"]["structuredContent"]["decoded"] is False
    assert check["result"]["structuredContent"]["summary"]["error"] == 1
    assert read["result"]["structuredContent"]["gpc"]["matches_il"] is True
    assert write["result"]["structuredContent"]["read_back_matches"] is True
    assert again["result"]["structuredContent"]["blocks"][0]["program"] == [["LD X0", "OUT Y0"]]
    assert prog["result"]["structuredContent"]["il"].startswith("// Эталон")
    assert export["result"]["structuredContent"]["ok"] is True
    assert read["result"]["structuredContent"]["unknown_instructions"] == []
    assert (tmp_path / "hawell" / "program.il").is_file()


# ------------------------------------------------------------------------- controller of the object, channels, blocks
gpchw = sys.modules["haiwell_happy_gpchw"]


def test_haiwell_models_are_found_in_the_words_of_a_document():
    found = gpchw.find_models("ПЛК Т60S0Т (кириллицей), модули: H40DI, 2×H64XDT, Н40DI - 1 шт; панель cMT3072X")
    assert [(m["name"], m["kind"], m["count"]) for m in found] == [
        ("T60S0T", "cpu", 1), ("H40DI", "digital", 1), ("H64XDT", "digital", 2), ("H40DI", "digital", 1)]
    assert gpchw.find_models("Schneider TM241CE24T, Weintek cMT3072X") == []


def test_the_address_map_of_a_controller_and_its_modules():
    """The rule Happy follows — checked byte for byte on the S1 of ЕФБШ-600.01 and ЕФБШ-648.03."""
    got = gpchw.plan(gpchw.find_models("T60S0T + H40DI + 2x H64XDT + H40DI"))
    assert [(m["name"], m["first_x"], m["first_y"]) for m in got] == [
        ("T60S0T", 0, 0), ("H40DI", 40, 24), ("H64XDT", 80, 24), ("H64XDT", 112, 56), ("H40DI", 144, 88)]
    got = gpchw.plan(gpchw.find_models("AT16S0T, A16DI ×2, A16XDT, A16DI"))
    assert [(m["first_x"], m["first_y"]) for m in got] == [(0, 0), (8, 8), (24, 8), (40, 8), (48, 16)]


def _spec_on(controller, mechs, signals=()):
    return {"project": {"name": "Объект", "controller": controller},
            "types": {"noria": {"title": "Нория", "faults": ["belt"], "optional": ["belt"]}},
            "mechanisms": mechs, "signals": list(signals)}


def test_channels_of_the_specification_are_the_addresses_and_the_rest_go_where_a_module_is():
    spec = _spec_on("Haiwell T60S0T + H40DI", [
        {"id": "N1", "type": "noria", "title": "Нория 1",
         "in": {"start": "PLC.X40", "stop": "", "belt": "!X41"}, "out": {"run": "Y3"}},
        {"id": "N2", "type": "noria", "title": "Нория 2", "in": {"start": "", "stop": ""}, "out": {"run": ""}}])
    prog = hawell.build(spec)
    a = prog["addresses"]
    assert (a["in:N1:start"], a["in:N1:belt"], a["out:N1:run"]) == ("X40", "X41", "Y3")
    # given channels are taken first, the others get the free ones from X0 / Y0 on
    assert (a["in:N1:stop"], a["in:N2:start"], a["in:N2:stop"], a["out:N2:run"]) == ("X0", "X1", "X2", "Y0")
    assert [m["name"] for m in prog["modules"]] == ["T60S0T", "H40DI"]
    # «!X41» is normally closed: the latch sets on an open contact.
    trip = next(net for net in _native_nets(prog) if net[-1] == ("OUT", a["fault:N1"]))
    assert ("ORI", "X41") in trip


def test_a_channel_the_controller_does_not_have_is_named():
    spec = _spec_on("T60S0T", [{"id": "N1", "type": "noria", "title": "Нория 1", "in": {"start": "X37"},
                                "out": {"run": "Y0"}}])
    with pytest.raises(hawell.HawellError, match="канала X37 нет"):
        hawell.build(spec)


def test_more_signals_than_channels_asks_for_a_module():
    mechs = [{"id": f"M{i}", "type": "noria", "title": f"Мех {i}", "in": {"start": "", "stop": ""},
              "out": {"run": ""}} for i in range(4)]
    with pytest.raises(hawell.HawellError, match="не хватает каналов X"):
        hawell.build(_spec_on("AC10S0R", mechs))     # 6 inputs, 8 asked


def test_the_export_writes_a_block_per_mechanism_and_reads_them_back(tmp_path):
    hawell.export(_spec(tmp_path), tmp_path)
    back = hawell.read_export(tmp_path)
    assert back["gpc"]["matches_il"] is True and back["gpc"]["networks"] == len(hawell.networks(hawell.build(SPEC)))


def test_models_tell_haiwell_from_a_bare_model_name():
    said = hawell.models("Шкаф управления: контроллер Т60S0Т, расширение H40DI ×2")
    assert said["haiwell"] is True and said["language"] == "LD"
    assert said["controller"] == "Haiwell T60S0T + 2×H40DI"
    assert [(m["name"], m["first_x"]) for m in said["plan"]] == [("T60S0T", 0), ("H40DI", 40), ("H40DI", 80)]
    assert said["inputs"] == 116 and said["outputs"] == 24
    assert hawell.models("Schneider TM241CE24T")["haiwell"] is False


def test_write_takes_blocks_and_reads_them_back(tmp_path):
    out = hawell.write(tmp_path / "o.gpc", blocks=[
        {"name": "Нория 1", "networks": [["LD X0", "OUT Y0"]], "network_comments": {"1": "Пуск"}},
        {"name": "Нория 2", "networks": [["LD X1", "OUT Y1"]]}], comments={"X0": "Пуск"})
    assert out["ok"] and out["blocks"] == 2 and out["read_back_matches"] is True
    with pytest.raises(hawell.HawellError, match="нет процессора"):
        hawell.write(tmp_path / "p.gpc", [["LD X0", "OUT Y0"]], controller="H40DI")


def _chain(s1):
    """Settings blocks of S1, following the offsets in the records: [(name, block bytes)]; checks that the blocks
    follow one another to the end of the section, as in every project of Happy."""
    import struct
    p = next(p for p in range(20, 120) if gpchw._records(s1, p))
    out, at = [], p + 1 + 18 * s1[p]
    for k in range(s1[p]):
        rec = s1[p + 1 + 18 * k:p + 19 + 18 * k]
        assert struct.unpack_from("<H", rec, 3)[0] == at
        blk = s1[at:at + s1[at] + 1]
        out.append((gpchw.MODULES[rec[0]][0], rec[5], blk))
        at += len(blk)
    assert at == len(s1)
    return out


def test_the_hardware_section_has_the_expansion_modules():
    """Before, the written project had the controller only: Happy showed «Number of extension modules: 0» for
    T60S0T + H40DI + 2×H64XDT + H40DI. The blocks are what Happy writes (ЕФБШ-600.01, 436 projects of the collection)."""
    plan = gpchw.plan(gpchw.find_models("T60S0T, H40DI, 2×H64XDT, H40DI"))
    s1 = gpchw.build_s1(plan)
    got = gpchw.modules(s1)
    assert [(m["name"], m["first_x"], m["first_y"]) for m in got] == [
        ("T60S0T", 0, 0), ("H40DI", 40, 24), ("H64XDT", 80, 24), ("H64XDT", 112, 56), ("H40DI", 144, 88)]
    chain = _chain(s1)
    assert [(n, f, b.hex(" ")) for n, f, b in chain[1:]] == [
        ("H40DI", 3, "00"), ("H64XDT", 3, "07 02 00 00 00 00 00 00"), ("H64XDT", 3, "07 02 00 00 00 00 00 00"),
        ("H40DI", 3, "00")]
    cpu = chain[0][2]
    start = len(s1) - sum(len(b) for _, _, b in chain)
    assert cpu[:2].hex(" ") == "0d 33" and int.from_bytes(cpu[2:4], "little") == start + 9   # points at its byte 9
    assert len(s1) == 171
    # the controller alone is the template Happy writes, unchanged
    assert gpchw.build_s1(plan[:1]) == gpchw.cpu_s1("T60S0T")


def test_output_modules_and_a_module_with_unknown_settings():
    s1 = gpchw.build_s1(gpchw.plan(gpchw.find_models("AT16S0T, A16XDT, H36DOT, S04AI024N")))
    assert [(n, f, b[:2].hex(" "), len(b)) for n, f, b in _chain(s1)[1:]] == [
        ("A16XDT", 3, "04 02", 5), ("H36DOT", 0, "08 02", 9), ("S04AI024N", 0, "23 04", 36)]
    with pytest.raises(ValueError, match="S04TC024N"):
        gpchw.build_s1(gpchw.plan(gpchw.find_models("T16S2T, S04TC024N")))


def test_write_puts_the_modules_into_the_project(tmp_path):
    out = hawell.write(tmp_path / "o.gpc", [["LD X40", "OUT Y24"]], controller="T60S0T + H40DI + H64XDT")
    assert out["ok"]
    data = (tmp_path / "o.gpc").read_bytes()
    assert [m["name"] for m in sys.modules["haiwell_happy_gpcprog"].read(data)["modules"]] == ["T60S0T", "H40DI", "H64XDT"]


# ------------------------------------------------------------------------- .gpc: части проекта, которых нет в таблице
gpcprog = _load("haiwell_happy_gpcprog", KIT / "gpcprog.py")
gpcops = _load("haiwell_happy_gpcops", KIT / "gpcops.py")
sys.modules.setdefault("haiwell_happy_gpcprog", gpcprog)
sys.modules.setdefault("haiwell_happy_gpcops", gpcops)


def _header(data: bytes) -> bytes:
    info = gpcprog.gpc.loads(data).decoded("project_info")
    k = gpcprog._table_end(info)
    return info[k:k + 6]


def test_the_header_counts_block_numbers_and_data_tables():
    """The first byte of the block list header is the size of the numbering, not the number of blocks: Happy says
    «project file is damaged» when it is smaller than the highest block number (ЕФБШ-648.03: 16 for 8 blocks).
    The last byte is how many data tables the project has — the template's, not nought (switch.gpc: 2)."""
    data = gpcprog.build_project([{"name": "A", "index": 1, "networks": [["LD X0", "OUT Y0"]]},
                                 {"name": "B", "index": 5, "networks": [["LD X1", "OUT Y1"]]}], project="p")
    assert _header(data)[0] == 5
    real = (ROOT / "tests" / "fixtures" / "haiwell" / "switch.gpc").read_bytes()
    ours = gpcprog.build_project([{"name": "S", "networks": [["LD X0", "OUT Y0"]]}], project="s",
                                 template=str(ROOT / "tests" / "fixtures" / "haiwell" / "switch.gpc"))
    assert _header(ours)[5] == _header(real)[5] == 2


def test_the_blocks_are_numbered_the_way_s2_keeps_them():
    """Subroutines and interrupts first, then the main blocks: a subroutine numbered after the last main block makes
    Happy report damage (checked on the stand). The reader gives the numbers back."""
    blocks = [{"name": "Main", "networks": [["LD SM0", "CALL Sub, V0, Out=V1"]]},
              {"name": "Sub", "kind": "subroutine", "params": [{"name": "In", "dir": "in", "type": "word"},
                                                               {"name": "Out", "dir": "out", "type": "word"}],
               "networks": [["LD SM0", "MOV LV0, LV1"]]}]
    data = gpcprog.build_project(blocks, project="p")
    assert [(b["index"], b["name"]) for b in gpcprog.read(data)["blocks"]] == [(1, "Sub"), (2, "Main")]
    assert any(ln.startswith("CALL P1") for b in gpcprog.read(data)["blocks"] for n in b["networks"] for ln in n)


def test_a_subroutine_keeps_its_parameters_in_local_words_and_bits():
    """CALL Scale, AI0, K0, Out=V100 — the subroutine's own networks speak LV0.. (words) and LM0.. (bits)."""
    data = gpcprog.build_project([
        {"name": "Scale", "kind": "subroutine", "params": [
            {"name": "In", "dir": "in", "type": "word"}, {"name": "Up", "dir": "in", "type": "bit"},
            {"name": "Out", "dir": "out", "type": "word"}],
         "networks": [["LD LM0", "MOV LV0, LV1"]]},
        {"name": "Main", "networks": [["LD SM0", "CALL Scale, V0, X0, Out=V1"]]}], project="p")
    back = gpcprog.read(data)
    scale = next(b for b in back["blocks"] if b["name"] == "Scale")
    assert scale["params"] == [{"name": "In", "dir": "in", "type": 2}, {"name": "Up", "dir": "in", "type": 1},
                               {"name": "Out", "dir": "out", "type": 2}]
    assert scale["networks"] == [["LD LM0", "MOV LV0, LV1"]]


def test_an_interrupt_is_attached_by_the_name_of_its_block():
    """ATCH K18, INT_X1 -> the number the interrupt got, whatever the order the blocks were given in."""
    data = gpcprog.build_project([{"name": "Main", "networks": [["LD M7", "ATCH K18, INT_X1"]]},
                                  {"name": "Other", "networks": [["LD X0", "OUT Y0"]]},
                                  {"name": "INT_X1", "kind": "interrupt", "networks": [["LD SM0", "INC V0"]]}],
                                 project="p")
    lines = [ln for b in gpcprog.read(data)["blocks"] for n in b["networks"] for ln in n if ln.startswith("ATCH")]
    assert lines == ["ATCH K18, K1"]


def test_a_step_network_starts_with_stl_or_sfrom():
    """STL S20 … STEND and SFROM LD S30 … — a network of steps, kind 2; STO outside the steps carries 80."""
    data = gpcprog.build_project([{"name": "Main", "networks": [
        ["LDU SM2", "STO S3"],
        ["STL S20", "AND X0", "STO S30", "STEND"],
        ["SFROM LD S30", "SFROM AND S31", "AND X5", "STO S3", "STEND"]]}], project="p")
    back = gpcprog.read(data)
    assert back["complete"] is True
    assert back["blocks"][0]["networks"] == [
        ["LDU SM2", "STO S3"], ["STL S20", "AND X0", "STO S30", "STEND"],
        ["SFROM LD S30", "SFROM AND S31", "AND X5", "STO S3", "STEND"]]


def test_the_logic_box_belongs_to_the_function_blocks():
    """AND X0, ~X1, M0, M2 is an FBD box: in ladder Happy reads it differently, so the writer says how to write it."""
    with pytest.raises(gpcprog.ProgramError, match="FBD logic box"):
        gpcprog.build_project([{"name": "Main", "networks": [["LD M1", "AND X0, ~X1, M2, M3"]]}], project="p")


ROUTE_ONLY = {
    "project": {"name": "Маршрут", "controller": "Haiwell T60S0T", "link": "modbus_tcp"},
    "types": {"noria": {"title": "Нория", "in": ["belt", "local_stop"], "out": ["run"], "faults": ["belt", "local_stop"]},
              "conveyor": {"title": "Конвейер", "in": ["local_stop"], "out": ["run"], "faults": ["local_stop"]}},
    "mechanisms": [
        {"id": "C2", "type": "conveyor", "title": "Конвейер (2)", "in": {"local_stop": "X0"}, "out": {"run": "Y0"},
         "interlocks": {"requires_running": ["N4"]}},
        {"id": "N4", "type": "noria", "title": "Нория (4)", "in": {"belt": "X1", "local_stop": "X2"},
         "out": {"run": "Y1"}, "interlocks": {"requires_running": ["N8"]}},
        {"id": "N8", "type": "noria", "title": "Нория (8)", "in": {"belt": "X3", "local_stop": "X4"},
         "out": {"run": "Y2"}},
    ],
    "signals": [{"id": "ESTOP", "title": "Аварийный стоп", "dir": "in", "channel": "X5", "role": "estop"}],
    "routes": [{"id": "R1", "title": "Очистка", "mechanisms": ["C2", "N4", "N8"]}],
}


def _scan(nets, mem, elapsed=None, dt_ms=100):
    """Replay decoded primitive LD. A true TON input counts dt_ms per scan; false resets it immediately.

    The caller supplies a cold, zeroed memory image. This model proves network ordering and dependencies,
    not vendor timer phase, scan jitter, retention, I/O refresh, field wiring, or hardware safety.
    """
    if elapsed is None:
        elapsed = {}
    for net in nets:
        stack, acc = [], None
        for op, *arg in net:
            v = bool(mem.get(arg[0], 0)) if arg else None
            if op in ("LD", "LDI"):
                if acc is not None:
                    stack.append(acc)
                acc = v if op == "LD" else not v
            elif op == "AND":
                acc = acc and v
            elif op in ("ANI", "ANDI"):
                acc = acc and not v
            elif op == "OR":
                acc = acc or v
            elif op == "ORI":
                acc = acc or not v
            elif op in ("ORB", "ANB", "ANDB"):
                other = stack.pop()
                acc = (other or acc) if op == "ORB" else (other and acc)
            elif op == "OUT":
                mem[arg[0]] = int(acc)
            elif op == "TON":
                timer, preset, base = arg[0].split(", ")
                assert base == "100ms" and preset.startswith("K")
                elapsed[timer] = elapsed.get(timer, 0) + dt_ms if acc else 0
                mem[timer] = int(elapsed[timer] >= int(preset[1:]) * 100)
            else:
                raise AssertionError(f"Unmodeled opcode: {op}")
        assert not stack


def test_mechanisms_with_no_start_button_run_from_the_route_end_first(tmp_path):
    """A mechanism with no start input is switched by its route: every network begins with LD (Happy refuses one that
    begins with ANI), the route starts from the end of the flow, a fault or the emergency stop drops it."""
    spec = json.loads(json.dumps(ROUTE_ONLY))
    spec["mechanisms"][1]["in"]["reset"] = "X6"
    out = hawell.export(_spec(tmp_path, spec), tmp_path)
    back = hawell.read_export(tmp_path)
    assert back["gpc"]["matches_il"] and not back["unknown_instructions"]
    prog = hawell.build(spec)
    nets = _native_nets(prog)
    assert all(net[0][0] in ("LD", "LDI") for net in nets)
    addr = out["addresses"]
    y = {m: addr[f"out:{m}:run"] for m in ("C2", "N4", "N8")}
    start, active = addr["route:R1:start"], addr["route:R1:active"]
    mem = {}
    _scan(nets, mem)  # arm the start
    mem[start] = 1
    order = []
    for _ in range(5):
        _scan(nets, mem)
        order.append([m for m in ("C2", "N4", "N8") if mem.get(y[m])])
    assert order[0] == ["N8"] and order[1] == ["N4", "N8"] and order[-1] == ["C2", "N4", "N8"]
    mem[start] = 0
    mem[addr["in:N4:belt"]] = 1                     # the belt of N4 slips
    _scan(nets, mem)
    _scan(nets, mem)
    assert not mem[active] and not mem.get(y["N4"]) and not mem.get(y["C2"])
    mem[addr["in:N4:belt"]] = 0
    mem[start] = 1
    _scan(nets, mem)
    assert not mem[active], "clearing the fault input is not a latch reset"
    mem[addr["in:N4:reset"]] = 1
    _scan(nets, mem)
    mem[addr["in:N4:reset"]] = 0
    _scan(nets, mem)
    assert not mem[active], "reset must not restart a held command"
    mem[start] = 0
    _scan(nets, mem)
    mem[start] = 1
    for _ in range(4):
        _scan(nets, mem)
    assert all(mem.get(y[m]) for m in y)
    mem[addr["signal:ESTOP"]] = 1
    _scan(nets, mem)
    assert not any(mem.get(y[m]) for m in y)


def _native_nets(prog):
    decoded = gpcprog.read(hawell.gpc_bytes(prog))
    assert decoded["complete"]
    nets = [n for b in decoded["blocks"] for n in b["networks"]]
    assert [[hawell._canon(line) for line in n] for n in nets] == [
        [hawell._canon(line) for line in n] for n in hawell.networks(prog)]
    return [tuple(tuple(line.split(maxsplit=1)) for line in n) for n in nets]


def test_a_mechanism_with_its_own_button_still_obeys_its_route():
    """N8 has a start button and is in the route: the route starts it and the route stop stops it (a seal-in through
    the output held it for ever); started by its button it keeps running after the route stops."""
    spec = json.loads(json.dumps(ROUTE_ONLY))
    spec["mechanisms"][2]["in"].update({"start": "X6", "stop": "X7"})
    prog = hawell.build(spec)
    nets, addr = _native_nets(prog), prog["addresses"]
    n8, start, stop = addr["out:N8:run"], addr["route:R1:start"], addr["route:R1:stop"]
    mem = {}
    _scan(nets, mem)
    mem[start] = 1
    _scan(nets, mem)
    mem[start] = 0
    for _ in range(3):
        _scan(nets, mem)
    assert mem.get(n8) and mem.get(addr["out:C2:run"])
    mem[stop] = 1
    _scan(nets, mem)
    mem[stop] = 0
    _scan(nets, mem)
    assert not mem.get(n8), "the route stop must stop a mechanism the route started"
    mem[addr["in:N8:start"]] = 1
    _scan(nets, mem)
    mem[addr["in:N8:start"]] = 0
    _scan(nets, mem)
    assert mem.get(n8) and not mem.get(addr["out:C2:run"])
    mem[addr["in:N8:belt"]] = 1                       # a fault drops the local start too: no restart by itself
    _scan(nets, mem)
    mem[addr["in:N8:belt"]] = 0
    _scan(nets, mem)
    assert not mem.get(n8)


def test_a_route_follows_the_output_a_mechanism_really_has():
    """The next mechanism has no output called «run»: the route waits for the output it has, not for nothing."""
    spec = json.loads(json.dumps(ROUTE_ONLY))
    spec["mechanisms"][2].update(out={"motor": "Y2"}, run="motor")
    prog = hawell.build(spec)
    enable = next(r for r in prog["rungs"] if r["title"].startswith("Нория (4) — допуск от"))
    assert ("AND", prog["addresses"]["out:N8:motor"]) in [x[:2] for x in enable["ladder"]]
    spec["mechanisms"][2]["out"] = {}
    del spec["mechanisms"][2]["run"]
    with pytest.raises(hawell.HawellError, match="N8.*нет выходов"):
        hawell.build(spec)


def test_a_stop_button_ends_the_route_and_broken_references_are_refused():
    """Releasing a stop must not restart the route; a route or an interlock naming what is not there is refused — a
    shorter chain or a missing AND would run a motor without what it depends on."""
    spec = json.loads(json.dumps(ROUTE_ONLY))
    spec["mechanisms"][1]["in"]["stop"] = "X6"
    prog = hawell.build(spec)
    nets, addr = _native_nets(prog), prog["addresses"]
    mem = {}
    _scan(nets, mem)
    mem[addr["route:R1:start"]] = 1
    _scan(nets, mem)
    mem[addr["route:R1:start"]] = 0
    for _ in range(4):
        _scan(nets, mem)
    assert mem.get(addr["out:C2:run"])
    mem[addr["in:N4:stop"]] = 1
    _scan(nets, mem)
    mem[addr["in:N4:stop"]] = 0
    for _ in range(3):
        _scan(nets, mem)
    assert not mem.get(addr["route:R1:active"]) and not mem.get(addr["out:N4:run"])
    lost = json.loads(json.dumps(ROUTE_ONLY))
    lost["routes"][0]["mechanisms"].append("N99")
    with pytest.raises(hawell.HawellError, match="N99"):
        hawell.build(lost)
    dep = json.loads(json.dumps(ROUTE_ONLY))
    dep["mechanisms"][2]["interlocks"] = {"requires_running": ["N99"]}
    with pytest.raises(hawell.HawellError, match="requires_running"):
        hawell.build(dep)


# Synthetic wiring cases based on the user's two independent local stops + HMI command,
# and the audit's second-fault and output-before-TON counterexamples. Not donor certification.
CONVEYOR = {
    "project": {"name": "Конвейер с двумя постами", "controller": "T60S0T"},
    "types": {"conveyor": {"faults": ["belt", "!ready"],
                           "input_roles": {"front_go": "start", "front_stop": "stop", "local_stop_2": "stop"}}},
    "mechanisms": [{"id": "C1", "type": "conveyor",
                    "in": {"front_go": "X0", "front_stop": "X1", "local_stop_2": "!X2", "hmi_start": None,
                           "hmi_stop": None, "belt": "X3", "ready": "!X4", "reset": "X5"},
                    "out": {"run": "Y0"}, "params": {"start_delay_s": 0.3}}],
    "signals": [{"id": "estop", "role": "estop", "dir": "in", "channel": "!X6"}],
}


def _conveyor():
    return json.loads(json.dumps(CONVEYOR))


@pytest.mark.parametrize("stop,active,inactive", [("front_stop", 1, 0), ("local_stop_2", 0, 1), ("hmi_stop", 1, 0),
                                                     ("estop", 0, 1)])
def test_each_stop_clears_demand_and_held_start_cannot_resume(stop, active, inactive):
    prog = hawell.build(_conveyor())
    a = prog["addresses"]
    nets = _native_nets(prog)
    mem = {"X2": 1, "X4": 1, "X6": 1}
    elapsed = {}
    start, hmi = a["in:C1:front_go"], a["in:C1:hmi_start"]
    key = a["signal:estop" if stop == "estop" else f"in:C1:{stop}"]
    assert hmi.startswith("M") and a["in:C1:hmi_stop"].startswith("M")
    assert all(row["dir"] == "панель" for row in prog["io"] if row["id"] in ("C1.hmi_start", "C1.hmi_stop"))

    def scan(**changes):
        mem.update(changes)
        _scan(nets, mem, elapsed)

    scan(**{start: 1})  # held at cold start
    scan()
    assert not mem["Y0"] and not mem[a["local:C1"]]
    scan(**{start: 0})
    scan(**{start: 1})
    scan()
    assert elapsed["T0"] == 200 and not mem["Y0"]
    scan(**{key: active})  # stop before the preset cancels, not pauses, the timer
    assert elapsed["T0"] == 0 and not mem[a["local:C1"]] and not mem["Y0"]
    for _ in range(4):
        scan(**{key: inactive})
    assert not mem["Y0"]
    scan(**{hmi: 1})  # independent HMI start works while the other start is held
    scan()
    assert not mem["Y0"]
    scan()
    assert mem["Y0"]
    scan(**{key: active})
    assert not mem["Y0"]
    for _ in range(4):
        scan(**{key: inactive})
    assert not mem["Y0"]


@pytest.mark.parametrize("fault,active,inactive", [("belt", 1, 0), ("ready", 0, 1)])
def test_every_fault_wins_over_reset_and_needs_fresh_reset_then_fresh_start(fault, active, inactive):
    prog = hawell.build(_conveyor())
    a = prog["addresses"]
    mem = {"X2": 1, "X4": 1, "X6": 1}
    nets, elapsed = _native_nets(prog), {}
    start, reset, trip = (a[f"in:C1:{k}"] for k in ("front_go", "reset", fault))
    latch = a["fault:C1"]

    def scan(**changes):
        mem.update(changes)
        _scan(nets, mem, elapsed)

    scan()
    scan(**{start: 1})
    scan()
    scan()
    assert mem["Y0"]
    scan(**{trip: active, reset: 1})
    assert mem[latch] and not mem["Y0"]
    scan(**{trip: inactive})  # a held reset does not clear when the condition recovers
    assert mem[latch]
    scan(**{reset: 0, "X1": 1})
    scan(**{reset: 1})  # a held physical stop inhibits clearing
    assert mem[latch]
    scan(**{reset: 0, "X1": 0, start: 0})
    scan(**{reset: 1, start: 1})
    assert not mem[latch] and not mem[a["local:C1"]]
    scan(**{reset: 0})
    scan()
    scan()
    assert not mem["Y0"]
    scan(**{start: 0})
    scan(**{start: 1})
    scan()
    scan()
    assert mem["Y0"]


@pytest.mark.parametrize("rule", ["requires_running", "stops"])
def test_lost_external_interlock_drops_outputs_and_aborts_route_without_resuming(rule):
    spec = _conveyor()
    # A standalone extractor E1 is an external prerequisite. TAIL has no delay and C1 has 300 ms.
    spec["mechanisms"] += [
        {"id": "TAIL", "in": {}, "out": {"run": "Y1"}},
        {"id": "E1", "in": {"start": "X7", "stop": "X8"}, "out": {"run": "Y2"}},
    ]
    if rule == "requires_running":
        spec["mechanisms"][0]["interlocks"] = {rule: ["E1"]}
    else:
        spec["mechanisms"][2]["interlocks"] = {rule: ["C1"]}
    spec["routes"] = [{"id": "R1", "mechanisms": ["C1", "TAIL"]}]
    prog = hawell.build(spec)
    a = prog["addresses"]
    route = a["route:R1:start"]
    nets, elapsed, mem = _native_nets(prog), {}, {"X2": 1, "X4": 1, "X6": 1}

    def scan(**changes):
        mem.update(changes)
        _scan(nets, mem, elapsed)

    scan()
    scan(**{route: 1})  # external permission missing: reject the start, not a pending auto-start
    scan(X7=1)
    assert mem["Y2"] and not mem["Y0"] and not mem[a["route:R1:active"]]
    scan(**{route: 0})
    scan(**{route: 1, "X7": 0})
    assert mem["Y1"] and not mem["Y0"] and elapsed["T0"] == 0
    scan()
    assert elapsed["T0"] == 100 and not mem["Y0"]
    scan()
    scan()
    assert mem["Y0"]
    scan(X8=1)
    assert not mem["Y0"] and not mem["Y2"]  # current-scan physical interlock, not stale previous Y2
    scan(X8=0, X7=1)
    assert mem["Y2"] and not mem["Y1"] and not mem[a["route:R1:active"]]
    for _ in range(4):
        scan()
    assert not mem["Y0"] and not mem["Y1"]
    scan(**{route: 0})
    scan(**{route: 1})
    scan()
    scan()
    scan()
    assert mem["Y0"] and mem["Y1"]


@pytest.mark.parametrize("params,error", [({"stop_delay_s": 2}, "stop_delay_s"),
                                          ({"position_delay_s": 4}, "position_delay_s"),
                                          ({"start_delay_s": -1}, "start_delay_s"),
                                          ({"start_delay_s": 0.05}, "start_delay_s"),
                                          ({"start_delay_s": 3276.8}, "start_delay_s"),
                                          ({"start_delay_s": "NaN"}, "start_delay_s"),
                                          ({"start_delay_s": True}, "start_delay_s")])
def test_generator_refuses_to_guess_clamp_or_round_a_timer_policy(params, error):
    spec = _conveyor()
    spec["mechanisms"][0]["params"] = params
    with pytest.raises(hawell.HawellError, match=error):
        hawell.build(spec)


def test_ambiguous_roles_missing_protections_and_conflicting_route_orders_are_rejected():
    spec = _conveyor()
    del spec["types"]["conveyor"]["input_roles"]["local_stop_2"]
    with pytest.raises(hawell.HawellError, match="local_stop_2.*input_roles"):
        hawell.build(spec)
    spec = _conveyor()
    spec["mechanisms"][0]["input_roles"] = {"local_stop_2": "monitor"}
    with pytest.raises(hawell.HawellError, match="local_stop_2.*input_roles"):
        hawell.build(spec)
    spec = _conveyor()
    del spec["mechanisms"][0]["in"]["ready"]
    with pytest.raises(hawell.HawellError, match="ready.*types.faults"):
        hawell.build(spec)
    spec = _conveyor()
    spec["mechanisms"][0]["in"]["hmi_stop"] = "X15"
    with pytest.raises(hawell.HawellError, match="hmi_stop.*реле M"):
        hawell.build(spec)
    spec = _conveyor()
    spec["mechanisms"].append({"id": "C2", "out": {"run": "Y1"}, "interlocks": {"requires_running": ["C1"]}})
    spec["routes"] = [{"id": "R1", "mechanisms": ["C1", "C2"]}]
    with pytest.raises(hawell.HawellError, match="цикл"):
        hawell.build(spec)


def test_write_refuses_truthy_non_boolean_overwrite_on_direct_and_rpc_paths(tmp_path):
    path = tmp_path / "guarded.gpc"
    path.write_bytes(b"original")
    nets = [["LD X0", "OUT Y0"]]
    for value in ("false", "true", 1, None):
        with pytest.raises(hawell.HawellError, match="overwrite"):
            hawell.write(path, nets, overwrite=value)
    reply, = _server([("hawell_write", {"path": str(path), "networks": nets, "overwrite": "false"})])
    assert reply["result"]["isError"]
    assert path.read_bytes() == b"original"
    assert hawell.write(path, nets, overwrite=True)["read_back_matches"]


def test_route_uses_individual_presets_and_shared_hmi_stop_clears_both_routes():
    spec = _conveyor()
    spec["mechanisms"] += [
        {"id": "TAIL1", "out": {"run": "Y1"}, "params": {"start_delay_s": 0.5}},
        {"id": "TAIL2", "out": {"run": "Y2"}, "params": {"start_delay_s": 0}},
    ]
    spec["routes"] = [{"id": "R1", "mechanisms": ["C1", "TAIL1"]},
                      {"id": "R2", "mechanisms": ["C1", "TAIL2"]}]
    prog = hawell.build(spec)
    a = prog["addresses"]
    t1, t0 = a["timer:TAIL1:start"], a["timer:C1:start"]
    route1, route2 = a["route:R1:start"], a["route:R2:start"]
    stop = a["in:C1:hmi_stop"]
    nets, elapsed, mem = _native_nets(prog), {}, {"X2": 1, "X4": 1, "X6": 1}
    assert "timer:TAIL2:start" not in a
    assert [instr for net in nets for instr in net if instr[0] == "TON"] == [
        ("TON", f"{t1}, K5, 100ms"), ("TON", f"{t0}, K3, 100ms")]

    def scan(**changes):
        mem.update(changes)
        _scan(nets, mem, elapsed)

    scan()
    scan(**{route1: 1})
    for _ in range(3):
        scan()
    assert elapsed[t1] == 400 and elapsed[t0] == 0 and not mem["Y1"] and not mem["Y0"]
    scan()
    assert elapsed[t1] == 500 and mem["Y1"] and elapsed[t0] == 0 and not mem["Y0"]
    scan(**{route2: 1})
    assert mem["Y2"] and elapsed[t0] == 100 and not mem["Y0"]
    scan()
    assert elapsed[t0] == 200 and not mem["Y0"]
    scan()
    assert mem["Y0"] and mem["Y1"] and mem["Y2"]
    scan(**{stop: 1})
    assert not any(mem[y] for y in ("Y0", "Y1", "Y2"))
    for _ in range(6):
        scan(**{stop: 0})
    assert not any(mem[y] for y in ("Y0", "Y1", "Y2"))
    assert not mem[a["route:R1:active"]] and not mem[a["route:R2:active"]]


def test_unknown_input_is_not_silently_treated_as_a_monitor():
    spec = _conveyor()
    spec["mechanisms"][0]["in"]["PB31"] = "X15"
    with pytest.raises(hawell.HawellError, match="PB31.*input_roles"):
        hawell.build(spec)
    spec["mechanisms"][0]["input_roles"] = {"PB31": "monitor"}
    prog = hawell.build(spec)
    assert prog["addresses"]["in:C1:PB31"] == "X15"
    assert all("X15" not in instr for net in _native_nets(prog) for instr in net)


def test_export_refuses_a_structurally_complete_gpc_with_reordered_networks(tmp_path, monkeypatch):
    native_writer = hawell.gpcprog.build_project

    def swapped(blocks, **kwargs):
        return native_writer(blocks[::-1], **kwargs)

    monkeypatch.setattr(hawell.gpcprog, "build_project", swapped)
    with pytest.raises(hawell.HawellError, match="порядок блоков"):
        hawell.export(_spec(tmp_path), tmp_path)
    assert not (tmp_path / "hawell").exists()


@pytest.mark.parametrize("case,message", [
    ("speed", r"C1\.speed.*input_roles"),
    ("bad_channel", r"local_stop_2.*Z90"),
    ("missing_stop", r"C1\.local_stop.*types\.in"),
    ("missing_typed_stop", r"C1\.local_stop.*types\.in"),
    ("alarm_output", r"C1.*run.*alarm"),
])
def test_export_refuses_incomplete_or_ambiguous_drive_spec(tmp_path, case, message):
    spec = _conveyor()
    m = spec["mechanisms"][0]
    kind = spec["types"]["conveyor"]
    if case == "speed":
        m["in"]["speed"] = "X15"
        kind["in"] = ["speed"]
    elif case == "bad_channel":
        m["in"]["local_stop_2"] = "Z90"
    elif case in ("missing_stop", "missing_typed_stop"):
        m["in"] = {"start": "X0"}
        stop = "local_stop:BOOL" if case == "missing_typed_stop" else "local_stop"
        spec["types"]["conveyor"] = {"in": ["start", stop]}
    else:
        m["out"] = {"alarm": "Y0"}
    with pytest.raises(hawell.HawellError, match=message):
        hawell.export(_spec(tmp_path, spec), tmp_path)
    assert not (tmp_path / "hawell").exists()


def test_explicit_speed_monitor_is_only_mapped_and_cannot_override_pulse_policy():
    spec = _conveyor()
    kind = spec["types"]["conveyor"]
    kind["in"] = ["speed:BOOL"]
    spec["mechanisms"][0]["in"]["speed"] = "X15"
    kind["input_roles"]["speed"] = "monitor"
    prog = hawell.build(spec)
    assert prog["addresses"]["in:C1:speed"] == "X15"
    assert not any("X15" in instruction for net in _native_nets(prog) for instruction in net)
    kind["pulse"] = ["speed"]
    with pytest.raises(hawell.HawellError, match="pulse.*LD"):
        hawell.build(spec)
