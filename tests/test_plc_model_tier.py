"""The level of the model the PLC agent works on — by the stage and by the project (hub/seed/plc-kit/plcmodel.py).

Owner, 07.12: the agent should take the model by how hard the project is; a weak model on the program stage is one of
the possible reasons of a bad program. Here: the rule itself (`pick`), what it reads from a project (the cabinets, the
specification, the library of reference projects), the level and its reason in the answer of `plc_stage_update` and in
pipeline.json, and what the window «Агент SYSAI» does with them.

The projects are artificial: a specification written here and the reference library the tests of plcrefs build from
the engine fixture — no project of a customer. What a real Hermes lists as the models of a conversation was not
observed (no Hermes on the test machine): the lists below are written by hand, one of them the list of the fake Hermes
of the window's tests.

The file is named test_plc_… and not test_hub_seed_… for the reason test_plc_loopguard.py gives: it takes the helpers
of the plc-kit tests and must be collected after them."""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from test_hub_seed_plc_refs import _sources
from test_hub_seed_plc_templates import _server

ROOT = Path(__file__).resolve().parents[1]
SEED = ROOT / "hub" / "seed" / "plc-kit"
DESK = ROOT / "agents" / "desktop"
NODE = shutil.which("node")
if str(SEED) not in sys.path:
    sys.path.append(str(SEED))
import plcmodel  # noqa: E402
import plcrefs  # noqa: E402

ME = "TM241CE40T"
HW = "T60S0T"
PROFILE = {"tiers": ["cheap", "mid", "strong"], "main": "mid", "workers": "cheap"}
SIMPLE = {"cabinets": 1, "spec": True, "mechanisms": 4, "library": True, "uncovered": [], "ladder": False}


def _node_ok() -> bool:
    if not NODE:
        return False
    try:
        out = subprocess.run([NODE, "--version"], capture_output=True, text=True, timeout=30).stdout
        return int(out.strip().lstrip("v").split(".")[0]) >= 18
    except (OSError, ValueError, subprocess.SubprocessError):
        return False


needs_node = pytest.mark.skipif(not _node_ok(), reason="нужен Node.js 18+")


def _spec(project: Path, kinds: dict, count: int = 1, unit: str = "") -> Path:
    """A specification with `count` mechanisms of every kind of `kinds` ({kind: title})."""
    file = project / "_work" / "spec" / (f"{unit}.spec.json" if unit else "project.spec.json")
    file.parent.mkdir(parents=True, exist_ok=True)
    mechanisms = [{"id": f"{kind[:1].upper()}{i}", "type": kind, "title": f"{title} {i}", "src": "Э3 лист 1"}
                  for kind, title in kinds.items() for i in range(1, count + 1)]
    file.write_text(json.dumps({"project": {"name": "Линия", "controller": ME}, "expected": {"mechanisms": len(mechanisms)},
                                "types": {k: {"title": t, "in": [], "out": ["run"]} for k, t in kinds.items()},
                                "mechanisms": mechanisms, "signals": [], "routes": []}, ensure_ascii=False), encoding="utf-8")
    return file


@pytest.fixture
def library(tmp_path):
    """The library plcrefs builds from artificial projects: a Machine Expert project with the block Noria_class and a
    Haiwell project with the networks «Нория 4» and «Шибер 2». -> (the folder of the sources, the library)."""
    src = _sources(tmp_path)
    lib = tmp_path / "references" / plcrefs.LIBRARY
    plcrefs.build([str(src)], str(lib))
    return src, str(lib)


