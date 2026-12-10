"""OD-1, item 3, the side of machine-expert: a clean build leaves a record next to the project file.

    plc/Line.project.build.json   {"file", "sha256", "at", "source": "me_build", "verdict": "clean", "errors", "warnings"}

Before, nothing was written about a clean build: the tool said «Отметь этап build», and the stage was closed by the
word of the agent. Now `me_build`, `me_create`, `me_update` and building `me_online` calls write the record when the verdict is `clean` and remove
the one that was there when it is not. plc-kit reads it (tests/test_plc_build_evidence.py).

There is no Machine Expert here: `tests/fake_machine_expert.py` stands in for it. These tests prove what the tool
writes after an answer it took for a clean build, not that Machine Expert leaves the file as the tool hashed it.
"""
import hashlib
import json
import subprocess
import sys

import pytest

from tests.test_hub_seed_machine_expert import BAD_MAIN, MAIN, SEED, _env, _server, _src  # puts the tool on sys.path
import merecord  # noqa: E402

ONE = {"SYSAI_ME_PERSIST": "0"}          # a program per job: every call takes the FAKE_ME_BUILD of its own
WARN_MAIN = MAIN + "\n// TODO"           # the stand-in calls a line with TODO a warning


def _sha(path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _create(tmp_path, main=MAIN, **env):
    """(the ST folder, the project file, the answer of me_create)."""
    src = _src(tmp_path, main)
    project = tmp_path / "out" / "Line.project"
    made = _server(tmp_path, [("me_create", {"src_dir": str(src), "out_file": str(project)})], **ONE, **env)[0]
    return src, project, made


def _record(project) -> dict:
    return json.loads((project.parent / (project.name + ".build.json")).read_text(encoding="utf-8"))


def test_a_clean_me_create_writes_the_record_of_the_file_it_saved(tmp_path):
    _, project, made = _create(tmp_path)
    path = project.parent / "Line.project.build.json"
    assert merecord.path_of(str(project)) == str(path) and path.is_file()
    rec = _record(project)
    assert sorted(rec) == ["at", "errors", "file", "sha256", "source", "verdict", "warnings"]
    assert (rec["file"], rec["source"], rec["verdict"], rec["errors"], rec["warnings"]) == \
        ("Line.project", "me_build", "clean", 0, 0)
    assert rec["sha256"] == _sha(project)                       # the bytes that lie on the disk after the job
    assert rec["at"][10] == "T" and rec["at"][-6] in "+-"       # local time with its offset
    text, said = made["content"][0]["text"], made["structuredContent"]["record"]
    assert f"Запись о чистой сборке сделана: {path}" in text
    assert "plc_stage_update" not in text.split("Запись о чистой сборке")[0] and "Отметь этап" not in text
    assert said["written"] is True and said["path"] == str(path) and said["sha256"] == rec["sha256"]


def test_me_build_writes_the_record_and_counts_the_warnings(tmp_path):
    src, project, _ = _create(tmp_path, WARN_MAIN)
    (project.parent / "Line.project.build.json").unlink()
    r = _server(tmp_path, [("me_build", {"file": str(project)})], **ONE)[0]          # no ST folder: the file is enough
    rec = _record(project)
    assert (rec["verdict"], rec["errors"], rec["warnings"], rec["sha256"]) == ("clean", 0, 1, _sha(project))
    assert "Запись о чистой сборке сделана" in r["content"][0]["text"] and r["structuredContent"]["record"]["written"]


def test_me_build_is_not_marked_read_only(tmp_path):
    """It writes the round count of the folder and now the record: a tool that writes files is not a read-only one."""
    lines = [json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}),
             json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})]
    out = subprocess.run([sys.executable, str(SEED / "server.py")], input="\n".join(lines) + "\n", env=_env(tmp_path),
                         capture_output=True, text=True, timeout=60, encoding="utf-8").stdout.splitlines()
    tools = {t["name"]: t for t in json.loads(out[1])["result"]["tools"]}
    assert tools["me_build"]["annotations"]["readOnlyHint"] is False
    assert tools["me_build"]["annotations"]["destructiveHint"] is False
    assert ".build.json" in tools["me_build"]["description"]
    assert tools["me_find"]["annotations"]["readOnlyHint"] is True        # the ones that only read stay so


