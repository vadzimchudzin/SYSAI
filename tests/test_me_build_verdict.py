"""OD-1, item 1: a build is `clean`, `errors` or `unconfirmed`, and only `clean` is «no errors».

Before, build() knew two outcomes: there are messages of the level `error`, or there are none. A build cut off before
its first message, messages that did not read and a message of a severity the script does not know all fell into the
second one: `ok: true`, «ошибок 0», the round count of the folder wiped, and `me_online` went on into the controller.

There is no Machine Expert here. `tests/fake_machine_expert.py` stands in for it, and FAKE_ME_BUILD tells it how its
build goes wrong; how the real program behaves in these cases nobody here has seen (the engineer's checklist asks).
So these tests prove what the tool does with an answer it does not understand, not what Machine Expert answers."""
import json

import pytest

from tests.test_hub_seed_machine_expert import BAD_MAIN, MAIN, _env, _server, _src  # the import puts the tool on sys.path
import mefix  # noqa: E402
import mehost  # noqa: E402

ONE = {"SYSAI_ME_PERSIST": "0"}          # a program per job: every call takes the FAKE_ME_BUILD of its own
UNCONFIRMED = {                          # the mode of the stand-in → what the reason names
    "cancelled": "компиляция прервалась",
    "unread": "сообщения категории «Build» не прочитаны",
    "no-categories": "список категорий сообщений не прочитан",
    "odd": "важность, которой скрипт не знает",
}


def _project(tmp_path, main=MAIN):
    """(the ST folder, the project file, the answer of me_create) with a build that was read to the end."""
    src = _src(tmp_path, main)
    project = tmp_path / "out" / "Line.project"
    made = _server(tmp_path, [("me_create", {"src_dir": str(src), "out_file": str(project)})], **ONE)[0]
    return src, project, made


def _build(tmp_path, src, project, **env):
    return _server(tmp_path, [("me_build", {"file": str(project), "src_dir": str(src)})], **ONE, **env)[0]


def test_a_build_read_to_the_end_without_errors_is_clean(tmp_path):
    src, project, made = _project(tmp_path)
    build = made["structuredContent"]["build"]
    assert (build["verdict"], build["ok"], build["reason"]) == ("clean", True, "")
    r = _build(tmp_path, src, project)
    assert r["structuredContent"]["build"]["verdict"] == "clean" and not r.get("isError")
    assert "ошибок 0" in r["content"][0]["text"]


def test_a_build_with_an_error_says_errors(tmp_path):
    src, project, made = _project(tmp_path, BAD_MAIN)
    build = made["structuredContent"]["build"]
    assert (build["verdict"], build["ok"], build["counts"]["error"]) == ("errors", False, 1)
    r = _build(tmp_path, src, project)
    assert r["structuredContent"]["build"]["verdict"] == "errors" and "ОШИБКА Main.st:7" in r["content"][0]["text"]


def test_an_error_that_was_read_is_an_error_whatever_else_went_wrong(tmp_path):
    """The list of the categories did not read, the build category did, and there is an error in it: `errors`."""
    src, project, _ = _project(tmp_path, BAD_MAIN)
    r = _build(tmp_path, src, project, FAKE_ME_BUILD="no-categories")
    build = r["structuredContent"]["build"]
    assert build["verdict"] == "errors" and build["counts"]["error"] == 1
    assert any(UNCONFIRMED["no-categories"] in n for n in build["notes"])       # and what went wrong is still told
    assert UNCONFIRMED["no-categories"] in r["content"][0]["text"]


@pytest.mark.parametrize("mode", sorted(UNCONFIRMED))
def test_a_build_nobody_saw_end_is_unconfirmed(tmp_path, mode):
    src, project, _ = _project(tmp_path)
    r = _build(tmp_path, src, project, FAKE_ME_BUILD=mode)
    build, text = r["structuredContent"]["build"], r["content"][0]["text"]
    assert (build["verdict"], build["ok"]) == ("unconfirmed", False) and UNCONFIRMED[mode] in build["reason"]
    assert r.get("isError") is True and "не подтверждена" in text and UNCONFIRMED[mode] in text
    assert "ошибок 0" not in text and "ошибок нет" not in text.lower()