# ----------------------------------------------------------------------------------------------- the rule
def test_a_simple_project_and_a_stage_without_the_program_stay_on_the_usual_level():
    for stage in ("materials", "decisions", "build", "hmi", "docs"):
        got = plcmodel.pick(stage, {}, PROFILE)
        assert (got["tier"], got["pinned"], got["stage"]) == ("mid", False, stage), stage
        assert "не написание программы" in got["reason"]
    # a hard project does not make reading the schemes or the build a job for the strong level
    hard = dict(SIMPLE, cabinets=3, library=False, ladder=True, mechanisms=60)
    assert plcmodel.pick("build", hard, PROFILE)["tier"] == "mid"
    got = plcmodel.pick("plc", SIMPLE, PROFILE)
    assert got["tier"] == "mid" and "wanted" not in got
    assert got["reason"] == "программа простого проекта: шкаф один, механизмов 4, образцы есть для всех видов"
    assert plcmodel.pick("", SIMPLE, PROFILE) == {"tier": "mid", "stage": "", "pinned": False, "reason": "этапы проекта закрыты"}
    # the usual level is the main model of the profile, whatever it is
    assert plcmodel.pick("plc", SIMPLE, dict(PROFILE, main="cheap"))["tier"] == "cheap"


@pytest.mark.parametrize("change, why", [
    ({"cabinets": 2}, "шкафов на объекте 2"),
    ({"library": False}, "библиотеки образцов нет (plc_refs_build): блоки пишутся без образца"),
    ({"uncovered": ["Конвейер", "Шибер"]}, "нет образца для: Конвейер, Шибер"),
    ({"ladder": True}, "программа Machine Expert на LD: генератор её не пишет"),
    ({"mechanisms": plcmodel.MANY_MECHANISMS}, f"механизмов {plcmodel.MANY_MECHANISMS}"),
])
def test_the_program_of_a_project_with_a_reason_goes_on_the_strong_level(change, why):
    got = plcmodel.pick("plc", dict(SIMPLE, **change), PROFILE)
    assert (got["tier"], got["pinned"]) == ("strong", False)
    assert got["reason"] == "программа: " + why


def test_every_reason_is_named_and_a_long_list_is_cut():
    names = [f"Вид {i}" for i in range(1, 9)]
    got = plcmodel.pick("plc", dict(SIMPLE, cabinets=2, uncovered=names, mechanisms=19), PROFILE)
    assert got["reason"] == "программа: шкафов на объекте 2; нет образца для: Вид 1, Вид 2, Вид 3, Вид 4, Вид 5 и ещё 3"


def test_the_level_the_administrator_pinned_wins():
    hard = dict(SIMPLE, cabinets=3, library=False)
    for stage, project in (("plc", hard), ("plc", SIMPLE), ("materials", {}), ("", {})):
        got = plcmodel.pick(stage, project, dict(PROFILE, plc_tier="cheap"))
        assert (got["tier"], got["pinned"]) == ("cheap", True), stage
        assert got["reason"].startswith("уровень закреплён администратором") and "wanted" not in got
    assert plcmodel.pick("materials", {}, dict(PROFILE, plc_tier="strong"))["tier"] == "strong"
    # a pin the profile does not allow, or one that is no text level, is no pin
    for bad in ({"tiers": ["cheap", "mid"], "main": "mid", "plc_tier": "strong"}, dict(PROFILE, plc_tier="vision"),
                dict(PROFILE, plc_tier="auto"), dict(PROFILE, plc_tier=""), dict(PROFILE, plc_tier=["strong"])):
        got = plcmodel.pick("materials", {}, bad)
        assert (got["tier"], got["pinned"]) == ("mid", False), bad


def test_a_level_the_profile_does_not_allow_is_not_taken_and_the_reason_says_so():
    got = plcmodel.pick("plc", dict(SIMPLE, cabinets=2), {"tiers": ["cheap", "mid"], "main": "mid"})
    assert (got["tier"], got["wanted"]) == ("mid", "strong")
    assert got["reason"].endswith("сильный уровень профилю не разрешён (SYSAI → Агенты → Доступы → «Нейронки»)")
    # the rules of the agent were not read: what the project asks for is known, the level to take is not
    for unread in ({}, None, {"tiers": "strong"}):
        got = plcmodel.pick("plc", dict(SIMPLE, cabinets=2), unread)
        assert (got["tier"], got["wanted"]) == ("", "strong")
        assert got["reason"].endswith("правила доступа агента не прочитаны, модель разговора не меняется")
    assert plcmodel.pick("materials", {}, {})["tier"] == ""
    # `tiers` that is not the list the server writes is no list of levels: a pin is not read out of it either
    assert plcmodel.pinned_tier({"tiers": "strong", "plc_tier": "strong"}) == ""
    assert plcmodel.pick("materials", {}, {"tiers": "strong", "plc_tier": "strong", "main": "strong"})["pinned"] is False


