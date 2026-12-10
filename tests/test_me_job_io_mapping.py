"""me_create / me_update write the variables of the program onto the channels of the controller and its TM3 modules.

plc_generate leaves io_map.json next to the ST files: one row per channel — {device, channel, variable, …}, the
device named as in the tree of the project (DI, DQ, Module_1 …), the channel as on the «I/O mapping» tab (I0, Q3,
IW0). The job script gives each channel «Application.<variable>» as an existing variable — the way the projects of
the company bind them (Application.x0_0 on DI.I0, Application.x5_1 on Module_5.I1) — and reads it back. A device, a
channel or a mapping that is not there fails the job, and the file that was there stays.

There is no Machine Expert here: `tests/fake_machine_expert.py` shows the rows of the tab the way the CODESYS
documentation describes the scripting interface (connectors → host_parameters → sub_elements → io_mapping). That it is
so in the real program is for the engineer's checklist on a computer with Machine Expert.
"""
import hashlib
import json

import pytest

from tests.test_hub_seed_machine_expert import _server, _src  # the import puts the tool on sys.path

ONE = {"SYSAI_ME_PERSIST": "0"}
WHOLE = "TM241CE40R + TM3DI32K + TM3DQ16T"
ROWS = [  # as plc_generate writes them: the extra fields are carried and not needed
    {"device": "DI", "channel": "I0", "variable": "IO.x_DI_I0", "signal": "M1.start", "direction": "in", "type": "BOOL"},
    {"device": "Module_1", "channel": "I17", "variable": "IO.x_Module_1_I17", "direction": "in"},
    {"device": "Module_2", "channel": "Q3", "variable": "IO.y_Module_2_Q3", "direction": "out"},
    {"device": "DQ", "channel": "Q0", "variable": "IO.y_DQ_Q0", "direction": "out"},
]


def _folder(tmp_path, rows):
    src = _src(tmp_path)
    (src / "io_map.json").write_text(json.dumps(rows) if not isinstance(rows, str) else rows, encoding="utf-8")
    return src


def _create(tmp_path, rows, project=None, overwrite=False, **env):
    src = _folder(tmp_path, rows)
    project = project or tmp_path / "out" / "Line.project"
    args = {"src_dir": str(src), "out_file": str(project), "controller": WHOLE, "overwrite": overwrite}
    return project, _server(tmp_path, [("me_create", args)], **ONE, **env)[0]


def _update(tmp_path, project, rows, **env):
    src = _folder(tmp_path, rows)
    return _server(tmp_path, [("me_update", {"src_dir": str(src), "file": str(project)})], **ONE, **env)[0]


def _io(project) -> dict:
    """{(device, channel): (variable, existing)} read back from the project file of the stand-in."""
    out = {}

    def walk(nodes):
        for n in nodes:
            for ch, row in (n["data"].get("io") or {}).items():
                out[(n["name"], ch)] = (row.get("variable"), row.get("existing"))
            walk(n["kids"])
    walk(json.loads(project.read_text(encoding="utf-8"))["kids"])
    return out