@pytest.mark.parametrize("mode", ["cancelled", "unread"])
def test_me_create_does_not_call_an_unconfirmed_build_clean(tmp_path, mode):
    src = _src(tmp_path)
    r = _server(tmp_path, [("me_create", {"src_dir": str(src), "out_file": str(tmp_path / "out" / "Line.project")})],
                FAKE_ME_BUILD=mode, **ONE)[0]
    build, text = r["structuredContent"]["build"], r["content"][0]["text"]
    assert build["verdict"] == "unconfirmed" and r.get("isError") is True and UNCONFIRMED[mode] in text
    assert "ошибок 0" not in text and "ошибок нет" not in text.lower() and "plc_stage_update" not in text


def test_an_unconfirmed_build_leaves_the_round_count_of_the_folder(tmp_path):
    src, project, made = _project(tmp_path, BAD_MAIN)
    state = src / mefix.STATE
    before = state.read_bytes()
    assert json.loads(before)["round"] == 1 and made["structuredContent"]["build"]["loop"]["round"] == 1
    r = _build(tmp_path, src, project, FAKE_ME_BUILD="cancelled")
    assert r["structuredContent"]["build"]["verdict"] == "unconfirmed" and "loop" not in r["structuredContent"]["build"]
    assert state.read_bytes() == before
    # the build after it is the second round of the same errors: the cut-off one neither ended the loop nor counted
    again = _build(tmp_path, src, project)["structuredContent"]["build"]["loop"]
    assert again == {"round": 2, "before": 1, "now": 1, "same": True, "stop": True}


def test_the_round_count_ends_only_on_a_clean_build(tmp_path):
    err = {"object": "Main", "code": "C0046", "text": "x"}
    assert mefix.track(str(tmp_path), {"verdict": "errors", "errors": [err]})["round"] == 1
    kept = (tmp_path / mefix.STATE).read_bytes()
    assert mefix.track(str(tmp_path), {"verdict": "unconfirmed", "errors": []}) is None
    assert mefix.track(str(tmp_path), {"errors": []}) is None             # no verdict at all is not a clean build
    assert (tmp_path / mefix.STATE).read_bytes() == kept
    assert mefix.track(str(tmp_path), {"verdict": "clean", "errors": []})["now"] == 0
    assert not (tmp_path / mefix.STATE).exists()


@pytest.mark.parametrize("mode", ["cancelled", "unread"])
def test_me_online_does_not_go_in_after_an_unconfirmed_build(tmp_path, mode):
    _, project, _ = _project(tmp_path)
    call = [("me_online", {"file": str(project), "simulation": True})]
    r = _server(tmp_path, call, FAKE_ME_BUILD=mode, **ONE)[0]
    res, text = r["structuredContent"], r["content"][0]["text"]
    assert r.get("isError") is True and res["logged_in"] is False and res["build"]["verdict"] == "unconfirmed"
    assert "компиляция не подтверждена" in text and "Вход выполнен" not in text and "ошибок 0" not in text
    # the same project, the build read to the end: the simulation takes it
    r = _server(tmp_path, call, **ONE)[0]
    # login wording since df9161c: the download is requested, but the transfer itself is not confirmed
    text = r["content"][0]["text"]
    assert r["structuredContent"]["logged_in"] is True and "Вход выполнен, загрузка запрошена" in text
    assert "перенос не подтверждён" in text and "проект загружен" not in text


def test_a_background_program_started_by_an_older_script_is_started_again(tmp_path, monkeypatch):
    """The hidden program answers by the rules of the script it was started with. One started before this change
    would give a build without a verdict, so it is closed and a new one takes the job."""
    for key, value in _env(tmp_path).items():
        monkeypatch.setenv(key, value)
    src, project = _src(tmp_path), tmp_path / "out" / "Line.project"
    made = _server(tmp_path, [("me_create", {"src_dir": str(src), "out_file": str(project)})])[0]
    assert made["structuredContent"]["build"]["verdict"] == "clean"
    try:
        first = mehost.listener()
        assert first["alive"] and first["api"] == mehost.job_api() > 0
        same = mehost.run({"action": "build", "file": str(project)}, 60)
        assert same["listener"]["pid"] == first["pid"] and "заново" not in same["how"]
        monkeypatch.setattr(mehost, "job_api", lambda: first["api"] + 1)      # the script on the disk is newer now
        out = mehost.run({"action": "build", "file": str(project)}, 60)
        assert out["result"]["build"]["verdict"] == "clean" and "запущен заново" in out["how"]
        assert out["listener"]["pid"] != first["pid"]
    finally:
        mehost.stop_listener()