def test_a_written_level_the_specification_no_longer_agrees_with_is_named_stale():
    written = {"tier": "mid", "stage": "plc", "pinned": False, "reason": "программа простого проекта"}
    strong = plcmodel.pick("plc", dict(SIMPLE, uncovered=["Конвейер"]), PROFILE)
    note = plcmodel.stale_note(written, strong, PROFILE)
    assert "этапа «Программа ПЛК» — sysai/strong, а записан sysai/mid: программа: нет образца для: Конвейер" in note
    assert "plc_stage_update с одной project_dir" in note and "Сами ход не заканчивайте" in note
    # nothing written yet: the conversation is on the main level of the profile
    assert "а записан sysai/mid" in plcmodel.stale_note({}, strong, PROFILE)
    # the same level, a level that cannot be named, the stages closed: nothing to say
    assert plcmodel.stale_note(dict(written, tier="strong"), strong, PROFILE) == ""
    assert plcmodel.stale_note(written, plcmodel.pick("plc", SIMPLE, PROFILE), PROFILE) == ""
    assert plcmodel.stale_note(written, plcmodel.pick("plc", dict(SIMPLE, cabinets=2), {}), {}) == ""
    assert plcmodel.stale_note(dict(written, tier="strong"), plcmodel.pick("", SIMPLE, PROFILE), PROFILE) == ""


def test_the_levels_are_the_text_levels_of_the_access_rules():
    from app.net import access
    assert plcmodel.TEXT_TIERS == access.TEXT_TIERS and plcmodel.STRONG in access.TEXT_TIERS


# ----------------------------------------------------------------------------------------------- the project
def test_a_kind_of_mechanism_has_a_reference_when_a_project_of_the_same_program_has_its_block(library):
    _src, lib = library
    projects = plcrefs.load(lib)["projects"]
    kinds = {"noria": "Нория", "conveyor": "Конвейер", "gate": "Шибер"}
    # Machine Expert: Noria_class is a function block; «Conveyors» is a program that calls blocks, not a block
    assert plcmodel.uncovered(kinds, projects, "machine_expert") == ["Конвейер", "Шибер"]
    # Haiwell has no blocks of its own: a network about the mechanism is the reference
    assert plcmodel.uncovered(kinds, projects, "haiwell_happy") == ["Конвейер"]
    assert plcmodel.uncovered(kinds, [], "machine_expert") == ["Нория", "Конвейер", "Шибер"]
    # a kind the library has no word for at all is not covered either
    assert plcmodel.uncovered({"zzz": "Агрегат"}, projects, "machine_expert") == ["Агрегат"]


def test_the_project_is_read_from_the_facts_the_specification_and_the_library(tmp_path, library):
    _src, lib = library
    proj = tmp_path / "Объект"
    proj.mkdir()
    one = {"controller": ME, "language": "st"}
    # nothing written yet: one cabinet, nothing known about the mechanisms — no reason for the strong level
    got = plcmodel.project_of(str(proj), one, lib)
    assert got == {"cabinets": 1, "spec": False, "mechanisms": 0, "library": True, "uncovered": [], "ladder": False}
    assert plcmodel.strong_reasons(got) == []
    _spec(proj, {"noria": "Нория"}, count=3)
    got = plcmodel.project_of(str(proj), one, lib)
    assert (got["spec"], got["mechanisms"], got["uncovered"]) == (True, 3, []) and plcmodel.strong_reasons(got) == []
    _spec(proj, {"noria": "Нория", "conveyor": "Конвейер"}, count=2)
    got = plcmodel.project_of(str(proj), one, lib)
    assert (got["mechanisms"], got["uncovered"]) == (4, ["Конвейер"])
    assert plcmodel.strong_reasons(got) == ["нет образца для: Конвейер"]
    # the same project on a computer where the library was never built
    got = plcmodel.project_of(str(proj), one, str(tmp_path / "нет такой"))
    assert got["library"] is False and plcmodel.strong_reasons(got)[0].startswith("библиотеки образцов нет")
    # a ladder for Machine Expert is written by hand; Haiwell is a ladder by itself
    assert plcmodel.project_of(str(proj), {"controller": ME, "language": "ld"}, lib)["ladder"] is True
    assert plcmodel.project_of(str(proj), {"controller": HW, "language": "ld"}, lib)["ladder"] is False


