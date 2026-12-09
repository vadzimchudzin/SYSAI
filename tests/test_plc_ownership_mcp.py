"""Exercise project ownership over stdio MCP with printed wiring and source hashes."""
import json

import pytest

from test_hub_seed_drawings import _pdf
from test_plc_intake_mcp import call


@pytest.fixture
def printed_ownership(tmp_path):
    pytest.importorskip("pypdfium2")
    project = tmp_path / "ownership"
    materials = project / "materials"
    materials.mkdir(parents=True)
    pages = []
    for n, ref, model in ((1, "A1", "TM241CE40T"), (2, "A2", "TM241CE40T")):
        pages.append([(100, 45, f"{ref} {model}"), (110, 94, ref),
                      (108, 119, "Pin"), (163, 119, "Wire"), (224, 119, "Comment"),
                      (115, 148, "I0"), (160, 148, f"{n}-1X0"), (225, 148, f"Position {10*n} Sensor"),
                      (115, 168, "I1"), (160, 168, f"{n}-1X1"), (225, 168, "Reserve"),
                      (509, 95, f"{ref}.1"), (520, 121, "TM3DI16"),
                      (900, 790, f"CABINET {n} LINE {10*n}")])
    grid = [(100, y, 400, y) for y in (100, 132, 152, 172)]
    grid += [(x, 100, x, 172) for x in (100, 153, 212, 400)]
    grid += [(500, y, 660, y) for y in (100, 130, 158)]
    grid += [(x, 100, x, 158) for x in (500, 660)]
    source = materials / "two-plcs.pdf"
    source.write_bytes(_pdf(pages, strokes={0: grid, 1: grid}, cad=False))
    return project, source


def test_printed_ownership_fixture_keeps_same_pin_on_two_plcs_distinct(printed_ownership):
    project, _ = printed_ownership
    result = call("drawing-kit", "draw_project", project_dir=str(project))
    assert not result.get("isError"), result
    index = json.loads((project / "_work/drawing/scheme.json").read_text(encoding="utf-8"))
    found, = index["files"]
    assert not index["errors"]
    assert found["parts"]["TM241CE40T"]["pages"] == [1, 2]
    assert [(r["owner"], r["pin"], r["wire"], r["caption"]) for r in found["wiring_rows"]] == [
        ("A1", "I0", "1-1X0", "Position 10 Sensor"), ("A1", "I1", "1-1X1", "Reserve"),
        ("A2", "I0", "2-1X0", "Position 20 Sensor"), ("A2", "I1", "2-1X1", "Reserve")]
    intake = call("plc-kit", "plc_intake_start", project_dir=str(project))
    assert not intake.get("isError"), intake
    assert [u.get("controller_ref") for u in intake["structuredContent"]["units"]] == ["A1", "A2"]
