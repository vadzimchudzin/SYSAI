"""OD-1, item 2: me_create puts the whole hardware into the project or fails with the model named.

Before, the hardware named for a project was lost without an error: a module the device repository has no device for
took every module with it, a module outside the catalog vanished alone, a piece of a name picked a controller nobody
named, a controller without an IO bus got a remark and «no errors» after it. And a job that failed had already
deleted the file that was there.

There is no Machine Expert here. `tests/fake_machine_expert.py` stands in for it, and its IO bus is a guess: what
stands on the IO_Bus of the real program after `add` nobody here has seen (the engineer's checklist asks). So these
tests prove that the tool no longer answers more than it knows, not that Machine Expert builds hardware this way."""
import hashlib
import json

import pytest

from tests.test_hub_seed_machine_expert import SEED, _server, _src  # the import puts the tool on sys.path
import mesrc  # noqa: E402

ONE = {"SYSAI_ME_PERSIST": "0"}          # a program per job: every call takes the FAKE_ME_* of its own
WHOLE = "TM241CE40R + TM3DI32K + TM3DQ16T"
# a controller the repository of the stand-in has and the catalog of plc-kit never will
ODD = {"FAKE_ME_DEVICES": json.dumps([["TM299CE40X", "5.0.8.2", 4096, "101a 07ff"]])}
LADDER = ("FUNCTION_BLOCK Pump\nVAR_INPUT\n\tstart: BOOL;\nEND_VAR\nVAR_OUTPUT\n\trun: BOOL;\nEND_VAR\n\n"
          "{LD}\nstart -> (S) run\n{/LD}\n")


def _create(tmp_path, controller, project=None, overwrite=False, **env):
    """(the project file, the answer of me_create) for the ST folder of the tests and the hardware `controller`."""
    src = _src(tmp_path)
    project = project or tmp_path / "out" / "Line.project"
    args = {"src_dir": str(src), "out_file": str(project), "controller": controller, "overwrite": overwrite}
    return project, _server(tmp_path, [("me_create", args)], **ONE, **env)[0]


def _bus(project) -> list:
    """What stands on the IO_Bus in the project file of the stand-in: [(name, device id)], in the order of the bus."""
    def walk(nodes):
        for n in nodes:
            yield n
            yield from walk(n["kids"])
    buses = [n for n in walk(json.loads(project.read_text(encoding="utf-8"))["kids"]) if n["kind"] == "bus"]
    assert len(buses) == 1
    return [(k["name"], k["data"]["id"]) for k in buses[0]["kids"]]