def test_several_cabinets_are_counted_and_each_reads_its_own_specification(tmp_path, library):
    _src, lib = library
    proj = tmp_path / "Объект"
    proj.mkdir()
    facts = {"units": [{"id": "PLC1", "controller": ME, "language": "st"}, {"id": "PLC2", "controller": HW, "language": "ld"}]}
    _spec(proj, {"noria": "Нория"}, count=2, unit="PLC1")
    _spec(proj, {"noria": "Нория", "conveyor": "Конвейер"}, count=1, unit="PLC2")
    got = plcmodel.project_of(str(proj), facts, lib)
    assert (got["cabinets"], got["mechanisms"], got["uncovered"], got["ladder"]) == (2, 4, ["Конвейер"], False)
    assert plcmodel.strong_reasons(got) == ["шкафов на объекте 2", "нет образца для: Конвейер"]
    # both cabinets written into one common specification: its mechanisms are counted once
    for f in (proj / "_work" / "spec").iterdir():
        f.unlink()
    _spec(proj, {"noria": "Нория"}, count=5)
    assert plcmodel.project_of(str(proj), facts, lib)["mechanisms"] == 5


def test_the_specification_and_the_library_are_read_only_for_the_program_stage_without_a_pin(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(plcmodel, "project_of", lambda *a: seen.append(a) or dict(SIMPLE, cabinets=2))
    view = {"next": "materials", "facts": {}}
    assert plcmodel.choose(str(tmp_path), view, PROFILE)["tier"] == "mid" and not seen
    assert plcmodel.choose(str(tmp_path), dict(view, next="plc"), dict(PROFILE, plc_tier="cheap"))["tier"] == "cheap" and not seen
    assert plcmodel.choose(str(tmp_path), dict(view, next="plc"), PROFILE)["tier"] == "strong" and len(seen) == 1


def test_the_rules_of_the_agent_come_from_the_file_the_synchronizer_keeps(tmp_path, monkeypatch):
    monkeypatch.delenv("SYSAI_HOME", raising=False)
    monkeypatch.delenv("SYSAI_ACCESS_FILE", raising=False)
    assert plcmodel.models_now() == {}
    file = tmp_path / "access.json"
    monkeypatch.setenv("SYSAI_ACCESS_FILE", str(file))
    assert plcmodel.models_now() == {}                    # no file yet
    file.write_text("{не json", encoding="utf-8")
    assert plcmodel.models_now() == {}
    file.write_text(json.dumps({"doc": {"rules": {"models": ["strong"]}}}), encoding="utf-8")
    assert plcmodel.models_now() == {}
    file.write_text(json.dumps({"doc": {"rules": {"models": PROFILE}}}), encoding="utf-8")
    assert plcmodel.models_now() == PROFILE
    monkeypatch.delenv("SYSAI_ACCESS_FILE")
    monkeypatch.setenv("SYSAI_HOME", str(tmp_path))       # the file next to the other files of SYSAI on the computer
    assert plcmodel.models_now() == PROFILE


# ----------------------------------------------------------------------------------------------- the server
def _env(tmp_path: Path, models, references: Path = None) -> dict:
    env = {**os.environ}
    for key in ("SYSAI_HOME", "SYSAI_ACCESS_FILE", "SYSAI_REFERENCES", "LOCALAPPDATA"):
        env.pop(key, None)
    if models is not None:
        file = tmp_path / "access.json"
        file.write_text(json.dumps({"doc": {"rules": {"models": models}}}), encoding="utf-8")
        env["SYSAI_ACCESS_FILE"] = str(file)
    env["SYSAI_REFERENCES"] = str(references or tmp_path / "нет образцов")
    return env


STAGES = ("materials", "decisions", "plc")


def _stages(project: Path, env: dict, facts: dict, last: str = "plc", unit: str = "") -> list:
    """The project goes stage by stage up to `last`; the answers of plc_stage_update as the agent reads them: the
    facts first, then one per closed stage. `unit` — the cabinet whose program is closed when there are several."""
    d = str(project)
    calls = [("plc_stage_update", {"project_dir": d, "facts": facts})]
    for stage in STAGES[:STAGES.index(last) + 1]:
        calls.append(("plc_stage_update", {"project_dir": d, "stage": stage, "state": "done",
                                           **({"unit": unit} if unit and stage == "plc" else {})}))
    out = []
    for r in _server(calls, env):
        assert not r.get("isError"), r["content"][0]["text"]
        out.append(json.loads(r["content"][0]["text"]))
    return out


def _written(project: Path) -> dict:
    return json.loads((project / "pipeline.json").read_text(encoding="utf-8"))["model"]


def test_the_answer_of_a_stage_and_pipeline_json_carry_the_level_and_the_reason(tmp_path, library):
    src, _lib = library
    proj = tmp_path / "Объект"
    proj.mkdir()
    _spec(proj, {"noria": "Нория", "conveyor": "Конвейер"}, count=2)
    start, materials, decisions, program = _stages(proj, _env(tmp_path, PROFILE, src), {"controller": ME, "language": "st"})

    assert (start["next"], start["model"]["tier"], start["model"]["stage"]) == ("materials", "mid", "materials")
    assert start["model"]["reason"] == "этап «Материалы» — не написание программы: обычный уровень"
    assert "model_note" not in start and "model_note" not in materials     # the level did not change: nothing to say
    assert (materials["next"], materials["model"]["tier"]) == ("decisions", "mid")

    assert decisions["next"] == "plc"
    model = decisions["model"]
    assert (model["tier"], model["stage"], model["pinned"]) == ("strong", "plc", False)
    assert model["reason"] == "программа: нет образца для: Конвейер" and model["updated"]
    note = decisions["model_note"]
    assert "этапа «Программа ПЛК» — sysai/strong (до этого sysai/mid)" in note and "нет образца для: Конвейер" in note
    assert "Сами ход не заканчивайте" in note

    assert (program["next"], program["model"]["tier"], program["model"]["stage"]) == ("build", "mid", "build")
    assert "sysai/mid (до этого sysai/strong)" in program["model_note"]
    assert _written(proj) == program["model"]

    # reading the progress again changes nothing: the same choice, the same time of the choice, no note
    again = json.loads(_server([("plc_stage_update", {"project_dir": str(proj)})], _env(tmp_path, PROFILE, src))[0]["content"][0]["text"])
    assert again["model"] == program["model"] and "model_note" not in again


def test_a_specification_written_after_the_decisions_makes_the_check_say_the_level_is_stale(tmp_path, library):
    """The skill writes the specification after «Решения» is closed: the level for the program was chosen without it."""
    src, _lib = library
    proj = tmp_path / "Объект"
    proj.mkdir()
    env = _env(tmp_path, PROFILE, src)
    d = str(proj)

    def call(tool, **args):
        r = _server([(tool, {"project_dir": d, **args})], env)[0]
        assert not r.get("isError"), r["content"][0]["text"]
        return json.loads(r["content"][0]["text"])

    decisions = _stages(proj, env, {"controller": ME, "language": "st"}, last="decisions")[2]
    assert (decisions["next"], decisions["model"]["tier"]) == ("plc", "mid")
    assert decisions["model"]["reason"] == "программа простого проекта: шкаф один, спецификации ещё нет, виды механизмов не известны"

    _spec(proj, {"noria": "Нория", "conveyor": "Конвейер"}, count=2)
    before = (proj / "pipeline.json").read_bytes()
    note = call("plc_spec_check")["model_note"]
    assert "sysai/strong, а записан sysai/mid: программа: нет образца для: Конвейер" in note
    assert "plc_stage_update с одной project_dir" in note
    assert (proj / "pipeline.json").read_bytes() == before        # the check reads, it writes nothing

    again = call("plc_stage_update")                              # what the note asks for: the level is written
    assert (again["model"]["tier"], again["model"]["reason"]) == ("strong", "программа: нет образца для: Конвейер")
    assert "sysai/strong (до этого sysai/mid)" in again["model_note"]
    assert _written(proj) == again["model"]
    assert "model_note" not in call("plc_spec_check")             # the written level holds now

    # a specification that changes nothing about the level says nothing; a file checked by its path — nothing either
    plain = tmp_path / "Простой"
    plain.mkdir()
    _stages(plain, env, {"controller": ME, "language": "st"}, last="decisions")
    file = _spec(plain, {"noria": "Нория"}, count=3)
    assert "model_note" not in json.loads(_server([("plc_spec_check", {"project_dir": str(plain)})], env)[0]["content"][0]["text"])
    assert "model_note" not in json.loads(_server([("plc_spec_check", {"file": str(file)})], env)[0]["content"][0]["text"])


def test_a_simple_project_writes_its_program_on_the_usual_level(tmp_path, library):
    src, _lib = library
    proj = tmp_path / "Объект"
    proj.mkdir()
    _spec(proj, {"noria": "Нория"}, count=3)
    answers = _stages(proj, _env(tmp_path, PROFILE, src), {"controller": ME, "language": "st"})
    assert [a["model"]["tier"] for a in answers] == ["mid", "mid", "mid", "mid"]
    assert answers[2]["model"]["reason"] == "программа простого проекта: шкаф один, механизмов 3, образцы есть для всех видов"
    assert not any("model_note" in a for a in answers)


def test_without_a_library_or_with_two_cabinets_the_program_goes_on_the_strong_level(tmp_path, library):
    src, _lib = library
    alone = tmp_path / "Без образцов"
    alone.mkdir()
    _spec(alone, {"noria": "Нория"}, count=3)
    decisions = _stages(alone, _env(tmp_path, PROFILE), {"controller": ME, "language": "st"})[2]
    assert decisions["model"]["tier"] == "strong"
    assert decisions["model"]["reason"] == "программа: библиотеки образцов нет (plc_refs_build): блоки пишутся без образца"

    two = tmp_path / "Два шкафа"
    two.mkdir()
    units = [{"id": "PLC1", "title": "Шкаф 1", "controller": ME, "language": "st"},
             {"id": "PLC2", "title": "Шкаф 2", "controller": ME, "language": "st"}]
    _spec(two, {"noria": "Нория"}, count=1, unit="PLC1")
    _spec(two, {"noria": "Нория"}, count=1, unit="PLC2")
    answers = _stages(two, _env(tmp_path, PROFILE, src), {"units": units, "order": "parallel"}, unit="PLC1")
    decisions, first_cabinet = answers[2], answers[3]
    assert (decisions["next"], decisions["next_unit"], decisions["model"]["tier"]) == ("plc", "PLC1", "strong")
    assert decisions["model"]["reason"] == "программа: шкафов на объекте 2"
    # the program of the first cabinet is closed, the second one is next: the level stays, nothing is said again
    assert (first_cabinet["next"], first_cabinet["next_unit"], first_cabinet["model"]["tier"]) == ("plc", "PLC2", "strong")
    assert first_cabinet["model"] == decisions["model"] and "model_note" not in first_cabinet


def test_a_pinned_level_stays_through_every_stage(tmp_path):
    proj = tmp_path / "Объект"
    proj.mkdir()
    _spec(proj, {"conveyor": "Конвейер"}, count=30)
    answers = _stages(proj, _env(tmp_path, dict(PROFILE, plc_tier="cheap")), {"controller": ME, "language": "ld"})
    assert [(a["model"]["tier"], a["model"]["pinned"]) for a in answers] == [("cheap", True)] * 4
    assert all(a["model"]["reason"].startswith("уровень закреплён администратором") for a in answers)
    assert "sysai/cheap (до этого sysai/mid)" in answers[0]["model_note"]      # the conversation started on the main model
    assert not any("model_note" in a for a in answers[1:])


def test_without_the_rules_of_the_agent_the_reason_is_written_and_no_level_is_named(tmp_path):
    proj = tmp_path / "Объект"
    proj.mkdir()
    decisions = _stages(proj, _env(tmp_path, None), {"controller": ME, "language": "ld"}, last="decisions")[2]
    model = decisions["model"]
    assert (model["tier"], model["wanted"]) == ("", "strong") and "model_note" not in decisions
    assert "правила доступа агента не прочитаны" in model["reason"]
    assert _written(proj)["wanted"] == "strong"


# ----------------------------------------------------------------------------------------------- the window
WINDOW = r"""
let data = '';
process.stdin.on('data', (d) => { data += d; });
process.stdin.on('end', async () => {
  const sm = await import('./renderer/js/stagemodel.mjs');
  const { decisions } = await import('./renderer/js/decisions.mjs');
  const { pipeline } = require('./lib/projects');
  const { dir, event, lists } = JSON.parse(data);
  const pl = pipeline(dir);
  const flat = (r) => [r, ...r.children.flatMap(flat)];
  const row = flat(decisions(pl, {})).find((x) => x.key === 'model') || null;
  const plans = lists.map((values) => {
    const config = [{ id: 'model', currentValue: values[0], options: values.map((value) => ({ value })) }];
    const plan = sm.modelPlan({ config, model: pl.model });
    const stop = sm.handsOver(plan, pl.model);
    return { plan, stop, notice: stop ? sm.handoffNotice(plan, pl.model) : '', text: stop ? sm.handoffText(plan, pl.model) : '' };
  });
  process.stdout.write(JSON.stringify({ model: pl.model || null, row, updated: sm.stageUpdated(event), plans }));
});
"""


def _window(project: Path, event: dict, lists: list) -> dict:
    r = subprocess.run([NODE, "-e", WINDOW], cwd=DESK, input=json.dumps({"dir": str(project), "event": event, "lists": lists}),
                       capture_output=True, text=True, timeout=120, encoding="utf-8")
    assert r.returncode == 0, r.stderr[-3000:]
    return json.loads(r.stdout)


@needs_node
def test_the_window_reads_the_level_the_server_wrote_and_sets_only_a_model_hermes_lists(tmp_path):
    proj = tmp_path / "Объект"
    proj.mkdir()
    units = [{"id": "PLC1", "title": "Шкаф 1", "controller": ME, "language": "st"},
             {"id": "PLC2", "title": "Шкаф 2", "controller": ME, "language": "st"}]
    decisions = _stages(proj, _env(tmp_path, PROFILE), {"units": units, "order": "parallel"}, last="decisions")[2]
    assert decisions["model"]["tier"] == "strong" and _written(proj) == decisions["model"]
    args = {"project_dir": str(proj), "stage": "decisions", "state": "done"}
    event = {"status": "completed", "title": f"mcp__plc_kit__plc_stage_update: {proj}", "rawInput": args}
    got = _window(proj, event, [["sysai/mid", "sysai/strong"], ["sysai/strong", "sysai/mid"], ["sysai/main", "sysai/fast"]])
    assert got["updated"] is True
    assert (got["model"]["tier"], got["model"]["reason"]) == (decisions["model"]["tier"], decisions["model"]["reason"])
    assert got["model"]["stage_title"] == "Программа ПЛК"
    assert (got["row"]["label"], got["row"]["value"]) == ("Модель", "sysai/strong")
    assert got["row"]["why"].startswith("программа: шкафов на объекте 2")
    listed, already, fake = got["plans"]
    assert (listed["plan"]["action"], listed["plan"]["value"], listed["stop"]) == ("set", "sysai/strong", True)
    assert listed["notice"].startswith("Следующий этап «Программа ПЛК» идёт на sysai/strong: программа: шкафов на объекте 2")
    assert "сначала plc_stage_update с одной project_dir" in listed["text"]
    assert (already["plan"]["action"], already["stop"]) == ("keep", False)
    # the list of the fake Hermes of the window's tests has no «sysai/strong»: nothing is set, the engineer is told
    assert (fake["plan"]["action"], fake["plan"]["value"], fake["stop"]) == ("missing", "", False)
    assert "в списке моделей Hermes его нет: разговор остаётся на sysai/main" in fake["plan"]["notice"]