def test_a_build_with_errors_removes_the_record_and_the_fixed_one_writes_it_again(tmp_path):
    src, project, _ = _create(tmp_path)
    path = project.parent / "Line.project.build.json"
    first = _record(project)
    (src / "Main.st").write_text(BAD_MAIN + "\n", encoding="utf-8")
    update = [("me_update", {"file": str(project), "src_dir": str(src)})]
    r = _server(tmp_path, update, **ONE)[0]
    assert r["structuredContent"]["build"]["verdict"] == "errors" and not path.exists()
    assert r["structuredContent"]["record"] == {"path": str(path), "written": False}
    (src / "Main.st").write_text(WARN_MAIN + "\n", encoding="utf-8")
    r = _server(tmp_path, update, **ONE)[0]
    rec = _record(project)
    assert rec["sha256"] == _sha(project) != first["sha256"] and rec["warnings"] == 1      # the file is another one now
    assert "Запись о чистой сборке сделана" in r["content"][0]["text"]


@pytest.mark.parametrize("mode", ["cancelled", "unread"])
def test_an_unconfirmed_build_removes_the_record_and_writes_none(tmp_path, mode):
    src, project, _ = _create(tmp_path)
    path = project.parent / "Line.project.build.json"
    assert path.is_file()
    r = _server(tmp_path, [("me_build", {"file": str(project), "src_dir": str(src)})], FAKE_ME_BUILD=mode, **ONE)[0]
    text = r["content"][0]["text"]
    assert r["structuredContent"]["build"]["verdict"] == "unconfirmed" and r.get("isError") is True
    assert not path.exists() and "Запись о чистой сборке сделана" not in text


def test_a_build_that_is_not_clean_and_had_no_record_says_nothing_about_one(tmp_path):
    _, project, made = _create(tmp_path, BAD_MAIN)
    assert not (project.parent / "Line.project.build.json").exists()
    assert "запись" not in made["content"][0]["text"].lower()
    assert made["structuredContent"]["record"] == {"path": str(project) + ".build.json", "written": False}


def test_a_record_that_could_not_be_written_is_said_and_is_not_there(tmp_path):
    """The folder does not take the record (here its name is held by a folder that is not empty): the build was
    clean, the record is not made, and the answer says both — without a record the stage does not close."""
    held = tmp_path / "out" / "Line.project.build.json"
    (held.parent / (held.name + ".tmp")).mkdir(parents=True)
    _, project, made = _create(tmp_path)
    text, said = made["content"][0]["text"], made["structuredContent"]["record"]
    assert made["structuredContent"]["build"]["verdict"] == "clean"
    assert "Сборка чистая, запись не сделана:" in text and "Запись о чистой сборке сделана" not in text
    assert said["written"] is False and said["error"] and not held.exists()



def test_a_record_that_could_not_be_removed_is_said(tmp_path):
    """A record of a clean build left next to a file that did not build is the one thing that may not go by in
    silence: the stage would close on it."""
    held = tmp_path / "out" / "Line.project.build.json"
    (held / "x").mkdir(parents=True)
    _, project, made = _create(tmp_path, BAD_MAIN)
    assert made.get("isError") and "Сборка не начата" in made["content"][0]["text"]
    assert not project.exists()


def test_the_record_is_only_of_a_clean_build(tmp_path):
    project = tmp_path / "Line.project"
    project.write_bytes(b"x")
    for build in ({"verdict": "errors"}, {"verdict": "unconfirmed"}, {"ok": True}):
        with pytest.raises(ValueError):
            merecord.write(str(project), build)
    assert not (tmp_path / "Line.project.build.json").exists()
    assert merecord.drop(str(project)) is False


