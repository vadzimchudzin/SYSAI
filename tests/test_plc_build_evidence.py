"""OD-1, item 3, the side of plc-kit: the stage «Компиляция» is closed by a record of a clean build, not by a word.

    plc/Line.project.build.json   {"file", "sha256", "at", "source", "verdict": "clean", "errors", "warnings"}

Before, `plc_stage_update {stage: build, state: done}` closed the stage on an empty folder: nothing was compared with
the project file. Now the stage of a cabinet closes only while a record of a clean build of exactly its project file
lies next to it, and a file changed after the record is shown as not compiled whatever `pipeline.json` says.

The record is written by `machine-expert` (tests/test_me_build_record.py) or by the window of the agent when the
engineer presses «Скомпилировалось»; here it is written by the test in the same format. Nothing in these tests says
that a project compiles: they prove what plc-kit accepts as the evidence of it.
"""
import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SEED = Path(__file__).resolve().parent.parent / "hub" / "seed" / "plc-kit"
sys.path.append(str(SEED))
import plcrecord  # noqa: E402
import plcstage  # noqa: E402

AT = "2026-12-08T14:20:11+03:00"


def compiled(project_file: Path, source: str = "me_build", **over) -> Path:
    """Write the record of a clean build of `project_file` the way machine-expert and the window write it."""
    rec = {"file": project_file.name, "sha256": hashlib.sha256(project_file.read_bytes()).hexdigest(), "at": AT,
           "source": source, "verdict": "clean", "errors": 0, "warnings": 3}
    rec.update(over)
    path = project_file.parent / (project_file.name + ".build.json")
    path.write_text(json.dumps(rec, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def _upto_program(root: Path, **facts) -> str:
    d = str(root)
    plcstage.update(d, "materials", "done")
    plcstage.update(d, "decisions", "done", facts=dict({"controller": "TM241CE40R"}, **facts))
    plcstage.update(d, "plc", "done")
    return d


def _project(root: Path, name: str = "plc/Line.project", data: bytes = b"PROJECT-BYTES") -> Path:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def _build(view: dict) -> dict:
    return next(r for r in view["stages"] if r["stage"] == "build")


def _stored(root: Path) -> dict:
    return json.loads((root / "pipeline.json").read_text(encoding="utf-8"))


def test_the_build_is_not_closed_by_a_word(tmp_path):
    """The probe of the research: four calls on an empty folder closed the stages up to the build."""
    d = _upto_program(tmp_path)
    with pytest.raises(plcstage.StageError, match="нет файла проекта контроллера"):
        plcstage.update(d, "build", "done")
    _project(tmp_path)
    with pytest.raises(plcstage.StageError, match=r"plc/Line\.project.*нет записи о чистой сборке"):
        plcstage.update(d, "build", "done", "скомпилировано, ошибок нет")
    assert _stored(tmp_path)["stages"]["build"]["state"] == "todo"
    assert plcstage.update(d)["next"] == "build"
    # the other states are still a word: the agent says where the work is
    assert _build(plcstage.update(d, "build", "problem", "нет Machine Expert на этом ПК"))["state"] == "problem"


def test_a_record_of_a_clean_build_closes_the_stage(tmp_path):
    d = _upto_program(tmp_path)
    compiled(_project(tmp_path))
    row = _build(plcstage.update(d, "build", "done"))
    assert row["state"] == "done"
    assert row["evidence"] == {"state": "fresh", "file": "plc/Line.project", "source": "me_build",
                               "source_title": "проверил инструмент", "at": AT}


def test_the_word_of_the_engineer_is_a_record_too_and_is_signed(tmp_path):
    d = _upto_program(tmp_path)
    compiled(_project(tmp_path), source="engineer")
    ev = _build(plcstage.update(d, "build", "done"))["evidence"]
    assert (ev["source"], ev["source_title"]) == ("engineer", "подтвердил инженер")


@pytest.mark.parametrize("over, state, said", [
    ({"sha256": "0" * 64}, "stale", "изменён после компиляции"),
    ({"verdict": "errors"}, "not_clean", "не о чистой сборке"),
    ({"verdict": "unconfirmed"}, "not_clean", "не о чистой сборке"),
    ({"file": "Other.project"}, "other", "для другого файла"),
    ({"source": "agent"}, "broken", "не читается"),
    ({"sha256": None}, "broken", "не читается"),
])
def test_a_record_that_is_not_of_a_clean_build_of_this_file_closes_nothing(tmp_path, over, state, said):
    d = _upto_program(tmp_path)
    project = _project(tmp_path)
    compiled(project, **over)
    assert plcrecord.check(str(project))["state"] == state
    with pytest.raises(plcstage.StageError, match=r"plc/Line\.project.*" + said):
        plcstage.update(d, "build", "done")


def test_a_record_that_does_not_read_closes_nothing(tmp_path):
    d = _upto_program(tmp_path)
    project = _project(tmp_path)
    (tmp_path / "plc" / "Line.project.build.json").write_text("{not json", encoding="utf-8")
    assert plcrecord.check(str(project))["state"] == "broken"
    with pytest.raises(plcstage.StageError, match="не читается"):
        plcstage.update(d, "build", "done")


def test_a_file_changed_after_the_record_is_shown_as_not_compiled(tmp_path):
    """Computed when read: pipeline.json keeps what was written, the answer shows what stands now."""
    d = _upto_program(tmp_path)
    project = _project(tmp_path)
    compiled(project)
    assert _build(plcstage.update(d, "build", "done"))["state"] == "done"
    project.write_bytes(b"PROJECT-BYTES-EDITED")
    view = plcstage.update(d)
    row = _build(view)
    assert (row["state"], row["note"]) == ("todo", "файл проекта изменён после компиляции")
    assert row["evidence"]["state"] == "stale" and row["evidence"]["file"] == "plc/Line.project"
    assert view["next"] == "build"
    assert _stored(tmp_path)["stages"]["build"]["state"] == "done", "pipeline.json is not rewritten by a reading"
    with pytest.raises(plcstage.StageError, match="изменён после компиляции"):
        plcstage.update(d, "build", "done")
    compiled(project)                      # built again: the same pipeline.json, the stage stands again
    assert _build(plcstage.update(d))["state"] == "done"


def test_two_cabinets_have_two_records(tmp_path):
    """The file of a cabinet is the one with its id as a word of its own in the path — the rule of the window."""
    d = str(tmp_path)
    units = [{"id": "PLC1", "controller": "TM241CE40R"}, {"id": "PLC2", "controller": "T60S0T", "language": "ld"}]
    plcstage.update(d, facts={"units": units})
    plcstage.update(d, "materials", "done")
    plcstage.update(d, "decisions", "done")
    for uid in ("PLC1", "PLC2"):
        plcstage.update(d, "plc", "done", unit=uid)
    one = _project(tmp_path, "plc/Line-PLC1.project", b"ONE")
    two = _project(tmp_path, "hawell/PLC2/Line.gpc", b"TWO")
    _project(tmp_path, "plc/Line-PLC10.project", b"TEN")          # PLC1 does not find PLC10
    compiled(one)
    view = plcstage.update(d, "build", "done", unit="PLC1")
    rows = {u["unit"]: u for u in _build(view)["units"]}
    assert rows["PLC1"]["state"] == "done" and rows["PLC1"]["evidence"]["file"] == "plc/Line-PLC1.project"
    assert rows["PLC2"]["state"] == "todo" and rows["PLC2"]["evidence"]["state"] == "missing"
    assert _build(view)["state"] == "work"
    with pytest.raises(plcstage.StageError, match=r"PLC2.*hawell/PLC2/Line\.gpc.*нет записи"):
        plcstage.update(d, "build", "done", unit="PLC2")          # the record of PLC1 is not the record of PLC2
    compiled(two, source="engineer")
    view = plcstage.update(d, "build", "done", unit="PLC2")
    rows = {u["unit"]: u for u in _build(view)["units"]}
    assert [rows[u]["evidence"]["source"] for u in ("PLC1", "PLC2")] == ["me_build", "engineer"]
    assert _build(view)["state"] == "done"
    one.write_bytes(b"ONE-EDITED")                               # one cabinet goes stale, the other stands
    rows = {u["unit"]: u for u in _build(plcstage.update(d))["units"]}
    assert (rows["PLC1"]["state"], rows["PLC2"]["state"]) == ("todo", "done")
    assert _build(plcstage.update(d))["state"] == "work"


def test_a_cabinet_without_a_file_of_its_own_is_refused_with_the_reason(tmp_path):
    d = str(tmp_path)
    units = [{"id": "PLC1", "controller": "TM241CE40R"}, {"id": "PLC2", "controller": "TM241CE24T"}]
    plcstage.update(d, facts={"units": units})
    plcstage.update(d, "materials", "done")
    plcstage.update(d, "decisions", "done")
    plcstage.update(d, "plc", "done", unit="PLC1")
    compiled(_project(tmp_path, "plc/Line.project"))             # no id of a cabinet in the path
    with pytest.raises(plcstage.StageError, match=r"нет файла проекта шкафа PLC1.*plc/<имя>-PLC1\.project"):
        plcstage.update(d, "build", "done", unit="PLC1")
    compiled(_project(tmp_path, "plc/Line-PLC1.project"))
    compiled(_project(tmp_path, "plc/old/Line_PLC1.project"))
    with pytest.raises(plcstage.StageError, match=r"файлов проекта шкафа PLC1 несколько: plc/Line-PLC1\.project, plc/old/Line_PLC1\.project"):
        plcstage.update(d, "build", "done", unit="PLC1")


def test_one_cabinet_takes_the_named_file_or_the_only_one(tmp_path):
    d = _upto_program(tmp_path)
    compiled(_project(tmp_path, "plc/Line.project"))
    for rel in ("_work/st/Draft.project", "_package/Line/plc/Line.project", "materials/Sample.project"):
        _project(tmp_path, rel, b"NOT-THE-RESULT")               # drafts, the package and the materials are not it
    assert plcrecord.unit_file(d, plcstage.read(d)["facts"]) == "plc/Line.project"
    compiled(_project(tmp_path, "plc/Line_v2.project", b"V2"))
    with pytest.raises(plcstage.StageError, match=r"несколько: plc/Line\.project, plc/Line_v2\.project.*project_file"):
        plcstage.update(d, "build", "done")
    row = _build(plcstage.update(d, "build", "done", facts={"project_file": "plc/Line_v2.project"}))   # named in the same call
    assert row["state"] == "done" and row["evidence"]["file"] == "plc/Line_v2.project"
    with pytest.raises(plcstage.StageError, match="такого файла нет"):
        plcstage.update(d, "build", "done", facts={"project_file": "plc/Gone.project"})


def test_writing_the_pipeline_neither_makes_nor_harms_a_record(tmp_path):
    """The record is a file of its own: read() and _save go past it, and no field of pipeline.json stands in for it."""
    d = _upto_program(tmp_path)
    record = compiled(_project(tmp_path))
    before = record.read_bytes()
    plcstage.update(d, "build", "done", "ошибок 0, предупреждений 3")
    plcstage.update(d, "build", "work")
    plcstage.update(d, "build", "done")
    plcstage.note_model(d, {"tier": "strong", "stage": "hmi", "reason": "экраны"})
    assert record.read_bytes() == before
    stored = _stored(tmp_path)
    assert set(stored["stages"]["build"]) == {"state", "note", "updated"}
    assert "sha256" not in json.dumps(stored) and "evidence" not in json.dumps(stored)
    record.unlink()                                             # a record put into pipeline.json by hand is not one
    stored["stages"]["build"]["evidence"] = {"state": "fresh", "file": "plc/Line.project", "source": "me_build"}
    (tmp_path / "pipeline.json").write_text(json.dumps(stored, ensure_ascii=False), encoding="utf-8")
    row = _build(plcstage.update(d))
    assert row["state"] == "todo" and row["evidence"]["state"] == "missing"
    with pytest.raises(plcstage.StageError, match="нет такого поля"):
        plcstage.update(d, "build", "done", facts={"build_record": {"verdict": "clean"}})


def _server(calls):
    lines = [{"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": {}}, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}]
    lines += [{"jsonrpc": "2.0", "id": 10 + i, "method": "tools/call", "params": {"name": n, "arguments": a}}
              for i, (n, a) in enumerate(calls)]
    out = subprocess.run([sys.executable, str(SEED / "server.py")], input="\n".join(json.dumps(x) for x in lines) + "\n",
                         capture_output=True, text=True, timeout=60, encoding="utf-8").stdout.splitlines()
    return [json.loads(x) for x in out]


def test_plc_stage_update_has_no_argument_that_makes_a_record(tmp_path):
    d = str(tmp_path)
    calls = [("plc_stage_update", {"project_dir": d, "stage": s, "state": "done"}) for s in ("materials", "decisions", "plc", "build")]
    replies = _server(calls)
    tool = next(t for t in replies[1]["result"]["tools"] if t["name"] == "plc_stage_update")
    assert sorted(tool["inputSchema"]["properties"]) == ["facts", "note", "project_dir", "stage", "state", "unit"]
    assert "запис" in tool["description"] and ".build.json" in tool["description"]
    last = replies[-1]["result"]
    assert last.get("isError") and "нет файла проекта контроллера" in last["content"][0]["text"]
    assert _stored(tmp_path)["stages"]["build"]["state"] == "todo"
    compiled(_project(tmp_path))
    ok = _server([("plc_stage_update", {"project_dir": d, "stage": "build", "state": "done"})])[-1]["result"]
    assert not ok.get("isError") and _build(json.loads(ok["content"][0]["text"]))["evidence"]["state"] == "fresh"


def test_the_file_of_a_cabinet_is_found_by_the_rule_of_the_window():
    """plcrecord repeats lib/apps.js (unitFiles, formatOfUnit): the folders passed by, the depth, the program by model."""
    js = (SEED.parent.parent.parent / "agents" / "desktop" / "lib" / "apps.js").read_text(encoding="utf-8")
    import re
    skip = re.search(r"const SKIP = new Set\(\[([^\]]+)\]\)", js).group(1)
    assert tuple(re.findall(r"'([^']+)'", skip)) == plcrecord.SKIP_DIRS
    assert f"walk(dir, {plcrecord.DEPTH});" in js
    assert f"/{plcrecord.HAIWELL}/i.test(c)) return 'hawell'" in js
    assert f"/{plcrecord.SCHNEIDER}/i.test(c)) return 'me'" in js
    assert plcrecord.program_of({"controller": "T60S0T"}) == "haiwell_happy"
    assert plcrecord.program_of({"controller": "TM241CE40R + TM3DI32K"}) == "machine_expert"
    assert plcrecord.program_of({"controller": "T60S0T", "program": "machine_expert"}) == "machine_expert"
    assert plcrecord.program_of({"controller": "S7-1200"}) == ""


# ------------------------------------------------------------------------------ the window and plc-kit read alike
DESKTOP = SEED.parent.parent.parent / "agents" / "desktop"
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(not NODE, reason="нет node: запись окна агента (lib/buildrecord.js) запустить нечем")


def _window(call: str, project_dir: Path, facts: dict, unit: str = "") -> dict:
    """lib/buildrecord.js of the window of the agent: `evidence` (what it shows) or `confirm` (the button)."""
    script = ("const b = require('./lib/buildrecord'); const [call, dir, facts, unit] = JSON.parse(process.argv[1]);"
              "let out; try { out = { ok: b[call](dir, facts, unit) }; }"
              " catch (err) { out = { error: err.message, record: err instanceof b.RecordError }; }"
              "process.stdout.write(JSON.stringify(out));")
    run = subprocess.run([NODE, "-e", script, json.dumps([call, str(project_dir), facts, unit])], cwd=str(DESKTOP),
                         capture_output=True, text=True, timeout=60, encoding="utf-8")
    assert run.returncode == 0, run.stderr
    return json.loads(run.stdout)


@needs_node
def test_the_button_of_the_engineer_writes_a_record_plc_kit_accepts(tmp_path):
    """«Скомпилировалось» in the window (lib/buildrecord.js confirm) -> plc_stage_update build done is accepted."""
    d = _upto_program(tmp_path)
    project = _project(tmp_path)
    with pytest.raises(plcstage.StageError, match="нет записи о чистой сборке"):
        plcstage.update(d, "build", "done")
    said = _window("confirm", tmp_path, {"controller": "TM241CE40R"})["ok"]
    assert (said["project"], said["path"], said["source"]) == ("plc/Line.project", "plc/Line.project.build.json", "engineer")
    stored = json.loads((tmp_path / "plc" / "Line.project.build.json").read_text(encoding="utf-8"))
    assert stored["sha256"] == hashlib.sha256(project.read_bytes()).hexdigest()
    assert plcrecord.check(str(project))["state"] == "fresh"
    row = _build(plcstage.update(d, "build", "done"))
    assert row["state"] == "done"
    assert (row["evidence"]["source"], row["evidence"]["source_title"]) == ("engineer", "подтвердил инженер")
    assert row["evidence"]["at"] == stored["at"]
    project.write_bytes(b"PROJECT-BYTES-EDITED")                # the word of the engineer goes stale like any record
    assert _build(plcstage.update(d))["evidence"]["state"] == "stale"


@needs_node
def test_the_window_and_plc_kit_say_the_same_about_one_folder(tmp_path):
    """One folder, two readers (plcrecord.py and lib/buildrecord.js): the same file, state, short reason and source."""
    units = [{"id": "PLC1", "controller": "TM241CE40R"}, {"id": "PLC2", "controller": "T60S0T"},
             {"id": "PLC3", "controller": "S7-1200"}]
    many = {"units": units}
    one = {"controller": "TM241CE40R"}
    cases = []

    def case(name, facts, unit=""):
        root = tmp_path / name
        root.mkdir()
        cases.append((name, root, facts, unit))
        return root

    case("no file", one)
    compiled(_project(case("fresh", one)))
    _project(case("missing", one))
    compiled(_project(case("engineer", one)), source="engineer", warnings=None)
    compiled(_project(case("stale", one))).parent.joinpath("Line.project").write_bytes(b"EDITED")
    compiled(_project(case("not clean", one)), verdict="errors")
    compiled(_project(case("other file", one)), file="Other.project")
    compiled(_project(case("unknown source", one)), source="agent")
    (_project(case("not json", one)).parent / "Line.project.build.json").write_text("{not json", encoding="utf-8")
    root = case("two files", one)
    _project(root)
    _project(root, "plc/Old.project")
    compiled(_project(case("named", {"controller": "TM241CE40R", "project_file": "plc/Old.project"}), "plc/Old.project"))
    case("named and absent", {"controller": "TM241CE40R", "project_file": "plc/Gone.project"})
    root = case("cabinet 1", many, "PLC1")
    compiled(_project(root, "plc/Line-PLC1.project"))
    _project(root, "plc/Line-PLC10.project")
    _project(root, "hawell/PLC2/Line.gpc")
    _project(case("cabinet 2 of another program", many, "plc2"), "plc/Line-PLC2.project")
    compiled(_project(case("cabinet 2", many, "plc2"), "hawell/PLC2/Line.gpc"), source="engineer")
    root = case("cabinet twice", many, "PLC1")
    _project(root, "plc/Line-PLC1.project")
    _project(root, "plc/old_PLC1.project")
    case("no such cabinet", many, "PLC9")
    _project(case("cabinet of an unknown program", many, "PLC3"), "plc/Line-PLC3.project")
    # the folders both pass by, and the depth both stop at
    _project(case("drafts only", one), "_work/Line.project")
    _project(case("too deep", one), "a/b/c/d/Line.project")

    states = set()
    for name, root, facts, unit in cases:
        mine = plcrecord.evidence(str(root), facts, unit)
        theirs = _window("evidence", root, facts, unit)["ok"]
        keys = ["unit", "file", "state", "fresh", "short"] + (["source", "source_title", "at"] if mine["fresh"] else [])
        assert {k: theirs.get(k) for k in keys} == {k: mine[k] for k in keys}, name
        if mine["state"] == "no_file":                          # the refusal names the same files in the same words
            assert theirs["reason"] == mine["reason"], name
        states.add(mine["state"])
    assert states == {"no_file", "fresh", "missing", "stale", "not_clean", "other", "broken"}
    js = (DESKTOP / "lib" / "buildrecord.js").read_text(encoding="utf-8")
    for state, (_, short) in plcrecord.REASONS.items():
        assert f"{state}: '{short}'" in js
    for source, title in plcrecord.SOURCES.items():
        assert f"{source}: '{title}'" in js


def test_named_project_must_match_controller_format_and_stay_inside_project(tmp_path):
    root = tmp_path / 'project'
    root.mkdir()
    d = _upto_program(root)
    wrong = _project(root, 'plc/Line.gpc')
    outside = _project(tmp_path, 'Outside.project')
    for path in (wrong, outside):
        compiled(path)
        with pytest.raises(plcstage.StageError, match='не соответствует папке или формату'):
            plcstage.update(d, 'build', 'done', facts={'project_file': str(path)})


def test_named_single_cabinet_refuses_other_cabinet(tmp_path):
    project = _project(tmp_path, 'plc/Line-PLC2.project')
    compiled(project)
    facts = {'units': [{'id': 'PLC1', 'controller': 'TM241CE40R'}], 'project_file': 'plc/Line-PLC2.project'}
    assert plcrecord.evidence(str(tmp_path), facts)['state'] == 'no_file'


@pytest.mark.parametrize('bad', [{'source': []}, {'source': {}}, {'sha256': 'not-a-digest'}])
def test_malformed_sidecar_fields_return_broken(tmp_path, bad):
    project = _project(tmp_path)
    compiled(project, **bad)
    assert plcrecord.check(str(project))['state'] == 'broken'


@pytest.mark.parametrize("ids", [("PLC1", "plc1"), ("PLC1", "")])
def test_resolver_rejects_ambiguous_cabinet_identity(tmp_path, ids):
    facts = {"units": [{"id": uid, "controller": "TM241CE40T"} for uid in ids]}
    with pytest.raises(plcrecord.RecordError):
        plcrecord.unit_file(str(tmp_path), facts, "PLC1")