def _sha(path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _nothing_left(project):
    """A job that ended, well or badly, leaves neither its staging folder nor the copy of the old file."""
    assert not (project.parent / ".sysai").exists()
    assert not project.with_name(project.name + ".sysai-old").exists()


def test_the_modules_named_stand_on_the_bus_in_the_order_named(tmp_path):
    project, r = _create(tmp_path, "TM241CE40R + 2×TM3DI32K + TM3DQ16T")
    assert not r.get("isError"), r["content"][0]["text"]
    said = "контроллер TM241CE40R, версия 5.0.8.2; модули: Module_1 (TM3DI32K), Module_2 (TM3DI32K), Module_3 (TM3DQ16T)"
    assert r["structuredContent"]["from"] == said and said in r["content"][0]["text"]
    # the children of the bus are read back from the file, not taken from what the tool says it added
    assert _bus(project) == [("Module_1", "101a 0403"), ("Module_2", "101a 0403"), ("Module_3", "101a 0407")]
    assert "не сверен" not in r["content"][0]["text"] and "hardware_note" not in r["structuredContent"]
    _nothing_left(project)


@pytest.mark.parametrize("controller, named", [
    ("TM241CE40R + TM3DI32K + TM3DIA8", "TM3DIA8"),         # the repository of Machine Expert 2.2 has no device for it
    ("TM241CE40R + TM3XFHSC202G", "в ME 2.2 есть TM3XFHSC202"),  # … and the error names the device it has instead
    ("TM241CE40R + TM3DI32K + TM2DDI8DT", "TM2DDI8DT — модуль TM2"),  # in the ME 2.2 repository, not put on the bus
    ("TM241CE40R + TMC4AI2", "картридж TMC4"),
    ("TM241CE40R + TM3XYZ99 + TM2DDI8DT", "TM3XYZ99: в каталоге оборудования такой модели нет; TM2DDI8DT — модуль TM2"),
    ("TM241CE40R + TM3DI32K + TM3XYZ99", "TM3XYZ99"),       # a module outside the catalog
    ("TM299CE40X + TM3DI32K", "TM299CE40X"),                # a processor outside the catalog, and modules with it
    ("T60S0T + H16DI", "T60S0T"),                           # not Schneider
    ("TM241CE40R + TM241CE40T + TM3DI32K", "TM241CE40T"),   # two processors
    ("TM3DI32K + TM3DQ16T", "TM3DI32K"),                    # no processor at all
])
def test_hardware_that_cannot_go_in_whole_is_one_error_with_the_model(tmp_path, controller, named):
    project, r = _create(tmp_path, controller, **ODD)
    text = r["content"][0]["text"]
    assert r.get("isError") and named in text and "Проект не создан" in text, text
    assert "Ошибок нет" not in text and "structuredContent" not in r
    assert not project.exists()
    _nothing_left(project)


@pytest.mark.parametrize("controller", ["TM241CE40R + TM2DDI8DT", "TM241CE40R + TMC4AI2", "TM241CE40R + TM4ES4"])
def test_a_device_the_repository_has_is_not_called_absent(tmp_path, controller):
    """TM2 / TMC4 / TM4: the answer says why it is not put on the bus, not that there is no such model."""
    project, r = _create(tmp_path, controller, **ODD)
    text = r["content"][0]["text"]
    assert r.get("isError") and "в репозитории ME 2.2 он есть" in text and "такой модели нет" not in text, text
    assert not project.exists()


def test_a_processor_outside_the_catalog_goes_alone_and_the_answer_says_it_was_not_compared(tmp_path):
    project, r = _create(tmp_path, "TM299CE40X", **ODD)
    assert not r.get("isError"), r["content"][0]["text"]
    assert "состав с каталогом не сверен" in r["content"][0]["text"]
    assert "состав с каталогом не сверен" in r["structuredContent"]["hardware_note"]
    assert r["structuredContent"]["from"] == "контроллер TM299CE40X, версия 5.0.8.2" and _bus(project) == []


def test_a_piece_of_a_name_is_not_a_model(tmp_path):
    project, r = _create(tmp_path, "TM241CE")
    text = r["content"][0]["text"]
    assert r.get("isError") and "TM241CE" in text and "нет в репозитории устройств" in text, text
    assert "TM241CE24T/U" in text and "TM241CE40R" in text          # what it looks like, for the agent to name one
    assert not project.exists()
    project, r = _create(tmp_path, "TM241CE24U")                    # kept in the repository as «TM241CE24T/U»
    assert not r.get("isError") and r["structuredContent"]["from"] == "контроллер TM241CE24T/U, версия 5.0.8.2"


def test_nothing_is_picked_out_of_several_devices_under_one_name(tmp_path):
    twin = {"FAKE_ME_DEVICES": json.dumps([["TM241CE40R", "5.0.8.2", 4096, "101a 0799"]])}
    project, r = _create(tmp_path, "TM241CE40R", **twin)
    text = r["content"][0]["text"]
    assert r.get("isError") and "несколько устройств" in text and "101a 0711" in text and "101a 0799" in text, text
    assert not project.exists()


@pytest.mark.parametrize("mode, named", [
    ("none", "нет шины IO_Bus"),                            # the controller has no bus to put a module on
    ("refuse", "Module_1 (TM3DI32K) не встал на шину"),     # the bus throws on the first module
    ("drop", "нужно Module_1, Module_2, стоит Module_1"),   # the bus says nothing and leaves a module out
])
def test_a_bus_that_did_not_take_the_modules_is_an_error_and_no_project(tmp_path, mode, named):
    project, r = _create(tmp_path, WHOLE, FAKE_ME_BUS=mode)
    text = r["content"][0]["text"]
    assert r.get("isError") and named in text and "TM3DI32K" in text and "Проект не создан" in text, text
    assert "Ошибок нет" not in text
    assert not project.exists()
    _nothing_left(project)


@pytest.mark.parametrize("controller, env", [
    ("ПЛК-которого-нет", {}),                               # the repository has no such controller
    ("TM241CE40R + TM3DIA8", {}),                           # refused before Machine Expert is started
    (WHOLE, {"FAKE_ME_BUS": "refuse"}),                     # fails with the new project half made
    (WHOLE, {"FAKE_ME_BUS": "drop"}),
])
def test_a_failed_job_leaves_the_file_that_was_there_byte_for_byte(tmp_path, controller, env):
    project, made = _create(tmp_path, "TM241CE40R")
    assert not made.get("isError")
    before = _sha(project)
    _, r = _create(tmp_path, controller, overwrite=True, **env)
    assert r.get("isError"), r["content"][0]["text"]
    assert _sha(project) == before
    _nothing_left(project)


def test_a_whole_project_takes_the_place_of_the_old_file(tmp_path):
    project, _ = _create(tmp_path, "TM241CE40R")
    before = _sha(project)
    _, r = _create(tmp_path, WHOLE)
    assert r.get("isError") and "уже есть" in r["content"][0]["text"] and _sha(project) == before     # no overwrite
    _, r = _create(tmp_path, WHOLE, overwrite=True)
    assert not r.get("isError") and _sha(project) != before
    assert [name for name, _ in _bus(project)] == ["Module_1", "Module_2"]
    _nothing_left(project)


def test_a_folder_with_a_ladder_block_is_refused_with_the_name_of_the_file(tmp_path):
    project, made = _create(tmp_path, "TM241CE40R")
    before = _sha(project)
    src = tmp_path / "plc"
    (src / "Pump.st").write_text(LADDER, encoding="utf-8")
    assert mesrc.ladder_files(mesrc.load_dir(str(src))) == ["Pump.st"]
    new = tmp_path / "out" / "Ladder.project"
    r = _server(tmp_path, [("me_create", {"src_dir": str(src), "out_file": str(new), "controller": "TM241CE40R"}),
                           ("me_update", {"file": str(project), "src_dir": str(src)}),
                           ("me_build", {"file": str(project), "src_dir": str(src)})], **ONE)
    for refused in r[:2]:
        text = refused["content"][0]["text"]
        assert refused.get("isError") and "Pump.st" in text and "{LD}" in text and "plc_project_build" in text, text
    assert not new.exists() and _sha(project) == before
    # the folder is still read for a build: a cabinet on LD is put together by plc-kit and compiled by me_build
    assert not r[2].get("isError") and r[2]["structuredContent"]["build"]["verdict"] == "clean"


def test_a_ladder_marker_that_is_not_a_block_is_not_a_ladder(tmp_path):
    src = _src(tmp_path)
    assert mesrc.ladder_files(mesrc.load_dir(str(src))) == []
    (src / "Note.st").write_text("PROGRAM Note\nVAR\nEND_VAR\n\n// the block {LD} is closed by {/LD}\n;\n", encoding="utf-8")
    (src / "Open.st").write_text("PROGRAM Open\nVAR\nEND_VAR\n\n{LD}\n;\n", encoding="utf-8")
    assert mesrc.ladder_files(mesrc.load_dir(str(src))) == []


def test_the_texts_of_the_tool_say_the_same_about_the_modules():
    tools = _server_tools()
    create = next(t for t in tools if t["name"] == "me_create")
    told = create["description"] + create["inputSchema"]["properties"]["controller"]["description"]
    assert "ошибка" in told and "Module_1" in told
    doc = (SEED / "TOOL.md").read_text(encoding="utf-8")
    for old in ("конфигурацию модулей скрипт не создаёт", "их добавляет инженер"):
        assert old not in doc
    assert "состав с каталогом не сверен" in doc and "{LD}" in doc


def _server_tools() -> list:
    import subprocess
    import sys
    lines = [json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}),
             json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})]
    out = subprocess.run([sys.executable, str(SEED / "server.py")], input="\n".join(lines) + "\n", capture_output=True,
                         text=True, timeout=60, encoding="utf-8").stdout.splitlines()
    return json.loads(out[1])["result"]["tools"]
