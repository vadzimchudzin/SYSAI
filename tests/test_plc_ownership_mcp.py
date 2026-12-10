"""Exercise project ownership over stdio MCP with printed wiring and source hashes."""
import json
from pathlib import Path

import pytest

from test_hub_seed_drawings import _pdf
from test_plc_intake_mcp import call, tools
from test_plc_intake_mcp_install import INTAKE, installed  # noqa: F401


def _drawing(project, *, repeated_position=False, input_pin="I0", caption="Sensor"):
    materials = project / "materials"
    materials.mkdir(parents=True, exist_ok=True)
    pages = []
    for n, ref, model in ((1, "A1", "TM241CE40T"), (2, "A2", "TM241CE40T")):
        position = 10 if repeated_position else 10 * n
        pages.append([(100, 45, f"{ref} {model}"), (110, 94, ref),
                      (108, 119, "Pin"), (163, 119, "Wire"), (224, 119, "Comment"),
                      (115, 148, input_pin), (160, 148, f"{n}-1X0"), (225, 148, f"{caption} (pos. {position})"),
                      (115, 168, "I1"), (160, 168, f"{n}-1X1"), (225, 168, "Reserve"),
                      (509, 95, f"{ref}.1"), (520, 121, "TM3DI16"),
                      (900, 790, f"CABINET {n} LINE {10*n}")])
    grid = [(100, y, 400, y) for y in (100, 132, 152, 172)]
    grid += [(x, 100, x, 172) for x in (100, 153, 212, 400)]
    grid += [(500, y, 660, y) for y in (100, 130, 158)]
    grid += [(x, 100, x, 158) for x in (500, 660)]
    source = materials / "two-plcs.pdf"
    source.write_bytes(_pdf(pages, strokes={0: grid, 1: grid}, cad=False))
    return source


@pytest.fixture
def printed_ownership(tmp_path):
    pytest.importorskip("pypdfium2")
    project = tmp_path / "ownership"
    return project, _drawing(project)


def test_printed_ownership_fixture_keeps_same_pin_on_two_plcs_distinct(printed_ownership):
    project, _ = printed_ownership
    result = call("drawing-kit", "draw_project", project_dir=str(project))
    assert not result.get("isError"), result
    index = json.loads((project / "_work/drawing/scheme.json").read_text(encoding="utf-8"))
    found, = index["files"]
    assert not index["errors"]
    assert found["parts"]["TM241CE40T"]["pages"] == [1, 2]
    assert [(r["owner"], r["pin"], r["wire"], r["caption"]) for r in found["wiring_rows"]] == [
        ("A1", "I0", "1-1X0", "Sensor (pos. 10)"), ("A1", "I1", "1-1X1", "Reserve"),
        ("A2", "I0", "2-1X0", "Sensor (pos. 20)"), ("A2", "I1", "2-1X1", "Reserve")]
    intake = call("plc-kit", "plc_intake_start", project_dir=str(project))
    assert not intake.get("isError"), intake
    assert [u.get("controller_ref") for u in intake["structuredContent"]["units"]] == ["A1", "A2"]


def _ok(reply):
    assert not reply.get("isError"), reply
    return reply["structuredContent"]