@pytest.mark.parametrize("online", [
    {"simulation": True},
    {"download": True, "confirm": True, "node": "M241-Line1"},
], ids=["simulation", "download"])
def test_me_online_clean_build_writes_current_record(tmp_path, online):
    _, project, _ = _create(tmp_path)
    before = _record(project)
    # Change the project without building, so a stale receipt cannot pass the check.
    data = json.loads(project.read_text(encoding="utf-8"))
    project.write_text(json.dumps(data) + "\n", encoding="utf-8")
    r = _server(tmp_path, [("me_online", {"file": str(project), **online})], **ONE)[0]
    assert not r.get("isError")
    res = r["structuredContent"]
    assert res["logged_in"] and res["downloaded"] and res["build"]["verdict"] == "clean"
    assert res["download_verification"] == "unknown"
    assert "connection" not in res and "connection_observation" not in res
    text = r["content"][0]["text"]
    assert "перенос не подтверждён" in text and "проект загружен" not in text
    assert res["record"]["written"] is True
    assert res["record"]["sha256"] == _record(project)["sha256"] == _sha(project) != before["sha256"]


def test_me_online_read_only_preserves_current_record(tmp_path):
    _, project, _ = _create(tmp_path)
    sidecar = project.with_name(project.name + ".build.json")
    before = sidecar.read_bytes(), sidecar.stat().st_mtime_ns
    r = _server(tmp_path, [("me_online", {"file": str(project), "node": "M241-Line1", "read": ["GVL.SP_1"]})],
                FAKE_ME_BUILD="cancelled", **ONE)[0]
    assert not r.get("isError")
    res = r["structuredContent"]
    assert res["logged_in"] and not res["downloaded"] and res["values"]["GVL.SP_1"]["ok"]
    assert res["download_verification"] == "not_requested"
    assert "connection" not in res and "connection_observation" not in res
    assert "build" not in res and "record" not in res
    assert (sidecar.read_bytes(), sidecar.stat().st_mtime_ns) == before
    assert _record(project)["sha256"] == _sha(project)


@pytest.mark.parametrize("mode, verdict", [("cancelled", "unconfirmed"), ("", "errors")])
def test_me_online_removes_the_record_when_its_build_is_not_clean(tmp_path, mode, verdict):
    _, project, _ = _create(tmp_path)
    path = project.with_name(project.name + ".build.json")
    assert path.is_file()
    if verdict == "errors":
        # The fake saves text as JSON. Introduce the fake compiler's error marker before the online build.
        saved = project.read_text(encoding="utf-8")
        assert "step := step + 1;" in saved
        project.write_text(saved.replace("step := step + 1;", "step := @@nope;"), encoding="utf-8")
    r = _server(tmp_path, [("me_online", {"file": str(project), "simulation": True})], FAKE_ME_BUILD=mode, **ONE)[0]
    res = r["structuredContent"]
    assert r.get("isError") is True and res["logged_in"] is False
    assert res["download_verification"] == "unknown"
    assert "connection" not in res and "connection_observation" not in res
    assert res["build"]["verdict"] == verdict and res["record"]["written"] is False
    assert not path.exists()


@pytest.mark.parametrize("job", [{"action": "build"}, {"action": "online", "download": True}],
                         ids=["build", "online-download"])
def test_transport_failure_after_dispatch_cannot_keep_old_record(tmp_path, monkeypatch, job):
    import importlib.util
    spec = importlib.util.spec_from_file_location('me_evidence_server', SEED / 'server.py')
    server = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(server)
    _, project, _ = _create(tmp_path)
    sidecar = project.with_name(project.name + '.build.json')

    def fail(*args):
        assert not sidecar.exists()
        raise server.mehost.HostError('job lost')

    monkeypatch.setattr(server.mehost, 'run', fail)
    with pytest.raises(server.mehost.HostError, match='job lost'):
        server._run({**job, 'file': str(project)}, {})
    assert not sidecar.exists()