def _sha(path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_the_variables_stand_on_the_channels_of_the_controller_and_the_modules(tmp_path):
    project, r = _create(tmp_path, ROWS)
    text = r["content"][0]["text"]
    assert not r.get("isError"), text
    assert "Module_1 (TM3DI32K), Module_2 (TM3DQ16T)" in text
    assert "привязано переменных 4" in text and "Заменены" not in text
    # read back from the file, not taken from what the tool says it wrote
    assert _io(project) == {
        ("DI", "I0"): ("Application.IO.x_DI_I0", True),
        ("Module_1", "I17"): ("Application.IO.x_Module_1_I17", True),
        ("Module_2", "Q3"): ("Application.IO.y_Module_2_Q3", True),
        ("DQ", "Q0"): ("Application.IO.y_DQ_Q0", True),
    }
    assert r["structuredContent"]["io"]["mapped"][0] == "DI.I0 = Application.IO.x_DI_I0"
    assert r["structuredContent"]["build"]["verdict"] == "clean"


def test_a_folder_without_io_map_makes_the_project_as_before(tmp_path):
    src = _src(tmp_path)
    project = tmp_path / "out" / "Line.project"
    r = _server(tmp_path, [("me_create", {"src_dir": str(src), "out_file": str(project), "controller": WHOLE})], **ONE)[0]
    assert not r.get("isError") and "io" not in r["structuredContent"] and _io(project) == {}
    assert "Каналы входов-выходов" not in r["content"][0]["text"]


@pytest.mark.parametrize("rows, env, said", [
    (ROWS + [{"device": "Module_9", "channel": "I0", "variable": "IO.x9"}], {}, "нет устройства Module_9"),
    (ROWS + [{"device": "DI", "channel": "I99", "variable": "IO.x99"}], {}, "нет канала I99"),
    ([{"device": "DQ", "channel": "Q1", "variable": "IO.q1", "direction": "in"}], {}, "канал DQ.Q1 — выход"),
    (ROWS, {"FAKE_ME_IO": "refuse"}, "не записалась переменная Application.IO.x_DI_I0"),
    (ROWS, {"FAKE_ME_IO": "lost"}, "привязка не сохранилась"),
    (ROWS, {"FAKE_ME_IO": "new"}, "создаёт новую переменную"),
    (ROWS, {"FAKE_ME_IO": "none"}, "не видно ни одного канала"),
])
def test_a_channel_that_cannot_be_bound_makes_no_project(tmp_path, rows, env, said):
    project, r = _create(tmp_path, rows, **env)
    text = r["content"][0]["text"]
    assert r.get("isError") and said in text and "Проект не создан" in text, text
    assert "Ошибок нет" not in text and not project.exists()
    assert not (project.parent / ".sysai").exists()


def test_a_failed_binding_leaves_the_old_file_as_it_was(tmp_path):
    project, r = _create(tmp_path, ROWS)
    assert not r.get("isError")
    before = _sha(project)
    _, r = _create(tmp_path, ROWS + [{"device": "DI", "channel": "I99", "variable": "IO.x99"}], project=project,
                   overwrite=True)
    assert r.get("isError") and _sha(project) == before
    r = _update(tmp_path, project, [{"device": "Module_7", "channel": "I0", "variable": "IO.x7"}])
    text = r["content"][0]["text"]
    assert r.get("isError") and "нет устройства Module_7" in text and "Проект не изменён" in text, text
    assert _sha(project) == before


def test_an_update_rebinds_and_says_what_was_there(tmp_path):
    project, r = _create(tmp_path, ROWS)
    assert not r.get("isError")
    r = _update(tmp_path, project, [{"device": "DI", "channel": "I0", "variable": "IO.x_start"}])
    text = r["content"][0]["text"]
    assert not r.get("isError"), text
    assert "привязано переменных 1" in text and "DI.I0: было Application.IO.x_DI_I0" in text
    io = _io(project)
    assert io[("DI", "I0")] == ("Application.IO.x_start", True) and io[("DQ", "Q0")] == ("Application.IO.y_DQ_Q0", True)


def test_a_variable_already_named_with_the_application_is_not_named_twice(tmp_path):
    project, r = _create(tmp_path, [{"device": "DI", "channel": "Bit2", "variable": "Application.x0_2"}])
    assert not r.get("isError"), r["content"][0]["text"]
    assert _io(project) == {("DI", "I2"): ("Application.x0_2", True)}          # found by its identifier Bit2


def test_without_the_flag_the_binding_is_written_and_the_answer_warns(tmp_path):
    project, r = _create(tmp_path, ROWS[:1], FAKE_ME_IO="noflag")
    text = r["content"][0]["text"]
    assert not r.get("isError"), text
    assert _io(project) == {("DI", "I0"): ("Application.IO.x_DI_I0", None)}
    assert "maps_to_existing_variable" in text


@pytest.mark.parametrize("rows, said", [
    ("{not json", "io_map.json не читается"),
    ({"device": "DI"}, "нужен список привязок"),
    ([{"device": "DI", "channel": "I0"}], "нужны device, channel и variable"),
    ([{"device": "DI", "channel": " I0", "variable": "IO.a"}], "без пробелов по краям"),
    ([{"device": "DI", "channel": "I0", "variable": "IO.a"}, {"device": "DI", "channel": "I0", "variable": "IO.b"}],
     "на канале DI.I0 две переменные"),
    ([{"device": "DI", "channel": "I0", "variable": "IO.a"}, {"device": "DI", "channel": "I1", "variable": "IO.a"}],
     "переменная IO.a на двух каналах"),
    ([{"device": "DI", "channel": "I0", "variable": "IO.a", "direction": "inout"}], "нужно in или out"),
])
def test_an_io_map_that_is_not_whole_stops_before_machine_expert(tmp_path, rows, said):
    project, r = _create(tmp_path, rows)
    text = r["content"][0]["text"]
    assert r.get("isError") and said in text and "Проект не создан" in text, text
    assert not project.exists() and not (tmp_path / "work").exists()


def test_what_plc_generate_writes_is_bound_whole_by_me_create(tmp_path):
    """The chain as the agent runs it: the specification → plc_generate (ST, project.json with the controller and its
    modules, io_map.json) → me_create with nothing but the folder. Every channel of the generator stands on its
    module, read back from the file."""
    from tests.test_hub_seed_plc_gen import _spec, _write, plcgen

    spec = _spec()
    spec["project"]["controller"] = "TM241CE40R + 5×TM3DI32K"      # the controller the stand-in's repository holds
    file, out = _write(tmp_path, spec)
    rows = plcgen.generate(str(file), str(out))["io_map"]
    assert len(rows) == 11 and {r["device"] for r in rows} == {"DI", "DQ", "Module_5"}
    project = tmp_path / "out" / "Line.project"
    r = _server(tmp_path, [("me_create", {"src_dir": str(out), "out_file": str(project)})], **ONE)[0]
    text = r["content"][0]["text"]
    assert not r.get("isError"), text
    assert "Module_5 (TM3DI32K)" in text and "привязано переменных 11" in text
    assert _io(project) == {(row["device"], row["channel"]): ("Application." + row["variable"], True) for row in rows}