def test_ownership_review_uses_exact_ids_and_retracts_in_fresh_processes(printed_ownership):
    project, source = printed_ownership

    def plc(action, **arguments):
        return call("plc-kit", f"plc_intake_{action}", project_dir=str(project), **arguments)

    assert not call("drawing-kit", "draw_project", project_dir=str(project)).get("isError")
    before = _ok(plc("start"))
    ownership = before["mechanism_ownership"]
    active = [s for s in ownership["signals"] if not s["explicit_reserve"]]
    assert len(active) == len({s["id"] for s in active}) == len({s["unit"] for s in active}) == 2
    assert {s["pin"] for s in active} == {"I0"}
    assert all(s["mechanism_id"] for s in active)
    assert len({s["mechanism_id"] for s in active}) == 2
    q, other = sorted((q for q in ownership["questions"] if q["key"].startswith("signal-role:")),
                      key=lambda q: q["unit"])
    choice, = q["choices"]
    answer = {"question": q["key"], "answer": choice["id"]}
    for unit, invalid in ((other["unit"], answer), (q["unit"], {**answer, "answer": "invented"}),
                          (q["unit"], {**answer, "answer": None}), (q["unit"], {**answer, "answer": []})):
        assert plc("clarify", snapshot=before["snapshot"], unit=unit, answers=invalid).get("isError")
    assert _ok(plc("read")) == before
    saved = _ok(plc("clarify", snapshot=before["snapshot"], unit=q["unit"], answers=answer))
    assert saved["snapshot"] != before["snapshot"]
    assert _ok(plc("read")) == saved
    assert _ok(plc("start")) == saved
    current = saved["mechanism_ownership"]
    review, = current["reviews"]
    assert (review["subject"], review["unit"], review["answer"]) == (q["subject"], q["unit"], choice["id"])
    assert other in current["questions"]
    assert plc("clarify", snapshot=before["snapshot"], unit=q["unit"], answers=answer).get("isError")
    withdrawn = _ok(plc("clarify", snapshot=saved["snapshot"], unit=q["unit"], answers={**answer, "answer": None}))
    assert _ok(plc("read")) == withdrawn
    assert not withdrawn["mechanism_ownership"]["reviews"]
    assert q in withdrawn["mechanism_ownership"]["questions"]
    confirmed = _ok(plc("clarify", snapshot=withdrawn["snapshot"], unit=q["unit"], answers=answer))
    source.write_bytes(source.read_bytes() + b"\n% source revision\n")
    assert _ok(plc("read"))["status"] == "stale"
    assert plc("clarify", snapshot=confirmed["snapshot"], unit=q["unit"], answers=answer).get("isError")
    assert not call("drawing-kit", "draw_project", project_dir=str(project)).get("isError")
    refreshed = _ok(plc("start"))
    assert not refreshed["mechanism_ownership"]["reviews"]
    assert {s["id"] for s in refreshed["mechanism_ownership"]["signals"]} == {s["id"] for s in ownership["signals"]}
    assert {u["id"] for u in refreshed["units"]} == {u["id"] for u in before["units"]}


def test_ownership_review_requires_signed_write_access(installed):
    pytest.importorskip("pypdfium2")
    project, outside, _, grant, exchange, request = installed
    source = _drawing(project)
    start, read, clarify = "plc_intake_start", "plc_intake_read", "plc_intake_clarify"
    grant(INTAKE)
    drawn, = exchange(request("draw_project"), kit="drawing-kit")
    assert not drawn.get("isError"), drawn
    initial, = exchange(request(start))
    before = _ok(initial)
    q = next(q for q in before["mechanism_ownership"]["questions"] if q["choices"])
    options = {"unit": q["unit"], "snapshot": before["snapshot"],
               "answers": {"question": q["key"], "answer": q["choices"][0]["id"]}}
    state_file = project / "_work/drawing/plc-intake.json"
    saved = {p: p.read_bytes() for p in (source, state_file, project / "pipeline.json")}
    grant(INTAKE, mode="read")
    blocked, permitted = exchange(request(clarify, **options), request(read))
    assert "на запись" in blocked["structuredContent"]["error"]
    assert _ok(permitted) == before
    assert {p: p.read_bytes() for p in saved} == saved
    grant(INTAKE)
    denied, = exchange(request(clarify, outside, **options))
    assert "на запись" in denied["structuredContent"]["error"]
    assert not (outside / "_work").exists()
    accepted, = exchange(request(clarify, **options))
    reopened, = exchange(request(read))
    assert _ok(reopened) == _ok(accepted)
    assert _ok(reopened)["mechanism_ownership"]["reviews"][0]["key"] == q["key"]
    assert source.read_bytes() == saved[source]


def test_ownership_schema_has_disjoint_review_answer_shape():
    tool = tools("plc-kit")["plc_intake_clarify"]
    assert tool["annotations"]["readOnlyHint"] is False
    alternatives = tool["inputSchema"]["properties"]["answers"]["oneOf"]
    from re import search

    reviews = [s for s in alternatives if "oneOf" in s["properties"].get("answer", {})]
    assert len(reviews) == 2
    keys = ["signal-channel:opaque", "behavior-contract:mechanism:" + "a" * 24]
    for review in reviews:
        assert review["required"] == ["question", "answer"]
        assert review["additionalProperties"] is False
        assert {entry["type"] for entry in review["properties"]["answer"]["oneOf"]} == {"string", "null"}
        assert sum(bool(search(review["properties"]["question"]["pattern"], key)) for key in keys) == 1
    for key in keys:
        assert sum(bool(search(review["properties"]["question"]["pattern"], key)) for review in reviews) == 1


def test_repeated_position_across_plcs_requires_source_correction(tmp_path):
    pytest.importorskip("pypdfium2")
    project = tmp_path / "repeated-position"
    _drawing(project, repeated_position=True)
    base = {"project_dir": str(project)}
    assert not call("drawing-kit", "draw_project", **base).get("isError")
    state = _ok(call("plc-kit", "plc_intake_start", **base))
    ownership = state["mechanism_ownership"]
    conflicts = [q for q in ownership["questions"] if q["key"].startswith("signal-position-conflict:")]
    assert len(conflicts) == len({q["unit"] for q in conflicts}) == 2
    assert all(not q["choices"] for q in conflicts)
    assert all(not s["mechanism_id"] for s in ownership["signals"])
    q = conflicts[0]
    refused = call("plc-kit", "plc_intake_clarify", **base, unit=q["unit"], snapshot=state["snapshot"],
                   answers={"question": q["key"], "answer": "not_mechanism"})
    assert refused.get("isError")
    assert _ok(call("plc-kit", "plc_intake_read", **base)) == state


def test_spec_and_generation_mcp_reject_unresolved_and_stale_ownership(printed_ownership):
    project, source = printed_ownership
    drawing = call("drawing-kit", "draw_project", project_dir=str(project))
    assert not drawing.get("isError"), drawing
    review = _ok(call("plc-kit", "plc_intake_start", project_dir=str(project)))
    assert review["mechanism_ownership"]["questions"]
    spec = project / "manual-spec.json"
    spec.write_text("{}", encoding="utf-8")
    output = project / "not-generated"
    calls = [
        ("plc_spec_check", {"file": str(spec)}),
        ("plc_spec_check", {"file": str(spec), "project_dir": str(project), "unit": "not-a-unit"}),
        ("plc_generate", {"spec_file": str(spec), "out_dir": str(output)}),
        ("plc_generate", {"spec_file": str(spec), "out_dir": str(output),
                          "project_dir": str(project), "unit": "not-a-unit"}),
    ]
    for expected in ("неподтверждённые привязки", "принадлежности механизмов устарели"):
        for tool, args in calls:
            result = call("plc-kit", tool, **args)
            assert result.get("isError"), result
            assert expected in result["content"][0]["text"], result
            assert not output.exists()
            assert spec.read_text(encoding="utf-8") == "{}"
        if expected.startswith("неподтверждённые"):
            source.write_bytes(source.read_bytes() + b"\n% new revision\n")


def test_mcp_specs_follow_per_unit_ownership_revision(tmp_path):
    pytest.importorskip("pypdfium2")
    project = tmp_path / "confirmed-address"
    # The printed alias is not an exact catalog terminal and needs explicit review.
    _drawing(project, input_pin="I00")
    root = str(project)

    def plc(tool, **kwargs):
        return call("plc-kit", tool, project_dir=root, **kwargs)

    drawing = call("drawing-kit", "draw_project", project_dir=root)
    assert not drawing.get("isError"), drawing
    current = _ok(plc("plc_intake_start"))
    first, second = sorted((q for q in current["mechanism_ownership"]["questions"]
                            if q["key"].startswith("signal-role:")), key=lambda q: q["unit"])

    def choose(state, question, answer):
        return _ok(plc("plc_intake_clarify", unit=question["unit"], snapshot=state["snapshot"],
                       answers={"question": question["key"], "answer": answer}))

    def confirm(state, question):
        choice, = question["choices"]
        state = choose(state, question, choice["id"])
        channel, = [q for q in state["mechanism_ownership"]["questions"]
                    if q["unit"] == question["unit"] and q["key"].startswith("signal-channel:")]
        assert "DI.I0" in {candidate["id"] for candidate in channel["choices"]}
        bad = plc("plc_intake_clarify", unit=channel["unit"], snapshot=state["snapshot"],
                  answers={"question": channel["key"], "answer": "invented-channel"})
        assert bad.get("isError"), bad
        assert _ok(plc("plc_intake_read"))["mechanism_ownership"] == state["mechanism_ownership"]
        state = choose(state, channel, "DI.I0")
        assert _ok(plc("plc_intake_read"))["mechanism_ownership"] == state["mechanism_ownership"]
        return state

    def new_spec(state, unit, **kwargs):
        reply = _ok(plc("plc_spec_new", unit=unit, **kwargs))
        path = Path(reply["file"])
        spec = json.loads(path.read_bytes())
        row = next(row for row in state["units"] if row["id"] == unit)
        assert spec["source_ownership"] == {
            "unit": unit, "revision": row["evidence"]["mechanism_ownership"]["revision"]}
        assert plc("plc_spec_check", unit=unit).get("isError"), "empty template is not a valid authored spec"
        ownership = state["mechanism_ownership"]
        mechanism, = [m for m in ownership["mechanisms"] if m["unit"] == unit]
        signal, = [s for s in ownership["signals"] if s["unit"] == unit and not s["explicit_reserve"]]
        spec["mechanisms"] = [{"id": "M1", "type": "fixture", "source_mechanism_id": mechanism["id"],
                               "in": {signal["role"]: signal["ide_channel"]},
                               "source_signals": {"in": {signal["role"]: signal["id"]}}}]
        path.write_text(json.dumps(spec), encoding="utf-8")
        return path

    assert plc("plc_spec_new", unit=first["unit"]).get("isError")
    current = confirm(current, first)
    first_file = new_spec(current, first["unit"])
    first_bytes = first_file.read_bytes()
    assert json.loads(first_bytes)["source_ownership"]["unit"] == first["unit"]
    assert not plc("plc_spec_check", unit=first["unit"]).get("isError")
    out = project / "no-review-output"
    for arguments in ({"spec_file": str(first_file)}, {"project_dir": str(project), "unit": first["unit"],
                                                      "schedule": {"tasks": [], "instances": {}}}):
        blocked = call("plc-kit", "plc_generate", out_dir=str(out), **arguments)
        assert blocked.get("isError"), blocked
        assert not out.exists() and first_file.read_bytes() == first_bytes
    current = confirm(current, second)
    second_file = new_spec(current, second["unit"])
    second_bytes = second_file.read_bytes()
    assert not call("plc-kit", "plc_spec_check", file=str(second_file)).get("isError")
    assert plc("plc_spec_check", unit=first["unit"], file=str(second_file)).get("isError")
    mixed = json.loads(first_bytes)
    mixed["mechanisms"] = json.loads(second_bytes)["mechanisms"]
    first_file.write_text(json.dumps(mixed), encoding="utf-8")
    wrong_rows = plc("plc_spec_check", unit=first["unit"])
    assert wrong_rows.get("isError") and "подтверждённых источниках" in wrong_rows["content"][0]["text"]
    first_file.write_bytes(first_bytes)
    current = choose(current, first, None)
    result = plc("plc_spec_check", unit=first["unit"])
    assert result.get("isError") and "неподтверждённые" in result["content"][0]["text"], result
    current = choose(current, first, first["choices"][0]["id"])
    assert not current["mechanism_ownership"]["questions"]
    unknown = first_file.with_name("Unknown.spec.json")
    invalid_new = plc("plc_spec_new", unit="Unknown")
    assert invalid_new.get("isError") and not unknown.exists(), invalid_new
    unknown.write_text("{}", encoding="utf-8")
    rejection = call("plc-kit", "plc_spec_check", file=str(unknown))
    assert rejection.get("isError") and "PLC" in rejection["content"][0]["text"], rejection
    result = plc("plc_spec_check", unit=first["unit"])
    assert result.get("isError") and "ревизи" in result["content"][0]["text"], result
    result = call("plc-kit", "plc_generate", spec_file=str(first_file), out_dir=str(project / "not-generated"))
    assert result.get("isError") and "ревизи" in result["content"][0]["text"], result
    assert not (project / "not-generated").exists()
    stage = plc("plc_stage_update")
    assert not stage.get("isError"), stage
    stage_data = json.loads(stage["content"][0]["text"])
    assert "spec_" + first["unit"] not in stage_data
    assert "ревизи" in stage_data["spec_note"], stage_data
    assert "spec_" + second["unit"] in stage_data
    assert not plc("plc_spec_check", unit=second["unit"]).get("isError")
    assert (first_file.read_bytes(), second_file.read_bytes()) == (first_bytes, second_bytes)
    assert new_spec(current, first["unit"], overwrite=True) == first_file
    assert not plc("plc_spec_check", unit=first["unit"]).get("isError")
    assert any(p.read_bytes() == first_bytes for p in (first_file.parent / "old").glob("*"))
