"""hub/seed/plc-kit — the PLC tool (Machine Expert / CODESYS, ST) stays valid for SYSAI_Hub and keeps working.

No customer project is needed: the test writes a small Machine Expert `.export` in the same shape as the real ones
(entries with MetaObject / Object, TextBlobForSerialisation for the declaration and the ST body, a cyclic task)."""
import ast
import json
import os
import subprocess
import sys
from pathlib import Path
from xml.sax.saxutils import escape

import pytest

from app.net import hub

SEED = Path(__file__).resolve().parent.parent / "hub" / "seed" / "plc-kit"
sys.path.append(str(SEED))          # at the end: other seed tools have a `server` module of their own
import hwcat  # noqa: E402
import plcbuild  # noqa: E402
import plclink  # noqa: E402
import plcme  # noqa: E402
import plcproj  # noqa: E402
import plcst  # noqa: E402
import plcstage  # noqa: E402

INTAKE_TOOLS = ["plc_intake_start", "plc_intake_read", "plc_intake_clarify"]
TOOLS = ["plc_info", "plc_pous", "plc_pou", "plc_variables", "plc_addresses", "plc_hmi_tags", "plc_tag_check", "plc_check", "plc_style",
         "plc_style_save", "plc_style_list", "plc_style_show",
         "plc_link", "plc_package", "plc_stage_update", "plc_spec_new", "plc_spec_check", "plc_generate", "plc_export_st", "plc_build",
         "plc_formats", "hw_panel", "hw_plc", "plc_channels", "plc_templates", "me_devices", "plc_units", "hw_modules",
         "plc_export", "plc_project_build", "plc_project_template", "plc_io", "plc_io_list", "plc_refs_build", "plc_refs_find",
         "plc_refs_show", "plc_io_map", "plc_findings"]
MECHANISM_TOOLS = ["plc_mechanism_plan_review", "plc_mechanism_save_draft"]

GVL = """VAR_GLOBAL
	PUSK AT %MX0.0:BOOL; //ПУСК
	Alarms_reset AT %MX0.2:BOOL; //сброс аварий
	//Нория 2 Входы
	noria2_hand_mode AT %MX1.2: BOOL; //ручной режим
	noria2_button AT %MX4.5:BOOL;
	noria2_button_output AT %MX4.5:BOOL;
	noria2_status AT %MW624:INT; //статус
	noria2_speed AT %MD400:REAL;
	Noria_2:Noria_class;
	Noria_6:Noria_class;
END_VAR"""
IO = """VAR_GLOBAL
	//Входы
	x0_0: BOOL; //Кнопка ПУСК
	y0_0: BOOL; //Нория 2
END_VAR"""
FB_DECL = """FUNCTION_BLOCK Noria_class
VAR_INPUT
	button: BOOL; //кнопка
	usl: BOOL; //условие
END_VAR
VAR_OUTPUT
	on: BOOL; //включена
END_VAR
VAR
	t_on: TON;
END_VAR
VAR RETAIN
	hours: INT;
END_VAR"""
FB_BODY = """t_on(IN:=(button AND usl), PT:=T#5S);
IF t_on.Q THEN
	on:=TRUE;
END_IF
IF Alarms_reset THEN
	on:=FALSE;
END_IF"""
MAIN_DECL = "PROGRAM Main\nVAR\nEND_VAR"
MAIN_BODY = """//Нория 2
Noria_2(button:=noria2_button, usl:=PUSK);
noria2_button_output:=noria2_button;
IF Noria_2.on THEN
	noria2_status:=1;
ELSE
	noria2_status:=0;
END_IF"""
BIND_DECL = "PROGRAM BIND\nVAR\nEND_VAR"
BIND_BODY = "PUSK:=x0_0;\ny0_0:=Noria_2.on;"

ENTRY = "{6198ad31-4b98-445c-927f-3258a0e82fe3}"
ST = "{3b83b776-fb25-43b8-99f2-3c507c9143fc}"
LD = "{32d3375e-c010-41e2-9e43-b2fbf4f2b374}"


def _entry(guid, name, type_guid, obj, parent="00000000-0000-0000-0000-000000000000"):
    return (f'<Single Type="{ENTRY}" Method="IArchivable"><Single Name="IsRoot" Type="bool">False</Single>'
            f'<Single Name="MetaObject" Type="{{81297157-7ec9-45ce-845e-84cab2b88ade}}" Method="IArchivable">'
            f'<Single Name="Guid" Type="System.Guid">{guid}</Single><Single Name="ParentGuid" Type="System.Guid">{parent}</Single>'
            f'<Single Name="Name" Type="string">{name}</Single><Single Name="TypeGuid" Type="System.Guid">{type_guid}</Single>'
            f'</Single>{obj}<Array Name="Path" Type="string"><Single Type="string">MyController</Single>'
            f'<Single Type="string">Application</Single></Array></Single>')


def _doc(part, text, impl=ST):
    typ = "{a9ed5b7e-75c5-4651-af16-d2c27e98cb94}" if part == "Interface" else impl
    return (f'<Single Name="{part}" Type="{typ}" Method="IArchivable"><Single Name="TextDocument" Method="IArchivable">'
            f'<Single Name="TextBlobForSerialisation" Type="string">{escape(text)}</Single></Single></Single>')


def _pou(guid, name, decl, body):
    return _entry(guid, name, plcme.T_POU, f'<Single Name="Object" Type="{{{plcme.T_POU}}}" Method="IArchivable">'
                  + _doc("Implementation", body) + _doc("Interface", decl) + "</Single>")


def _export(tmp_path, task_pous=("BIND", "Main"), gvl=GVL, main_body=MAIN_BODY, drawn=False) -> str:
    entries = [
        _entry("d1", "MyController", plcme.T_DEVICE, '<Single Name="Object" Method="IArchivable" />'),
        _entry("d2", "DI", plcme.T_DEVICE, '<Single Name="Object" Method="IArchivable" />', parent="d1"),
        _entry("a1", "Application", plcme.T_APPLICATION, '<Single Name="Object" Method="IArchivable" />', parent="d1"),
        _entry("g1", "GVL", plcme.T_GVL, f'<Single Name="Object" Type="{{{plcme.T_GVL}}}" Method="IArchivable">'
               + _doc("Interface", gvl) + "</Single>"),
        _entry("g2", "In_Out", plcme.T_GVL, f'<Single Name="Object" Type="{{{plcme.T_GVL}}}" Method="IArchivable">'
               + _doc("Interface", IO) + "</Single>"),
        _pou("p1", "Noria_class", FB_DECL, FB_BODY), _pou("p2", "Main", MAIN_DECL, main_body), _pou("p3", "BIND", BIND_DECL, BIND_BODY),
        _entry("t1", "MAST", plcme.T_TASK, f'<Single Name="Object" Type="{{{plcme.T_TASK}}}" Method="IArchivable">'
               '<Single Name="Kindoftask">Cyclic</Single><Single Name="Priority" Type="string">15</Single>'
               '<Single Name="Interval" Method="IArchivable"><Single Name="Time" Type="string">20</Single>'
               '<Single Name="Unit" Type="string">ms</Single></Single><List Name="PouList">'
               + "".join(f'<Single Method="IArchivable"><Single Name="Name" Type="string">{n}</Single></Single>' for n in task_pous)
               + "</List></Single>"),
    ]
    if drawn:
        entries.append(_entry("p4", "Instances", plcme.T_POU, f'<Single Name="Object" Type="{{{plcme.T_POU}}}" Method="IArchivable">'
                              f'<Single Name="Implementation" Type="{LD}" Method="IArchivable"><Single Name="Items">'
                              '<Single Name="Text" Type="string">Noria_6</Single><Single Name="Text" Type="string">noria2_button</Single>'
                              '</Single></Single>' + _doc("Interface", "PROGRAM Instances\nVAR\nEND_VAR") + "</Single>"))
    path = tmp_path / "line.export"
    path.write_text('<ExportFile><StructuredView Guid="{x}"><Single><List2 Name="EntryList">' + "".join(entries)
                    + "</List2></Single></StructuredView></ExportFile>", encoding="utf-8")
    return str(path)


def _files():
    return {str(p.relative_to(SEED)).replace(os.sep, "/"): p.read_bytes() for p in SEED.rglob("*")
            if p.is_file() and "__pycache__" not in p.parts}


def _server(calls):
    lines = [{"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": {}}, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}]
    lines += [{"jsonrpc": "2.0", "id": 10 + i, "method": "tools/call", "params": {"name": n, "arguments": a}}
              for i, (n, a) in enumerate(calls)]
    out = subprocess.run([sys.executable, str(SEED / "server.py")], input="\n".join(json.dumps(x) for x in lines) + "\n",
                         capture_output=True, text=True, timeout=60, encoding="utf-8").stdout.splitlines()
    return [json.loads(x) for x in out]


def test_the_tool_and_the_skill_pass_the_hub_check():
    meta, report = hub.check(_files())
    assert report["errors"] == [] and meta["name"] == "plc-kit" and meta["kind"] == "mcp"
    # XML namespace names are identifiers, not addresses: the check must not report them (the tool opens no connection)
    assert report["warnings"] == []
    assert [t.strip() for t in meta["tools"].split(",")] == [*TOOLS, *INTAKE_TOOLS, *MECHANISM_TOOLS]
    for file in SEED.glob("*.py"):
        imports = set()
        for node in ast.walk(ast.parse(file.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                imports.update(alias.name.split('.')[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imports.add(node.module.split('.')[0])
        assert not imports.intersection({"socket", "urllib", "http", "requests"}), file.name
        # The package equipment bridge launches only the installed sibling MCP over local stdio.
        if file.name != "plcequipmentgate.py":
            assert "subprocess" not in imports, file.name
    root = SEED.parent / "plc-project"
    files = {str(p.relative_to(root)).replace(os.sep, "/"): p.read_bytes() for p in root.rglob("*") if p.is_file()}
    meta, report = hub.check(files)
    assert report == {"errors": [], "warnings": []} and meta["name"] == "plc-project" and hub.doc_of(files) == "SKILL.md"
    body = files["SKILL.md"].decode("utf-8")
    assert all(x in body for x in ("plc-kit", "ebpro-cmtp", "plc_check", "plc_hmi_tags", "hub_propose", "plc_link",
                                   "plc_stage_update", "me_create", "me_update", "pics_find", "project-docs"))
    assert "mcp__plc_kit__plc_stage_update" in body
    assert "tool_describe" in body and "tool_call" in body
    assert "Пустой результат поиска" in body and "отключение сервера не подтверждено" in body
    root = SEED.parent / "project-docs"
    files = {str(p.relative_to(root)).replace(os.sep, "/"): p.read_bytes() for p in root.rglob("*") if p.is_file()}
    meta, report = hub.check(files)
    assert report == {"errors": [], "warnings": []} and meta["name"] == "project-docs"
    assert all(x in files["SKILL.md"].decode("utf-8") for x in ("doc_outline", "doc_export", "doc_check", "cmtp_render"))


def test_stages_are_the_same_in_the_tool_and_in_the_window():
    """plc_stage_update writes pipeline.json, the window «Агент SYSAI» reads it: one list of stages for both."""
    js = (SEED.parents[2] / "agents" / "desktop" / "lib" / "projects.js").read_text(encoding="utf-8")
    block = js[js.index("const STAGES = ["):js.index("];", js.index("const STAGES = ["))]
    import re
    assert re.findall(r"\['(\w+)', '([^']+)'", block) == [(k, title) for k, title, _ in plcstage.STAGES]
    assert re.search(r"const STATES = \[([^\]]+)\]", js).group(1).replace("'", "").split(", ") == list(plcstage.STATES)
    assert re.search(r"const FACTS = \[([^\]]+)\]", js).group(1).replace("'", "").split(", ") == list(plcstage.FACTS)
    # what a folder of results holds: the same list for the tool (it names the stray files) and the window (it moves them)
    results = re.search(r"const RESULTS = \{(.+?)\};", js).group(1)
    assert {k: tuple(re.findall(r"'([^']+)'", v)) for k, v in re.findall(r"(\w+): \[([^\]]+)\]", results)} == plcstage.RESULTS
    service = re.search(r"const SERVICE = \[([^\]]+)\];", js).group(1)
    # The Hub has one extra service receipt until the separately owned Desktop integration lands.
    assert set(plcstage.SERVICE) - set(re.findall(r"'([^']+)'", service)) <= {plcstage.GATE_SUFFIX}
    assert set(re.findall(r"'([^']+)'", service)) <= set(plcstage.SERVICE)
    # the scope of a project and the stages it leaves out: the window shows them skipped, the tool lets the later close
    skip = re.search(r"const SKIP = \{(.+?)\};", js).group(1)
    assert {k: tuple(re.findall(r"'([^']+)'", v)) for k, v in re.findall(r"(\w+): \[([^\]]*)\]", skip)} == plcstage.SKIP
    scopes = js[js.index("const SCOPES = ["):js.index("];", js.index("const SCOPES = ["))]
    assert tuple(re.findall(r"\['(\w+)', ", scopes)) == plcstage.SCOPES
    # several controllers: the stages that go once per controller and the two orders of the work
    assert tuple(re.findall(r"'(\w+)'", re.search(r"const UNIT_STAGES = \[([^\]]+)\]", js).group(1))) == plcstage.UNIT_STAGES
    assert tuple(re.findall(r"'(\w+)'", re.search(r"const ORDERS = \[([^\]]+)\]", js).group(1))) == plcstage.ORDERS


def test_the_scope_of_a_project_skips_the_stages_it_leaves_out(tmp_path):
    """«Только экраны»: no PLC program and no compilation to wait for — the screens close after the decisions, and
    «только ПЛК» goes from the build to the documents. A project without a scope is the whole of it, as before."""
    hmi = tmp_path / "hmi"
    hmi.mkdir()
    plcstage.update(str(hmi), facts={"scope": "hmi"})
    plcstage.update(str(hmi), "materials", "done")
    v = plcstage.update(str(hmi), "decisions", "done", facts={"panel": "cMT3072X", "language": "st"})
    assert v["next"] == "hmi" and v["scope"] == "hmi"
    assert [r["stage"] for r in v["stages"] if r["skipped"]] == ["plc", "build"]
    v = plcstage.update(str(hmi), "hmi", "done")
    assert v["next"] == "docs"
    plc = tmp_path / "plc"
    plc.mkdir()
    from test_plc_build_evidence import _project, compiled
    from test_plc_stage_gates import fixture_spec, fixture_verification
    native = _project(plc)
    compiled(native)
    fixture_verification(plc, native, fixture_spec(plc))
    for stage in ("materials", "decisions", "plc", "build"):
        v = plcstage.update(str(plc), stage, "done", facts={"scope": "plc"} if stage == "materials" else None)
    assert v["next"] == "docs" and [r["stage"] for r in v["stages"] if r["skipped"]] == ["hmi"]
    v = plcstage.update(str(plc), "docs", "done")
    assert v["next"] == ""
    full = tmp_path / "full"
    full.mkdir()
    plcstage.update(str(full), "materials", "done")
    with pytest.raises(plcstage.StageError, match="не готовы decisions, plc"):
        plcstage.update(str(full), "hmi", "done")
    assert plcstage.update(str(full))["scope"] == "full"
    with pytest.raises(plcstage.StageError, match="scope: full"):
        plcstage.update(str(full), facts={"scope": "screens"})
    with pytest.raises(plcstage.StageError, match="language: st или ld"):
        plcstage.update(str(full), facts={"language": "fbd"})


def test_closing_a_stage_names_what_does_not_belong_among_the_results(tmp_path):
    proj = tmp_path / "Линия 1"
    for rel in ("plc/Line.project", "plc/Main.st", "plc/gen/io.py", "hmi/Line.cmtp", "hmi/tags.csv", "docs/Руководство.docx",
                "docs/~$Руководство.docx", "_work/st/Main.st", "materials/ТЗ.md",
                # what Machine Expert and EasyBuilder keep next to an open project is theirs: it is not named
                "plc/Line.project.~u", "plc/Line-ivanov-PC7.opt", "plc/Line.Device.Application.precompilecache",
                "plc/Line.backup", "hmi/Line.cmtp.bak"):
        (proj / rel).parent.mkdir(parents=True, exist_ok=True)
        (proj / rel).write_text("x", encoding="utf-8")
    assert plcstage.extra(str(proj)) == ["plc/Main.st", "plc/gen/io.py", "hmi/tags.csv"]
    r = _server([("plc_stage_update", {"project_dir": str(proj), "stage": "materials", "state": "done"})])[2]["result"]
    got = json.loads(r["content"][0]["text"])
    assert got["extra"] == ["plc/Main.st", "plc/gen/io.py", "hmi/tags.csv"] and "_work" in got["extra_note"]
    for rel in ("plc/Main.st", "plc/gen/io.py", "hmi/tags.csv"):
        (proj / rel).unlink()
    r = _server([("plc_stage_update", {"project_dir": str(proj)})])[2]["result"]
    assert "extra" not in json.loads(r["content"][0]["text"])


def test_declarations_addresses_and_modbus():
    d = plcst.parse_declaration(GVL)
    v = {x["name"]: x for x in d["vars"]}
    assert d["kind"] == "gvl" and len(d["vars"]) == 9
    assert v["PUSK"]["address"] == "%MX0.0" and v["PUSK"]["comment"] == "ПУСК" and v["PUSK"]["type"] == "BOOL"
    assert v["noria2_hand_mode"]["group"] == "Нория 2 Входы" and v["Noria_2"]["type"] == "Noria_class"
    fb = plcst.parse_declaration(FB_DECL)
    assert (fb["kind"], fb["name"]) == ("function_block", "Noria_class")
    assert [(x["name"], x["section"], x["qualifiers"]) for x in fb["vars"]][-1] == ("hours", "VAR", ["RETAIN"])
    two = plcst.parse_declaration("VAR\n a, b : ARRAY [0..9] OF INT := [10(0)]; (* two *)\nEND_VAR")["vars"]
    assert [x["name"] for x in two] == ["a", "b"] and two[0]["init"] == "[10(0)]" and plcst.base_type(two[0]["type"]) == "INT"
    # bits numbered by byte (Schneider): %MX a.b is bit (a mod 2) * 8 + b of register a div 2
    assert plcst.modbus("%MX1.2") == {"register": 0, "one_based": 1, "registers": 1, "bit": 10}
    assert plcst.modbus("%MX33.5")["register"] == 16 and plcst.modbus("%MX33.5")["bit"] == 13
    assert plcst.modbus("%MW624") == {"register": 624, "one_based": 625, "registers": 1}
    assert plcst.modbus("%MD400")["register"] == 800 and plcst.modbus("%MD400")["registers"] == 2
    assert plcst.modbus("%IX0.1") is None and plcst.parse_address("%MX0.8") is None
    # ... and by word (bit 0..15 of the word)
    assert plcst.modbus("%MX454.9", word_bits=True) == {"register": 454, "one_based": 455, "registers": 1, "bit": 9}


def test_the_st_check_names_what_is_wrong():
    assert plcst.check_body(FB_BODY) == [] and plcst.check_body(MAIN_BODY) == []
    bad = plcst.check_body("IF a THEN\n b:=1;\nFOR i:=0 TO 3 DO\n x:=(1\nEND_WHILE\ny = 3;")
    text = " | ".join(f"{i['line']}: {i['text']}" for i in bad)
    assert "END_WHILE закрывает FOR" in text and "IF не закрыт" in text and "скобка ( не закрыта" in text and "вместо «:=»" in text
    assert plcst.check_body("// IF without end in a comment\nx := 'END_IF';") == []
    names = [n for n, _, dot in plcst.identifiers("t(IN:=(a AND b), PT:=T#5S); c.Q := 16#FF; // zzz") if not dot]
    assert names == ["t", "a", "AND", "b", "c"]


def test_reads_a_machine_expert_export(tmp_path):
    p = plcme.Project.load(_export(tmp_path, drawn=True))
    info = p.info()
    assert (info["controller"], info["application"], info["pous"], info["st"], info["graphic"]) == ("MyController", "Application", 4, 3, 1)
    assert info["programs"] == 3 and info["function_blocks"] == 1 and info["gvls"] == ["GVL", "In_Out"]
    assert info["tasks"] == [{"name": "MAST", "kind": "Cyclic", "priority": "15", "interval": "20ms", "pous": ["BIND", "Main"]}]
    assert info["variables"] == 16 and info["addressed"] == 7 and info["modbus"] == 7 and info["bit_numbering"] == "byte"
    assert p.pou("main")["body"] == MAIN_BODY and p.pou("Noria_class")["declaration"] == FB_DECL
    drawn = p.pou("Instances")
    assert drawn["language"] == "graphic" and drawn["uses"] == ["Noria_6", "noria2_button"] and drawn["body"] == ""
    with pytest.raises(plcme.PlcError, match="файл не читается"):
        plcme.Project.load(str(tmp_path / "x.project"))
    (tmp_path / "bad.export").write_text("<html/>", encoding="utf-8")
    with pytest.raises(plcme.PlcError, match="не экспорт"):
        plcme.Project.load(str(tmp_path / "bad.export"))


def test_addresses_conflicts_and_hmi_tags(tmp_path):
    p = plcme.Project.load(_export(tmp_path))
    a = p.addresses()
    assert a["ranges"]["M"]["count"] == 7 and a["ranges"]["M"]["last"] == "%MD400" and a["free"]["word"] == "%MW802"
    assert [(c["level"], c["a_address"], c["b_address"]) for c in a["conflicts"]] == [("warning", "%MX4.5", "%MX4.5")]
    tags = {t["name"]: t for t in p.hmi_tags()}
    assert tags["PUSK"]["weintek"] == {"type": "4x_Bit", "address": "100"} and tags["PUSK"]["kind"] == "bit"
    assert tags["noria2_hand_mode"]["weintek"] == {"type": "4x_Bit", "address": "110"}       # register 0, bit 10
    assert tags["noria2_status"]["weintek"] == {"type": "4x", "address": "625"} and tags["noria2_status"]["kind"] == "word"
    assert tags["noria2_speed"]["kind"] == "real" and tags["noria2_speed"]["register"] == 800
    # a word over the bits of its register is an error; bits 8..15 switch the whole project to numbering by word
    over = plcme.Project.load(_export(tmp_path, gvl=GVL.replace("END_VAR", "\tw0 AT %MW0:INT;\nEND_VAR")))
    assert any(c["level"] == "error" and "одну память" in c["text"] for c in over.addresses()["conflicts"])
    word = plcme.Project.load(_export(tmp_path, gvl="VAR_GLOBAL\n\ta AT %MX3.9:BOOL;\n\tb AT %MX3.1:BOOL;\nEND_VAR", main_body=""))
    assert word.info()["bit_numbering"] == "word" and [t["register"] for t in word.hmi_tags()] == [3, 3]
    assert [t["bit"] for t in word.hmi_tags()] == [1, 9]


def test_check_and_style(tmp_path):
    p = plcme.Project.load(_export(tmp_path))
    issues = p.check()
    assert [i for i in issues if i["level"] == "error"] == []
    assert [i["text"] for i in issues if i["level"] == "warning"] == ["один адрес %MX4.5: noria2_button и noria2_button_output"]
    broken = plcme.Project.load(_export(tmp_path, task_pous=("Main", "Trier1"),
                                        main_body=MAIN_BODY.replace("END_IF", "").replace("PUSK);", "PUSK);\nghost := 1;")))
    text = " | ".join(f"{i['where']}: {i['text']}" for i in broken.check() if i["level"] != "info")
    assert "задача MAST: вызывает Trier1" in text and "Main: IF не закрыт" in text and "Main: имя ghost нигде не объявлено" in text
    st = p.style()
    cls = st["classes"][0]
    assert (cls["name"], cls["inputs"], cls["outputs"], cls["timers"], cls["retain"]) == ("Noria_class", ["button", "usl"], ["on"], ["t_on"], ["hours"])
    assert cls["instances"] == ["Noria_2", "Noria_6"]
    roles = {x["name"]: x["role"] for x in st["programs"]}
    assert roles == {"Main": "вызовы блоков механизмов", "BIND": "привязка входов и выходов к именам"}
    assert st["naming"]["case"] == "snake_case" and st["naming"]["class_suffix"] == "_class" and st["naming"]["io_names"] == ["xN_N", "yN_N"]
    assert st["naming"]["comments"]["russian"] and st["address_conflicts"] == 1
    md = plcme.style_markdown(st)
    assert "# Стиль проекта ПЛК «line»" in md and "| `Noria_class` | 2 | 1 | 1 | 1 |" in md and "Нория 2 Входы" in md


def test_the_st_folder_and_plcopen_keep_every_character(tmp_path):
    p = plcme.Project.load(_export(tmp_path, drawn=True))
    files = plcbuild.write_dir(p, str(tmp_path / "st"))
    assert sorted(os.path.basename(f) for f in files) == ["BIND.st", "GVL.st", "In_Out.st", "Instances.st", "Main.st", "Noria_class.st", "project.json"]
    (tmp_path / "st" / "Instances.st").unlink()                 # a drawn POU is only a note in the folder
    back = plcbuild.load_dir(str(tmp_path / "st"))

    def sig(x):
        return (sorted((u["name"], u["kind"], u["declaration"], u["body"]) for u in x.pous if u["language"] == "st"),
                sorted((g["name"], g["declaration"]) for g in x.gvls), [(t["name"], t["interval"], t["pous"]) for t in x.tasks])
    assert sig(back) == sig(p) and back.source == "st-folder" and back.controller == "MyController"
    blob, skipped = plcbuild.to_plcopen(p)
    assert skipped == ["Instances"] and blob.startswith(b'<?xml version="1.0" encoding="utf-8"?>')
    (tmp_path / "out.xml").write_bytes(blob)
    again = plcme.Project.load(str(tmp_path / "out.xml"))
    assert sig(again) == sig(p) and again.source == "plcopen"
    assert [(v["name"], v["address"], v["type"]) for v in again.variables()] == [(v["name"], v["address"], v["type"]) for v in back.variables()]
    text = blob.decode("utf-8")
    assert '<variable name="PUSK" address="%MX0.0">' in text and '<task name="MAST" interval="PT0.02S" priority="15">' in text
    assert 'pouType="functionBlock"' in text and "plcopenxml/globalvars" in text and "interfaceasplaintext" in text
    # PLCopen written by another tool (no plain-text declarations): the declaration is rebuilt from the elements
    plain = text.replace("interfaceasplaintext", "other")
    (tmp_path / "plain.xml").write_text(plain, encoding="utf-8")
    rebuilt = plcme.Project.load(str(tmp_path / "plain.xml"))
    assert {v["name"]: (v["address"], v["type"], v["comment"]) for v in rebuilt.variables()}["noria2_status"] == ("%MW624", "INT", "статус")
    assert rebuilt.pou("Noria_class")["declaration"].startswith("FUNCTION_BLOCK Noria_class\nVAR_INPUT")


def test_a_project_written_from_nothing_builds(tmp_path):
    src = tmp_path / "plc"
    src.mkdir()
    (src / "project.json").write_text(json.dumps({"name": "New", "controller": "TM241", "tasks": [
        {"name": "MAST", "interval": "10ms", "pous": ["Main"]}]}), encoding="utf-8")
    (src / "GVL.st").write_text("VAR_GLOBAL\n\tstart AT %MX0.0 : BOOL; // пуск\n\tspeed AT %MW10 : INT := 5;\nEND_VAR\n", encoding="utf-8")
    (src / "Motor.st").write_text("TYPE Motor :\nSTRUCT\n\ton : BOOL;\n\thours : DINT;\nEND_STRUCT\nEND_TYPE\n", encoding="utf-8")
    (src / "Scale.st").write_text("FUNCTION Scale : REAL\nVAR_INPUT\n\traw : INT;\nEND_VAR\nScale := INT_TO_REAL(raw) / 10.0;\n", encoding="utf-8")
    (src / "Main.st").write_text("PROGRAM Main\nVAR\n\tm : Motor;\n\tv : REAL;\nEND_VAR\nm.on := start;\nv := Scale(raw := speed);\n", encoding="utf-8")
    p = plcbuild.load_dir(str(src))
    assert [(x["name"], x["kind"]) for x in p.pous] == [("Main", "program"), ("Scale", "function")] and [t["name"] for t in p.types] == ["Motor"]
    assert p.pou("Scale")["body"] == "Scale := INT_TO_REAL(raw) / 10.0;" and p.pou("Scale")["returns"] == "REAL"
    issues = [i for i in p.check() if i["level"] != "info"]
    assert issues == []                                        # INT_TO_REAL is a conversion of the standard library
    blob, skipped = plcbuild.to_plcopen(p)
    text = blob.decode("utf-8")
    assert skipped == [] and '<dataType name="Motor">' in text and "<struct>" in text and "<returnType>" in text
    assert '<task name="MAST" interval="PT0.01S"' in text and '<simpleValue value="5" />' in text
    (src / "Bad.st").write_text("x := 1;\n", encoding="utf-8")
    with pytest.raises(plcme.PlcError, match="Bad.st: файл ST должен начинаться"):
        plcbuild.load_dir(str(src))


def test_server_reads_checks_and_builds(tmp_path):
    exp = _export(tmp_path)
    out = tmp_path / "out"
    replies = _server([
        ("plc_info", {"path": exp}), ("plc_pous", {"path": exp}), ("plc_pou", {"path": exp, "name": "Main"}),
        ("plc_variables", {"path": exp, "filter": "noria2", "addressed": True}), ("plc_addresses", {"path": exp}),
        ("plc_hmi_tags", {"path": exp, "filter": "нория 2", "out_file": str(out / "tags.csv")}), ("plc_check", {"path": exp}),
        ("plc_style", {"path": exp, "out_file": str(out / "style.md")}), ("plc_export_st", {"path": exp, "out_dir": str(out / "st")}),
        ("plc_build", {"src_dir": str(out / "st"), "out_file": str(out / "plc.xml")}), ("plc_info", {"path": str(out / "st")}),
        ("plc_info", {"path": str(tmp_path / "x.project")}), ("plc_pou", {"path": exp, "name": "Nope"}),
    ])
    assert replies[0]["result"]["serverInfo"] == {"name": "plc-kit", "title": "ПЛК: Machine Expert, ST и LD", "version": "2.21.0"}
    assert [t["name"] for t in replies[1]["result"]["tools"]] == [
        *INTAKE_TOOLS, *MECHANISM_TOOLS, *TOOLS,
        "plc_contract_validate", "plc_contract_trace", "plc_contract_plan_review", "plc_contract_generate_draft",
    ]
    r = [x["result"] for x in replies[2:]]
    assert json.loads(r[0]["content"][0]["text"])["pous"] == 3
    assert [x["name"] for x in json.loads(r[1]["content"][0]["text"])["pous"]] == ["Noria_class", "Main", "BIND"]
    assert r[2]["content"][0]["text"] == MAIN_DECL + "\n\n" + MAIN_BODY
    assert json.loads(r[3]["content"][0]["text"])["count"] == 5
    assert json.loads(r[4]["content"][0]["text"])["free"]["word"] == "%MW802"
    tags = json.loads(r[5]["content"][0]["text"])
    assert [t["name"] for t in tags["tags"]] == ["noria2_hand_mode", "noria2_button", "noria2_button_output", "noria2_status", "noria2_speed"]
    assert (out / "tags.csv").read_text(encoding="utf-8-sig").splitlines()[1] == "noria2_hand_mode;BOOL;bit;%MX1.2;0;10;4x_Bit;110;Нория 2 Входы;ручной режим"
    assert json.loads(r[6]["content"][0]["text"])["summary"] == {"error": 0, "warning": 1, "info": 0}
    assert (out / "style.md").read_text(encoding="utf-8").startswith("# Стиль проекта ПЛК «line»") and r[7]["structuredContent"]["classes"]
    assert len(r[8]["structuredContent"]["files"]) == 6
    assert r[9]["structuredContent"]["written"] and "Импорт PLCopenXML" in r[9]["content"][0]["text"]
    assert plcme.Project.load(str(out / "plc.xml")).pou("Main")["body"] == MAIN_BODY
    assert json.loads(r[10]["content"][0]["text"])["source"] == "st-folder"
    assert r[11]["isError"] and "файл не читается" in r[11]["content"][0]["text"]
    assert r[12]["isError"] and "нет POU «Nope»" in r[12]["content"][0]["text"]
    # a broken project is not written unless forced
    (out / "st" / "Main.st").write_text(MAIN_DECL + "\n\nIF PUSK THEN\n\tnoria2_status := 1;\n", encoding="utf-8")
    again = _server([("plc_build", {"src_dir": str(out / "st"), "out_file": str(out / "nope.xml")}),
                     ("plc_build", {"src_dir": str(out / "st"), "out_file": str(out / "bad.xml"), "force": True})])
    assert again[2]["result"]["isError"] and "IF не закрыт" in again[2]["result"]["content"][0]["text"] and not (out / "nope.xml").exists()
    assert again[3]["result"]["structuredContent"]["written"] and (out / "bad.xml").exists()


# ------------------------------------------------------------------------------------- .project, the link, the stages
def test_project_file_that_is_not_one_is_refused(tmp_path):
    """Reading and writing real `.project` files — tests/test_hub_seed_plc_project.py. Here: what is not a project."""
    (tmp_path / "junk.project").write_bytes(b"not a project at all")
    with pytest.raises(plcproj.ProjectFileError, match="не файл проекта"):
        plcproj.probe(str(tmp_path / "junk.project"))
    broken = tmp_path / "broken.project"
    broken.write_bytes(plcproj.MAGIC_CLOSED + bytes(range(256)) * 4)          # the head of a container, garbage inside
    with pytest.raises(plcproj.ProjectFileError, match="не разобран"):
        plcproj.probe(str(broken))
    replies = _server([("plc_info", {"path": str(broken)}), ("plc_pous", {"path": str(tmp_path / "junk.project")})])
    r = [x["result"] for x in replies[2:]]
    assert r[0]["isError"] and "не разобран" in r[0]["content"][0]["text"]
    assert r[1]["isError"] and "не файл проекта" in r[1]["content"][0]["text"]


def test_panel_screen_comes_from_the_catalog_not_from_a_guess():
    """Старая таблица инструмента держала cMT3072X = 1024×600, cMT3072 = 800×480, cMT2078X = 1024×600 — по листам
    данных Weintek наоборот: экраны рисовались бы не под ту панель."""
    for model, res in (("cMT3072X", [800, 480]), ("cMT3072", [1024, 600]), ("cMT2078X", [800, 480]),
                       ("cMT3108XH", [1280, 800]), ("ETG-CP-070", [800, 480]), ("МТ8071iЕ", [800, 480])):
        p = plclink.panel(model)
        assert p["known"] and p["resolution"] == res and p["resolution_source"], model
    d = plclink.decide("TM241CE40R", "15к42")
    assert not d["sure"] and any("нет в каталоге" in a and "не угадываем" in a for a in d["ask"])
    d = plclink.decide("TM241CE40R", "cMT-SVR-100")
    assert any("без своего экрана" in a and "1920x1080" in a for a in d["ask"])
    d = plclink.decide(text="ПЛК TM241CE40T, панель ONI ETG-CP-070, Modbus TCP")
    assert (d["link"], d["panel"]["model"], d["panel"]["resolution"], d["panel"]["file"]) == \
        ("modbus_tcp", "ETG-CP-070", [800, 480], ".fsprj")


def test_link_is_decided_from_the_models():
    d = plclink.decide("TM241CE40R", "cMT3072X")
    assert (d["link"], d["sure"], d["panel"]["resolution"], d["panel"]["file"]) == ("opcua", True, [800, 480], ".cmtp")
    assert d["project_json"] == {"link": {"kind": "opcua", "lists": ["GVL"]}}
    d = plclink.decide("TM241CE24T", "MT8071iE")
    assert (d["link"], d["sure"], d["panel"]["resolution"], d["panel"]["file"]) == ("modbus_tcp", True, [800, 480], ".emtp")
    assert plclink.decide("TM241C24R", "cMT3072X")["link"] == "modbus_rtu"          # no Ethernet on the controller
    d = plclink.decide("TM241CE40R", "MT8071iE", wish="OPC UA")
    assert d["link"] == "" and "панель MT8071iE" in d["ask"][0]
    assert plclink.decide("TM241CE40R", "cMT3072X", wish="modbus tcp")["link"] == "modbus_tcp"
    d = plclink.decide(text="Шкаф управления на базе ПЛК TM251MESE, панель оператора Weintek cMT3102X, обмен по OPC UA.")
    assert (d["link"], d["controller"]["model"], d["panel"]["model"]) == ("opcua", "TM251MESE", "cMT3102X")
    d = plclink.decide(text="Контроллер Овен ПЛК210, панель ИП320")
    assert d["link"] == "" and len(d["ask"]) == 2
    d = plclink.decide("TM221CE24R", "MT8071iE")
    assert any("Machine Expert Basic" in a for a in d["ask"])


def test_opcua_tags_checks_and_stages(tmp_path):
    src = tmp_path / "plc"
    src.mkdir()
    (src / "GVL.st").write_text("{attribute 'symbol' := 'readwrite'}\nVAR_GLOBAL\n\t//Нория 1\n\tStart_1: BOOL; //пуск\n"
                                "\tSpeed_1: REAL;\n\tHours_1: UDINT;\n\tNoria_1: Noria;\nEND_VAR\n", encoding="utf-8")
    (src / "Internal.st").write_text("VAR_GLOBAL\n\ttick: INT;\nEND_VAR\n", encoding="utf-8")
    (src / "Noria.st").write_text("FUNCTION_BLOCK Noria\nVAR_INPUT\n\trun: BOOL;\nEND_VAR\n\n;\n", encoding="utf-8")
    (src / "Main.st").write_text("PROGRAM Main\nVAR\nEND_VAR\n\nNoria_1(run := Start_1);\ntick := tick + 1;\n", encoding="utf-8")
    meta = {"name": "Line", "controller": "TM241CE40R", "panel": "cMT3072X", "link": {"kind": "opcua", "lists": ["GVL"]},
            "tasks": [{"name": "MAST", "interval": "20ms", "pous": ["Main"]}]}
    (src / "project.json").write_text(json.dumps(meta), encoding="utf-8")
    p = plcbuild.load_dir(str(src))
    assert p.link == {"kind": "opcua", "lists": ["GVL"]} and p.info()["link"]["kind"] == "opcua"
    assert [(t["name"], t["type"], t["kind"], t["node"]) for t in p.hmi_tags()] == [
        ("GVL.Start_1", "BOOL", "bit", "s:GVL.Start_1"), ("GVL.Speed_1", "REAL", "real", "s:GVL.Speed_1"),
        ("GVL.Hours_1", "UDINT", "dword", "s:GVL.Hours_1")]
    assert [i for i in p.check() if i["level"] != "info"] == []
    # the number the M241 / M251 server gives a variable, and the panel's tags against the program
    assert plcme.m241_node_id("VariableList.HMI_Err_DP_22_1") == 932174207
    assert p.numeric_nodes() and p.hmi_tags()[0]["node_m241"] == f"ns:2;i:{plcme.m241_node_id('GVL.Start_1')}"
    assert plcme.panel_type("WORD") == "UINT" and plcme.panel_type("bool") == "BOOL"
    r = p.tag_check([{"name": "GVL.Start_1", "type": "BOOL", "node": f"ns:2;i:{plcme.m241_node_id('GVL.Start_1')}"},
                     {"name": "GVL.Speed_1", "type": "INT"}, {"name": "GVL.Hours_1", "type": "UDINT", "node": "ns:2;i:5"},
                     "GVL.Stop_9", "GVL.Noria_1", "gvl.start_1"])
    assert r["ok"] == 1 and r["missing"] == ["GVL.Stop_9"] and r["unused"] == 0
    assert r["type"] == [{"name": "GVL.Speed_1", "panel": "INT", "plc": "REAL"}]
    assert r["node"] == [{"name": "GVL.Hours_1", "panel": 5, "plc": plcme.m241_node_id("GVL.Hours_1")}]
    assert r["not_plain"] == [{"name": "GVL.Noria_1", "type": "Noria"}]
    (src / "GVL.st").write_text("VAR_GLOBAL\n\tStart_1: BOOL;\n\tNoria_1: Noria;\nEND_VAR\n", encoding="utf-8")
    meta["link"]["lists"] = ["GVL", "Nope"]
    (src / "project.json").write_text(json.dumps(meta), encoding="utf-8")
    texts = [i["text"] for i in plcbuild.load_dir(str(src)).check()]
    assert any("Nope для OPC UA" in t for t in texts) and any("attribute 'symbol'" in t for t in texts)
    # the stages of the project
    proj = tmp_path
    with pytest.raises(plcstage.StageError, match="не готовы materials, decisions"):
        plcstage.update(str(proj), "plc", "done")
    plcstage.update(str(proj), "materials", "done", "12 механизмов, 96 сигналов")
    v = plcstage.update(str(proj), "decisions", "done", facts={"controller": "TM241CE40R", "link": "opcua"})
    assert v["next"] == "plc" and v["facts"] == {"controller": "TM241CE40R", "link": "opcua"}
    plcstage.update(str(proj), "plc", "done")
    with pytest.raises(plcstage.StageError, match="не готовы build"):
        plcstage.update(str(proj), "hmi", "done")
    v = plcstage.update(str(proj))
    assert [r["state"] for r in v["stages"]] == ["done", "done", "done", "todo", "todo", "todo"] and v["next"] == "build"
    with pytest.raises(plcstage.StageError, match="нет такого поля"):
        plcstage.update(str(proj), facts={"password": "x"})
    replies = _server([("plc_hmi_tags", {"path": str(src), "out_file": str(tmp_path / "tags.csv")}),
                       ("plc_link", {"controller": "TM241CE40R", "panel": "cMT3072X"}),
                       ("plc_stage_update", {"project_dir": str(proj), "stage": "build", "state": "problem", "note": "нет Machine Expert"}),
                       ("plc_stage_update", {"project_dir": str(tmp_path / "none"), "stage": "plc", "state": "work"})])
    r = [x["result"] for x in replies[2:]]
    tags = json.loads(r[0]["content"][0]["text"])
    assert tags["link"] == "opcua" and tags["add_tags"] == [{"name": "GVL.Start_1", "type": "BOOL"}]
    assert (tmp_path / "tags.csv").read_text(encoding="utf-8-sig").splitlines() == ["name;type;kind;node;group;comment",
                                                                                    "GVL.Start_1;BOOL;bit;s:GVL.Start_1;;"]
    assert r[1]["structuredContent"]["link"] == "opcua" and r[1]["content"][0]["text"].startswith("Связь: OPC UA")
    assert json.loads(r[2]["content"][0]["text"])["stages"][3]["note"] == "нет Machine Expert"
    assert json.loads((proj / "pipeline.json").read_text(encoding="utf-8"))["stages"]["build"]["state"] == "problem"
    assert r[3]["isError"] and "нет папки проекта" in r[3]["content"][0]["text"]


def test_tables_come_in_pages_and_say_what_is_left(tmp_path):
    """An answer stays in the conversation and is paid for with every next request: a table is never dumped whole."""
    exp = _export(tmp_path)
    replies = _server([("plc_variables", {"path": exp}), ("plc_variables", {"path": exp, "limit": 4}),
                       ("plc_variables", {"path": exp, "limit": 4, "offset": 4}), ("plc_variables", {"path": exp, "limit": 4, "offset": 400}),
                       ("plc_hmi_tags", {"path": exp, "limit": 2}), ("plc_check", {"path": exp, "limit": 1})])
    whole, first, second, past, tags, check = (json.loads(x["result"]["content"][0]["text"]) for x in replies[2:])
    assert whole["count"] == len(whole["variables"]) == whole["returned"] and "next_offset" not in whole  # small: all of it
    assert first["count"] == whole["count"] and first["returned"] == 4 and first["next_offset"] == 4
    assert "filter" in first["more"] and "offset=4" in first["more"]
    assert [v["name"] for v in first["variables"] + second["variables"]] == [v["name"] for v in whole["variables"][:8]]
    assert past["returned"] == 0 and past["variables"] == [] and past["count"] == whole["count"]
    assert tags["returned"] == 2 and tags["count"] > 2 and len(tags["tags"]) == 2 and tags["next_offset"] == 2
    assert check["summary"]["warning"] == check["count"] == 1 and len(check["issues"]) == 1
    limits = {t["name"]: t["inputSchema"]["properties"] for t in replies[1]["result"]["tools"]}
    for name in ("plc_variables", "plc_hmi_tags", "plc_io", "plc_check"):
        assert {"limit", "offset"} <= set(limits[name]), name


GOOD_MAIN = """PROGRAM Main
VAR
\tstep : INT;
\tspeed : REAL;
\tpause : TON;
\ttext : STRING := 'готово; (* не комментарий *)';
END_VAR
// a comment with && and != inside
pause(IN := step > 0, PT := T#1m30s);
IF pause.Q AND NOT (step <> 3) THEN
\tspeed := INT_TO_REAL(step) * 1.5; (* x == y *)
\tstep := REAL_TO_INT(speed) + TO_INT(speed);
END_IF
"""


def _errors(tmp_path, main=GOOD_MAIN, meta=None, extra=None):
    src = tmp_path / "mut"
    src.mkdir(exist_ok=True)
    for f in src.iterdir():
        f.unlink()
    (src / "Main.st").write_text(main, encoding="utf-8")
    for name, text in (extra or {}).items():
        (src / name).write_text(text, encoding="utf-8")
    (src / "project.json").write_text(json.dumps(meta or {"name": "m", "tasks": [{"name": "MAST", "interval": "20ms", "pous": ["Main"]}]}),
                                      encoding="utf-8")
    return [i["text"] for i in plcbuild.load_dir(str(src)).check() if i["level"] == "error"]


def test_what_the_compiler_refuses_outright_is_an_error_before_the_build(tmp_path):
    """Mistakes a model makes when it writes ST the way it writes C or Pascal: each stops the build in Machine Expert,
    so each is an error here (not a warning the agent may pass by)."""
    assert _errors(tmp_path) == []                            # the same code, written right: nothing
    body = {
        "&&": ("IF pause.Q AND NOT", "IF pause.Q && NOT", "«&&»"),
        "||": ("pause.Q AND", "pause.Q ||", "«||»"),
        "!=": ("step <> 3", "step != 3", "«!=»"),
        "==": ("step > 0", "step == 0", "«==»"),
        "!": ("NOT (step", "!(step", "«!»"),
        "+=": ("step := REAL_TO_INT(speed) + TO_INT(speed);", "step += 1;", "«+=»"),
        "comment": ("(* x == y *)", "(* x = y", "комментарий (* не закрыт"),
        "string": ("PT := T#1m30s);", "PT := T#1m30s); text := 'обрыв;", "строка в кавычках"),
        "time": ("T#1m30s", "T#90sec", "время «T#90sec»"),
        "time2": ("T#1m30s", "T#1.5", "время «T#1.5»"),
        "conversion": ("INT_TO_REAL(step)", "INT_TO_FLOAT(step)", "преобразования INT_TO_FLOAT нет"),
        "end": ("END_IF\n", "END_IF\nEND_PROGRAM\n", "END_PROGRAM в коде"),
        "var": ("IF pause.Q", "VAR\n\tn : INT;\nEND_VAR\nIF pause.Q", "VAR в коде"),
        "block": ("END_IF\n", "END_IF;\nEND_WHILE\n", "END_WHILE без WHILE"),
    }
    for name, (old, new, said) in body.items():
        assert old in GOOD_MAIN, name
        got = _errors(tmp_path, GOOD_MAIN.replace(old, new, 1))
        assert any(said in t for t in got), (name, got)
    assert any("имя TO занято языком" in t for t in _errors(tmp_path, GOOD_MAIN.replace("\tstep : INT;", "\tstep : INT;\n\tTO : INT;")))
    # the tasks of project.json: what Machine Expert takes
    fb = {"Motor.st": "FUNCTION_BLOCK Motor\nVAR_INPUT\n\ton : BOOL;\nEND_VAR\n"}
    task = lambda **kw: {"name": "m", "tasks": [{"name": "MAST", "interval": "20ms", "pous": ["Main"], **kw}]}  # noqa: E731
    assert any("не программа" in t for t in _errors(tmp_path, meta=task(pous=["Motor"]), extra=fb))
    assert any("приоритет «40»" in t for t in _errors(tmp_path, meta=task(priority=40)))
    assert any("период «быстро»" in t for t in _errors(tmp_path, meta=task(interval="быстро")))
    assert any("имя задачи" in t for t in _errors(tmp_path, meta=task(name="Main task")))
    assert _errors(tmp_path, meta=task(interval="T#100ms", priority=1)) == []


def _spec():
    return {
        "project": {"name": "Линия 1", "controller": "TM241CE40R", "panel": "cMT3072X", "link": "opcua"},
        "expected": {"mechanisms": 2, "signals": 6},
        "types": {"noria": {"title": "Нория", "in": ["speed", "belt"], "out": ["run"], "optional": ["vfd_ready"]},
                  "conveyor": {"title": "Конвейер", "in": ["speed"], "out": ["run"]}},
        "mechanisms": [
            {"id": "N1", "type": "noria", "title": "Нория 1", "in": {"speed": "DI.I0", "belt": "DI.I1"}, "out": {"run": "DQ.Q0"},
             "interlocks": {"requires_running": ["C1"]}, "src": "Э3 лист 7"},
            {"id": "C1", "type": "conveyor", "title": "Конвейер 1", "in": {"speed": "DI.I2"}, "out": {"run": "DQ.Q1"},
             "src": "Э3 лист 8"}],
        "signals": [{"id": "EStop", "title": "Аварийный стоп", "dir": "in", "channel": "DI.I5", "src": "Э3 лист 2"}],
    }


def test_the_specification_is_complete_only_when_nothing_of_the_scheme_is_missing(tmp_path):
    import plcspec
    proj = tmp_path / "Линия 1"
    r = _server([("plc_spec_new", {"project_dir": str(proj)}), ("plc_spec_check", {"project_dir": str(proj)})])
    file = proj / "_work" / "spec" / "project.spec.json"
    assert file.is_file() and json.loads(file.read_text(encoding="utf-8"))["project"]["name"] == "Линия 1"
    empty = json.loads(r[3]["result"]["content"][0]["text"])
    assert not r[3]["result"].get("isError") and not empty["summary"]["complete"]      # an empty one is not a specification yet
    assert any("expected.mechanisms" in i["text"] for i in empty["issues"])
    assert "уже есть" in _server([("plc_spec_new", {"project_dir": str(proj)})])[2]["result"]["content"][0]["text"]

    good = plcspec.check(_spec())
    assert good["issues"] == [] and good["summary"] == {
        "mechanisms": 2, "signals": 6, "inputs": 4, "outputs": 2, "by_type": {"noria": 1, "conveyor": 1},
        "without_channel": 0, "errors": 0, "warnings": 0, "complete": True,
        # no template yet: the channels are checked against the controller by the catalog (TM241CE40R: 24 DI, 16 DQ)
        "channels_checked_by": "catalog", "controller_channels": 40, "controller_channels_free": 34}

    def errors(change):
        s = _spec()
        change(s)
        return [i["text"] for i in plcspec.check(s)["issues"] if i["level"] == "error"]
    assert any("не хватает 1" in t for t in errors(lambda s: s["mechanisms"].pop()) if "механизмов" in t)
    assert any("speed, belt" in t or "belt" in t for t in errors(lambda s: s["mechanisms"][0]["in"].pop("belt")))
    assert any("два сигнала" in t and "N1.speed" in t for t in errors(lambda s: s["mechanisms"][1]["in"].update(speed="DI.I0")))
    # a mechanism signal repeated in «signals» (the slip in the field on 19.11): the message says what to remove
    dup = errors(lambda s: s["signals"].append({"id": "N1_speed", "title": "x", "dir": "in", "channel": s["mechanisms"][0]["in"]["speed"]}))
    assert any("повторён в signals" in t for t in dup), dup
    assert any("это выход контроллера" in t for t in errors(lambda s: s["mechanisms"][0]["in"].update(speed="DQ.Q7")))
    assert any("механизма C9" in t for t in errors(lambda s: s["mechanisms"][0]["interlocks"].update(stops=["C9"])))
    assert any("не описан в types" in t for t in errors(lambda s: s["mechanisms"][0].update(type="шнек")))
    assert any("id повторяется" in t for t in errors(lambda s: s["mechanisms"][1].update(id="n1")))
    assert any("Устройство.Канал" in t for t in errors(lambda s: s["mechanisms"][0]["out"].update(run="Q0")))
    assert any("пересчитайте по схеме" in t for t in errors(lambda s: s.pop("expected")))
    # a signal the kind does not know, a mechanism nobody can check, a signal without a channel — remarks, not errors
    s = _spec()
    s["expected"]["signals"] = 7
    s["mechanisms"][0]["in"]["plug"] = ""
    s["mechanisms"][1].pop("src")
    got = plcspec.check(s)
    assert got["summary"]["complete"] and got["summary"]["warnings"] == 3 and got["summary"]["without_channel"] == 1

    # against the controller of a template: a channel that is not there, an input the template knows as an output
    channels = [{"device": "DI", "channel": f"I{i}", "direction": "input"} for i in range(6)] + \
               [{"device": "DQ", "channel": "Q0", "direction": "output"}, {"device": "DQ", "channel": "Q9", "direction": "output"}]
    spec = _spec()
    got = plcspec.check(spec, channels)
    assert [i["text"] for i in got["issues"]] == ["канала DQ.Q1 в контроллере шаблона нет (plc_io покажет, какие есть)"]
    assert got["summary"]["template_channels"] == 8 and got["summary"]["template_channels_free"] == 3
    assert plcspec.io_changes(spec)[:2] == [{"device": "DI", "channel": "I0", "variable": "N1_speed"},
                                            {"device": "DI", "channel": "I1", "variable": "N1_belt"}]

    # the stage «materials» says what the specification says
    file.write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
    r = _server([("plc_stage_update", {"project_dir": str(proj), "stage": "materials", "state": "done"}),
                 ("plc_spec_check", {"project_dir": str(proj), "io_map": True})])
    stage = json.loads(r[2]["result"]["content"][0]["text"])
    assert stage["spec"] == {"mechanisms": 2, "signals": 6, "errors": 0, "warnings": 0, "complete": True}
    checked = json.loads(r[3]["result"]["content"][0]["text"])
    assert not r[3]["result"].get("isError") and checked["io_map"]["count"] == 6
    other = tmp_path / "Линия 2"
    other.mkdir()
    r = _server([("plc_stage_update", {"project_dir": str(other), "stage": "materials", "state": "done"})])
    assert "plc_spec_new" in json.loads(r[2]["result"]["content"][0]["text"])["spec_note"]


def test_two_controllers_go_stage_by_stage_or_one_after_another(tmp_path):
    """Two cabinets on one object, one on Machine Expert and one on Haiwell: the program, the build and the screens go
    once per controller. By turns («sequential») the second waits for the first; together every stage shows both."""
    d = str(tmp_path)
    units = [{"id": "PLC1", "title": "Шкаф 1", "controller": "TM241CE40R"},
             {"id": "PLC2", "title": "Шкаф 2", "controller": "T60S0T", "language": "ld"}]
    v = plcstage.update(d, facts={"units": units, "order": "sequential"})
    assert [s["title"] for s in v["steps"]] == ["Материалы", "Решения", "ПЛК 1", "ПЛК 2", "Документы"]
    plcstage.update(d, "materials", "done")
    plcstage.update(d, "decisions", "done")
    with pytest.raises(plcstage.StageError, match="unit — PLC1, PLC2"):
        plcstage.update(d, "plc", "work")
    with pytest.raises(plcstage.StageError, match="общий"):
        plcstage.update(d, "docs", "work", unit="PLC1")
    v = plcstage.update(d, "plc", "done", unit="plc1")
    assert (v["next"], v["next_unit"]) == ("build", "PLC1")
    with pytest.raises(plcstage.StageError, match="PLC1: build"):
        plcstage.update(d, "plc", "done", unit="PLC2")
    v = plcstage.update(d, "build", "problem", "нет Machine Expert на этом ПК", unit="PLC1")
    assert not v["hmi_allowed"]
    with pytest.raises(plcstage.StageError, match="PLC1: build"):
        plcstage.update(d, "hmi", "done", unit="PLC1")
    assert [u["state"] for u in v["stages"][2]["units"]] == ["done", "todo"]
    with pytest.raises(plcstage.StageError, match="PLC1: build"):
        plcstage.update(d, "docs", "done")
    # together: the strip keeps the six stages, each with a mark per controller
    v = plcstage.update(d, facts={"order": "parallel"})
    assert [s["stage"] for s in v["steps"]] == [k for k, _, _ in plcstage.STAGES]
    assert [u["title"] for u in v["stages"][3]["units"]] == ["ПЛК 1", "ПЛК 2"]
    # the same file as the window reads it
    raw = json.loads((tmp_path / "pipeline.json").read_text(encoding="utf-8"))
    assert raw["units"]["PLC1"]["build"]["note"] == "нет Machine Expert на этом ПК"
    with pytest.raises(plcstage.StageError, match="повторяется"):
        plcstage.update(d, facts={"units": [{"id": "A"}, {"id": "a"}]})
    with pytest.raises(plcstage.StageError, match="order"):
        plcstage.update(d, facts={"order": "random"})


def test_one_controller_becomes_two_and_keeps_what_was_done(tmp_path):
    d = str(tmp_path)
    plcstage.update(d, "materials", "done")
    plcstage.update(d, "decisions", "done")
    plcstage.update(d, "plc", "done")
    v = plcstage.update(d, facts={"units": [{"controller": "TM241CE40R"}, {"controller": "AT16S0T"}]})
    assert [u["state"] for u in v["stages"][2]["units"]] == ["done", "todo"]
    assert (v["next"], v["next_unit"]) == ("plc", "PLC2")
    plcstage.update(d, facts={"units": []})
    with pytest.raises(plcstage.StageError, match="один"):
        plcstage.update(d, "plc", "work", unit="PLC1")


def test_first_pass_tells_program_language_and_link_of_each_controller():
    import plcunits
    p = plcunits.plan([{"title": "Шкаф 1", "controller": "TM241CE40R", "panel": "cMT3072XH"},
                       {"title": "Шкаф 2", "controller": "T60S0T", "panel": "MT8071iE", "language": "st"},
                       {"controller": "AT16S0T", "panel": "cMT3072XH"}], "sequential")
    me, hw, at = p["units"]
    assert me["program"] == "machine_expert" and [l["language"] for l in me["languages"]] == ["st", "ld"]
    assert [l["language"] for l in me["languages"] if l["recommended"]] == ["st"]
    assert [(o["link"], o["recommended"]) for o in me["links"]][0] == ("opcua", True)
    assert hw["program"] == "haiwell_happy" and [l["language"] for l in hw["languages"]] == ["ld"]
    assert any("ST недоступен" in x for x in hw["problems"]) and not p["ok"]
    assert "opcua" not in {o["link"] for o in at["links"]}, "OPC UA у Haiwell в каталоге не указан — не предлагаем"
    assert [o["link"] for o in at["links"] if o["recommended"]] == ["modbus_tcp"], "у AT есть LAN"
    assert at["language"] == "ld", "один язык — выбран сам"
    assert p["shared_panel"] is True
    assert p["facts"]["order"] == "sequential" and [u["id"] for u in p["facts"]["units"]] == ["PLC1", "PLC2", "PLC3"]
    assert "делаем по очереди" in plcunits.text(p)
    with pytest.raises(plcunits.UnitError):
        plcunits.plan([{"controller": "TM241CE40R", "colour": "red"}])
    assert "M221" in plcunits.plan([{"controller": "TM221CE40R"}])["units"][0]["ask"][0]


def test_first_pass_writes_the_menu_and_the_pipeline_keeps_it(tmp_path):
    import plcunits
    p = plcunits.plan([{"controller": "TM241CE40R", "panel": "cMT3072XH"}, {"controller": "AT16S0T", "panel": "cMT3072XH"}])
    me, at = p["facts"]["units"]
    assert me["choices"]["languages"] == ["st", "ld"] and me["choices"]["language_recommended"] == "st"
    assert me["choices"]["links"][0] == "opcua" and me["choices"]["link_recommended"] == "opcua"
    assert at["choices"]["languages"] == ["ld"] and "language_recommended" not in at["choices"], "Haiwell — только LD"
    assert "opcua" not in at["choices"]["links"]
    unknown = plcunits.plan([{"controller": "XYZ-1"}])["facts"]["units"][0]
    assert "choices" not in unknown, "модели нет в каталоге — меню не выдумываем"
    d = str(tmp_path)
    got = plcstage.update(d, facts={"units": p["facts"]["units"] + [{"controller": "X", "choices": {"languages": ["st", "fbd"],
                                                                                           "links": "opcua"}}]})
    units = got["facts"]["units"]
    assert units[0]["choices"] == me["choices"] and units[1]["choices"]["languages"] == ["ld"]
    assert units[2]["choices"] == {"languages": ["st"]}, "чужое из меню отброшено"
    assert plcstage.read(d)["facts"]["units"][1]["choices"] == at["choices"]


def test_the_style_pick_and_the_style_cards_survive_a_stage_update(tmp_path):
    """Owner 04.12: «отдаёт карточки, то сбрасывает их». plc_stage_update read the whole pipeline back without `style`
    of a controller and without the style cards (choices.styles) — the next stage mark erased the pick of the window."""
    d = str(tmp_path)
    styles = [{"id": "630-01-LD", "language": "LD", "examples": 12}, {"id": "612-01-ST", "language": "ST", "examples": 4},
              {"id": "../../etc", "language": "LD"}, "мусор"]
    plcstage.update(d, facts={"units": [{"id": "PLC1", "controller": "TM241CE40R", "language": "ld", "program": "machine_expert",
                                         "choices": {"languages": ["st", "ld"], "styles": styles,
                                                     "style_recommended": "630-01-LD"}}]})
    # the window picks the style (lib/projects.js choose) and writes it into facts.units[0].style
    import json as _json
    import pathlib
    f = pathlib.Path(d) / "pipeline.json"
    data = _json.loads(f.read_text(encoding="utf-8"))
    data["facts"]["units"][0]["style"] = "630-01-LD"
    f.write_text(_json.dumps(data, ensure_ascii=False), encoding="utf-8")
    got = plcstage.update(d, stage="materials", state="work", note="читаю ТЗ")
    u = got["facts"]["units"][0]
    assert u["style"] == "630-01-LD", "выбор стиля в окне не стирается отметкой этапа"
    assert u["choices"]["styles"] == [{"id": "630-01-LD", "language": "LD", "examples": 12},
                                      {"id": "612-01-ST", "language": "ST", "examples": 4}], "карточки стилей на месте, мусор отброшен"
    assert u["choices"]["style_recommended"] == "630-01-LD"
    assert plcstage.read(d)["facts"]["units"][0]["style"] == "630-01-LD"
    # the agent writes the controllers again from a fresh plc_units: the picks of the person stay where still offered
    again = plcstage.update(d, facts={"units": [
        {"id": "PLC1", "controller": "TM241CE40R", "choices": {"languages": ["st", "ld"], "styles": styles[:2]}},
        {"id": "PLC2", "controller": "AT16S0T", "choices": {"languages": ["ld"]}}]})["facts"]["units"]
    assert (again[0]["language"], again[0]["style"]) == ("ld", "630-01-LD")
    gone = plcstage.update(d, facts={"units": [
        {"id": "PLC1", "controller": "TM241CE40R", "choices": {"languages": ["st"], "styles": styles[1:2]}}]})["facts"]["units"]
    assert "language" not in gone[0] and "style" not in gone[0], "меню больше не предлагает LD — выбор снова за человеком"
    other = plcstage.update(d, facts={"units": [{"id": "PLC1", "controller": "AT16S0T"}]})["facts"]["units"]
    assert "style" not in other[0] and "language" not in other[0]


def test_first_pass_text_survives_a_link_outside_the_catalog():
    """Review #59: a unit with an unknown link (rejected by plan) must not break the text of plc_units."""
    import plcunits
    p = plcunits.plan([{"controller": "TM241CE40R", "panel": "cMT3072XH", "link": "ethernet"}])
    t = plcunits.text(p)
    assert "выбрана ethernet" in t and "не умеют оба" in t


def test_stage_update_waits_for_the_window_lock_and_takes_over_a_stale_one(tmp_path):
    """Review #59: the window (menu) and the agent both rewrite pipeline.json; one writer at a time."""
    import threading, time as _t
    import plcstage
    lock = tmp_path / "pipeline.json.lock"
    lock.write_text("1 window")
    done = {}
    th = threading.Thread(target=lambda: done.setdefault("r", plcstage.update(str(tmp_path), facts={"scope": "full"})))
    th.start()
    _t.sleep(0.3)
    assert "r" not in done, "агент не пишет, пока окно держит замок"
    lock.unlink()
    th.join(5)
    assert done["r"]["facts"]["scope"] == "full"
    assert not lock.exists()
    lock.write_text("1 window")
    old = _t.time() - plcstage.LOCK_STALE - 5
    os.utime(lock, (old, old))
    assert plcstage.update(str(tmp_path), facts={"scope": "plc"})["facts"]["scope"] == "plc"
    assert not lock.exists()


def test_modules_are_capacity_candidates_and_the_limit_is_kept():
    r = hwcat.pick_modules("TM241CE40R", {"di": 36, "do": 12})
    assert r["candidate_config"] == "TM241CE40R + TM3DI16" and r["capacity_ok"]
    assert not r["ok"] and r["status"] == "needs_evidence" and r["approved_replacement"] is None
    r = hwcat.pick_modules("T60S0T", {"di": 110, "do": 60})
    assert r["capacity_ok"] and r["io"]["di"] >= 121 and r["io"]["do"] >= 66 and len(r["modules"]) <= 7
    assert all(m.startswith("H") for m in r["modules"]) and r["output"] == "transistor"
    assert all(m.startswith("A") for m in hwcat.pick_modules("AT16S0T", {"di": 60, "do": 20})["modules"])
    big = hwcat.pick_modules("TM241CE40R", {"di": 200, "do": 100})
    assert not big["capacity_ok"] and "TM3XTRA1" in big["problems"][0]
    assert "без модулей" in hwcat.pick_modules("C16S2R", {"di": 30})["problems"][0]
    assert hwcat.pick_modules("C16S2R", {"di": 5})["capacity_ok"]
    cmp = hwcat.compare_config("T60S0T + H40DI + 3×H64XDT", {"di": 110, "do": 50})
    assert cmp["saved_channels"] > 0 and cmp["proposal"] is None and cmp["status"] == "needs_evidence"
    short = hwcat.compare_config("T60S0T + H40DI", {"di": 150})
    assert "не хватает" in short["notes"][0]


def test_replacement_retains_bom_and_honors_required_spare_channels():
    # Channel counts only; these catalog records do not prove real SKU interchangeability.
    bom = "TM241CE40T + TM3DI32K"
    four = hwcat.compare_config(bom, {"di": 36}, reserve=0, reserve_channels={"di": 4})
    assert four["given"]["config"] == bom
    candidate = four["capacity_candidate"]
    assert candidate["with_reserve"]["di"] == 40 and candidate["modules"] == ["TM3DI16"]
    assert candidate["spare"]["di"] == 4  # 24 CPU inputs, 12 expansion inputs in use
    assert candidate["status"] == "needs_evidence" and not candidate["ok"]
    assert set(candidate["required_evidence"]) == {
        "channel_mapping", "electrical", "connector_and_common_groups", "bus_and_slot",
        "power", "timing", "safety", "price",
    }
    five = hwcat.compare_config(bom, {"di": 36}, reserve=0, reserve_channels={"di": 5})
    assert five["given"]["config"] == bom and five["capacity_candidate"] is None
    for result in (four, five):
        assert result["proposal"] is None and result["approved_replacement"] is None
        assert "эконом" not in " ".join(result["notes"]).lower()


@pytest.mark.parametrize("bom,unknown", [
    ("TM241CE40T + TM3DI32K + UNKNOWN-DO", ["UNKNOWN-DO"]),
    ("AT16S0T + H40DI", []),
    ("TM241CE40T + TM3DI8A", []),
    ("TM241CE40T + TM3DQ16U", []),
    ("TM241CE40T + TM3DQ16R + TM3DQ16T", []),
    ("TM241CE40T + TM3DI32K + TM3XTRA1 + TM3XREC1", []),
])
def test_uncertain_original_bom_blocks_capacity_comparison(bom, unknown):
    result = hwcat.compare_config(bom, {"di": 5})
    assert result["given"]["config"] == bom and result["given"]["unknown"] == unknown
    assert result["status"] == "blocked" and result["notes"]
    assert result["proposal"] is result["capacity_candidate"] is result["approved_replacement"] is None


@pytest.mark.parametrize("kind", ["relay", "transistor"])
def test_capacity_search_does_not_swap_relay_and_transistor(kind):
    result = hwcat.pick_modules("TM241CE40R", {"do": 25}, reserve=0, output=kind)
    assert result["capacity_ok"] and result["modules"] and not result["ok"]
    assert all(hwcat._output_kind(m, "Schneider Electric") == kind for m in result["modules"])
    if kind == "transistor":
        assert result["cpu_io"]["do"] == 0


@pytest.mark.parametrize("output", ["sink", "source", "unknown"])
def test_unverified_output_filter_fails_closed(output):
    result = hwcat.pick_modules("TM241CE40T", {"do": 25}, output=output)
    assert result["status"] == "blocked" and "candidate_config" not in result


def test_legacy_module_route_does_not_render_an_economical_bom():
    bom = "TM241CE40T + TM3DI32K"
    responses = _server([
        ("hw_modules", {"controller": "TM241CE40T", "given": bom, "di": 36}),
        ("hw_modules", {"controller": "TM241CE40T", "given": bom + " + UNKNOWN-DO", "di": 36}),
        ("hw_modules", {"controller": "TM241CE40T", "di": 36}),
    ])[2:]
    text = [r["result"]["content"][0]["text"] for r in responses]
    assert all("эконом" not in t.lower() for t in text)
    assert "не замена" in text[0] and "UNKNOWN-DO" in text[1] and "не утверждена" in text[2]
    known, unknown, direct = [r["result"]["structuredContent"] for r in responses]
    assert known["proposal"] is None and known["capacity_candidate"]["status"] == "needs_evidence"
    assert unknown["status"] == "blocked" and unknown["capacity_candidate"] is None
    assert direct["capacity_ok"] and not direct["ok"] and direct["approved_replacement"] is None


def test_every_seed_server_reports_the_version_of_its_tool_md():
    """Review sync: plc-kit TOOL.md said 2.5.0 while its server answered 2.4.0 (haiwell-happy 1.9.0 / 1.8.0)."""
    import re
    from pathlib import Path
    seeds = Path(__file__).resolve().parent.parent / "hub" / "seed"
    off = []
    for d in sorted(seeds.iterdir()):
        tool, server = d / "TOOL.md", d / "server.py"
        if not tool.exists() or not server.exists():
            continue
        t = re.search(r"^version:\s*(\S+)", tool.read_text(encoding="utf-8"), re.M)
        s = re.search(r'^VERSION\s*=\s*"([^"]+)"', server.read_text(encoding="utf-8"), re.M)
        if t and s and t.group(1) != s.group(1):
            off.append(f"{d.name}: TOOL.md {t.group(1)}, server.py {s.group(1)}")
    assert not off, off


def test_the_project_skill_says_continue_not_redo_and_work_to_the_end_of_a_stage():
    """Регрессия 02.12: агент начинал начатый проект заново и кончал ход словами «сообщу результат».
    Навык прямо говорит: этапы done и готовые файлы не переделывать, работать до конца этапа в этом же ходе."""
    body = (SEED.parent / "plc-project" / "SKILL.md").read_text(encoding="utf-8")
    assert "Продолжай, не начинай заново" in body and "не генерируй их снова" in body
    assert "Работай до конца этапа сам" in body and "сообщу результат" in body
    assert "swarm_status" in body


def test_a_started_specification_is_not_wiped_by_a_new_one(tmp_path):
    """Owner 04.12: «сбрасывает каждый раз, по новой начинает, всё пересчитывает». On «Продолжить» the agent called
    plc_spec_new again, got «файл уже есть (overwrite — заменить)» and did exactly that: the filled specification went
    and the mechanisms and signals were written out from the schemes again. Now the answer says what is already in it
    and to go on with it; an overwrite still asked for keeps the old one in _work/spec/old."""
    proj = tmp_path / "золотой початок"
    plcstage.update(str(proj.mkdir() or proj), facts={"units": [{"id": "PLC1", "controller": "TM241CE40R"},
                                                                {"id": "PLC2", "controller": "TM241CE40R"}]})
    _server([("plc_spec_new", {"project_dir": str(proj), "unit": "PLC2"})])
    file = proj / "_work" / "spec" / "PLC2.spec.json"
    filled = _spec()
    file.write_text(json.dumps(filled, ensure_ascii=False), encoding="utf-8")
    again = _server([("plc_spec_new", {"project_dir": str(proj), "unit": "PLC2"})])[2]["result"]
    text = again["content"][0]["text"]
    assert "overwrite — заменить" not in text, "ответ не зовёт затереть начатую спецификацию"
    assert "2 механизм" in text and "1 сигнал" in text and "plc_spec_check" in text, text
    assert json.loads(file.read_text(encoding="utf-8"))["mechanisms"] == filled["mechanisms"]
    over = _server([("plc_spec_new", {"project_dir": str(proj), "unit": "PLC2", "overwrite": True})])[2]["result"]
    kept = list((proj / "_work" / "spec" / "old").glob("PLC2.spec.*.json"))
    assert len(kept) == 1 and json.loads(kept[0].read_text(encoding="utf-8"))["mechanisms"] == filled["mechanisms"]
    assert "_work/spec/old" in over["content"][0]["text"]


def test_the_controller_and_the_panel_survive_a_list_without_them(tmp_path):
    """Owner 04.12: the tree showed «ПЛК 1 — не выбран» in the middle of the program stage. The agent wrote the list of
    controllers again without the models (only ids and links): the controller and the panel of each went with it."""
    d = str(tmp_path)
    plcstage.update(d, facts={"units": [{"id": "PLC1", "controller": "TM241CE40R", "panel": "cMT3072XH", "link": "opcua"},
                                        {"id": "PLC2", "controller": "AT16S0T", "panel": "cMT2108X2", "link": "modbus_rtu"}]})
    got = plcstage.update(d, facts={"units": [{"id": "PLC1", "link": "opcua"}, {"id": "PLC2", "link": "modbus_rtu"}]})
    units = got["facts"]["units"]
    assert [(u.get("controller"), u.get("panel")) for u in units] == [("TM241CE40R", "cMT3072XH"), ("AT16S0T", "cMT2108X2")]
    changed = plcstage.update(d, facts={"units": [{"id": "PLC1", "controller": "TM251MESE"}, {"id": "PLC2"}]})["facts"]["units"]
    assert changed[0]["controller"] == "TM251MESE" and changed[1]["controller"] == "AT16S0T"


def test_one_decision_for_one_controller_keeps_the_others(tmp_path):
    """Owner 04.12: «всё было выбрано, оставалась связь, я нажал на связь — он всё сбросил и начал заново». The agent
    answered «Связь» for PLC2 with a list of that one controller: PLC1, its picks and the per-controller progress went,
    the tree fell back to «не выбран». Now a list names only what changes; a controller goes only with drop_units."""
    d = str(tmp_path)
    plcstage.update(d, facts={"order": "parallel", "units": [
        {"id": "PLC1", "controller": "TM241CE40R", "panel": "cMT3072XH", "language": "st", "link": "opcua"},
        {"id": "PLC2", "controller": "TM241CE40R", "panel": "cMT3072XH", "language": "st"}]})
    plcstage.update(d, stage="plc", state="work", unit="PLC2", note="выписал 5 механизмов")
    got = plcstage.update(d, facts={"units": [{"id": "PLC2", "controller": "TM241CE40R", "link": "modbus_tcp"}]})
    units = {u["id"]: u for u in got["facts"]["units"]}
    assert list(units) == ["PLC1", "PLC2"], "PLC1 не пропадает от решения по PLC2"
    assert (units["PLC1"]["link"], units["PLC1"]["language"]) == ("opcua", "st")
    assert (units["PLC2"]["link"], units["PLC2"]["panel"], units["PLC2"]["language"]) == ("modbus_tcp", "cMT3072XH", "st")
    plc = next(s for s in got["stages"] if s["stage"] == "plc")
    assert {u["unit"]: u["state"] for u in plc["units"]} == {"PLC1": "todo", "PLC2": "work"}, "ход по контроллерам на месте"
    left = plcstage.update(d, facts={"drop_units": ["PLC2"]})["facts"]["units"]
    assert [u["id"] for u in left] == ["PLC1"]


def test_a_broken_controller_row_does_not_erase_the_list(tmp_path):
    """read() used to drop every controller when one row did not read: the whole choice was «не выбран» again."""
    d = str(tmp_path)
    plcstage.update(d, facts={"units": [{"id": "PLC1", "controller": "TM241CE40R"}, {"id": "PLC2", "controller": "AT16S0T"}]})
    f = tmp_path / "pipeline.json"
    data = json.loads(f.read_text(encoding="utf-8"))
    data["facts"]["units"].append({"id": "Линия 3", "controller": "X"})
    f.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    assert [u["id"] for u in plcstage.read(d)["facts"]["units"]] == ["PLC1", "PLC2"]


def test_a_cabinet_keeps_its_id_when_the_list_comes_in_another_order(tmp_path):
    """Owner 04.12: «он раз 6 создал 2 программы, потом отменил». The ids were the place in the list: plc_units again
    with the cabinets named in another order made the second cabinet PLC1, and its specification, progress and program
    went to the other. Now a unit without an id takes the id it had (by src), and a swapped id is refused."""
    import plcunits
    first = plcunits.plan([{"title": "Шкаф приёмки", "controller": "TM241CE40R", "panel": "cMT3072XH", "src": "materials/ШУ-1.pdf"},
                           {"title": "Шкаф сушилки", "controller": "AT16S0T", "panel": "cMT2108X2", "src": "materials/ШУ-2.pdf"}])
    assert [u["id"] for u in first["units"]] == ["PLC1", "PLC2"]
    again = plcunits.plan([{"title": "Шкаф сушилки", "controller": "AT16S0T", "panel": "cMT2108X2", "src": "materials/ШУ-2.pdf"},
                           {"title": "Шкаф приёмки", "controller": "TM241CE40R", "panel": "cMT3072XH", "src": "materials/ШУ-1.pdf"}],
                          before=first["facts"]["units"])
    assert {u["src"]: u["id"] for u in again["units"]} == {"materials/ШУ-1.pdf": "PLC1", "materials/ШУ-2.pdf": "PLC2"}
    more = plcunits.plan([{"controller": "TM251MESE", "src": "materials/ШУ-3.pdf"},
                          {"controller": "AT16S0T", "panel": "cMT2108X2", "src": "materials/ШУ-2.pdf"}], before=first["facts"]["units"])
    assert [u["id"] for u in more["units"]] == ["PLC3", "PLC2"], "новый шкаф — свободный номер, а не чужой"
    d = str(tmp_path)
    plcstage.update(d, facts={"units": first["facts"]["units"]})
    plcstage.update(d, facts={"units": [dict(u) for u in reversed(first["facts"]["units"])]})
    assert [u["id"] for u in plcstage.read(d)["facts"]["units"]] == ["PLC1", "PLC2"]
    no_ids = [{k: v for k, v in u.items() if k != "id"} for u in reversed(first["facts"]["units"])]
    got = plcstage.update(d, facts={"units": no_ids})["facts"]["units"]
    assert {u["src"]: u["id"] for u in got} == {"materials/ШУ-1.pdf": "PLC1", "materials/ШУ-2.pdf": "PLC2"}
    swapped = [dict(first["facts"]["units"][0], id="PLC2"), dict(first["facts"]["units"][1], id="PLC1")]
    with pytest.raises(plcstage.StageError, match="id шкафа не меняется"):
        plcstage.update(d, facts={"units": swapped})
    assert {u["src"]: u["id"] for u in plcstage.read(d)["facts"]["units"]} == {"materials/ШУ-1.pdf": "PLC1", "materials/ШУ-2.pdf": "PLC2"}


def test_two_cabinets_never_get_one_common_specification_or_program(tmp_path):
    """Owner 04.12: «если в задании 2 шкафа — создаются 2 программы». Without `unit` the agent wrote one common
    specification (_work/spec/project.spec.json) and one common program for both cabinets, then undid it. With two
    controllers in facts.units, plc_spec_new, plc_spec_check and plc_generate without unit refuse and name the units."""
    proj = tmp_path / "два шкафа"
    proj.mkdir()
    plcstage.update(str(proj), facts={"units": [{"id": "PLC1", "controller": "TM241CE40R"}, {"id": "PLC2", "controller": "AT16S0T"}]})
    r = _server([("plc_spec_new", {"project_dir": str(proj)}), ("plc_spec_check", {"project_dir": str(proj)}),
                 ("plc_generate", {"project_dir": str(proj)}), ("plc_spec_new", {"project_dir": str(proj), "unit": "PLC1"})])
    for reply in r[2:5]:
        text = reply["result"]["content"][0]["text"]
        assert reply["result"].get("isError") and "PLC1, PLC2" in text and "unit" in text, text
    assert not (proj / "_work" / "spec" / "project.spec.json").exists(), "общей спецификации на два шкафа нет"
    assert not (proj / "_work" / "st").exists(), "общей программы на два шкафа нет"
    assert (proj / "_work" / "spec" / "PLC1.spec.json").is_file() and not r[5]["result"].get("isError")
    one = tmp_path / "один шкаф"
    one.mkdir()
    plcstage.update(str(one), facts={"units": [{"id": "PLC1", "controller": "TM241CE40R"}]})
    assert not _server([("plc_spec_new", {"project_dir": str(one)})])[2]["result"].get("isError"), "один шкаф — как раньше"


def test_the_controllers_of_the_cabinets_come_from_the_one_pass_over_the_schemes():
    """The first pass (owner 04.12: «сразу 1 прогон он определял связь, все карточки»): the processors, modules and panels
    named on the sheets of each scheme are the cabinets of the object; what can be read two ways goes to ask."""
    import plcunits
    dig = {"version": 1, "files": [
        {"file": "materials/ШУ-1.pdf", "title": "Шкаф управления ШУ-1", "sheets": [{"title": "Шкаф ШУ-1 / Схема"}],
         "parts": {"TM241CE40T": {"count": 3, "pages": [2, 30]}, "TM3DI32K": {"count": 2, "pages": [5, 6]},
                   "CMT3072XH": {"count": 1, "pages": [2]}, "ATV320U15N4B": {"count": 4, "pages": [8]}}},
        {"file": "materials/ШУ-2.pdf", "title": "Сушилка", "sheets": [],
         "parts": {"T60S0T": {"count": 1, "pages": [3]}, "H40DI": {"count": 1, "pages": [4]}}},
        {"file": "materials/ТХ.pdf", "title": "Технологическая схема", "sheets": [], "parts": {}}]}
    got = plcunits.from_digest(dig)
    assert got["units"] == [{"title": "Шкаф управления ШУ-1", "controller": "TM241CE40T", "src": "materials/ШУ-1.pdf",
                             "panel": "cMT3072XH", "cabinet": "ШУ-1"},
                            {"title": "Сушилка", "controller": "T60S0T", "src": "materials/ШУ-2.pdf"}]
    assert any("TM3DI32K" in a for a in got["ask"]) and any("H40DI" in a for a in got["ask"])
    plan = plcunits.plan(got["units"])
    assert [u["program"] for u in plan["units"]] == ["machine_expert", "haiwell_happy"]
    assert any("панель этого шкафа не названа" in a for a in plan["units"][1]["ask"])


def test_the_specification_check_reads_the_scheme_from_the_one_pass(tmp_path, monkeypatch):
    """plc_spec_check {drawing} read all 60 sheets of the PDF on every call and without the cache drawing-kit keeps.
    Now the mechanisms come from the pass already in _work/drawing when it holds this very file."""
    spec = __import__("importlib.util").util.spec_from_file_location("plc_server_for_test", SEED / "server.py")
    srv = __import__("importlib.util").util.module_from_spec(spec)
    spec.loader.exec_module(srv)
    dk = srv._drawkit()
    pdf = tmp_path / "materials" / "E3.pdf"
    pdf.parent.mkdir()
    pdf.write_bytes(b"%PDF-1.4 not really read")
    (tmp_path / "_work" / "drawing").mkdir(parents=True)
    source = {"file": "materials/E3.pdf", "sha256": dk.sha256(str(pdf))}
    (tmp_path / "_work" / "drawing" / "scheme.json").write_text(json.dumps({"version": dk.DIGEST_VERSION,
        "scope": "materials", "sources": [source], "files": [
        {**source, "mechanisms": [{"mechanism": "10", "drive": True}]}]}),
        encoding="utf-8")
    monkeypatch.setattr(dk, "read_pages", lambda path: (_ for _ in ()).throw(AssertionError("схема читается заново")))
    assert srv._drawn(str(pdf), str(tmp_path)) == [{"mechanism": "10", "drive": True}]


def test_two_cabinets_drawn_on_one_scheme_become_two_controllers():
    """Owner 04.12, «Золотой початок»: both cabinets are on one Э3, one model of processor. One unit per PDF made one
    cabinet of them. The sheet titles name the cabinets — a unit each; nothing names them — one question, asked once,
    and the answer (a number or names) splits the scheme."""
    import plcunits
    named = {"version": 1, "files": [{"file": "materials/Э3.pdf", "title": "Э3", "sheets": [
        {"title": "ШУ-1 Схема"}, {"title": "ШУ-2 Схема"}], "parts": {"TM241CE40T": {"count": 2, "pages": [4, 20]}}}]}
    got = plcunits.from_digest(named)
    assert [(u["controller"], u["cabinet"], u["src"]) for u in got["units"]] == [
        ("TM241CE40T", "ШУ-1", "materials/Э3.pdf · ШУ-1"), ("TM241CE40T", "ШУ-2", "materials/Э3.pdf · ШУ-2")]
    assert [u["id"] for u in plcunits.plan(got["units"])["units"]] == ["PLC1", "PLC2"]
    bare = {"version": 1, "files": [{"file": "materials/Э3.pdf", "title": "Э3", "sheets": [{"title": "Схема"}],
                                     "parts": {"TM241CE40T": {"count": 3, "pages": [4, 20, 33]}}}]}
    got = plcunits.from_digest(bare)
    assert len(got["units"]) == 1 and got["questions"][0]["key"] == "cabinets:materials/Э3.pdf"
    assert "сколько шкафов" in got["questions"][0]["question"]
    two = plcunits.from_digest(bare, {"cabinets:materials/Э3.pdf": "2"})
    assert [u["cabinet"] for u in two["units"]] == ["шкаф 1", "шкаф 2"] and not two["questions"]
    one = plcunits.from_digest(bare, {"cabinets:materials/Э3.pdf": 1})
    assert [u["src"] for u in one["units"]] == ["materials/Э3.pdf"] and not one["questions"]
    names = plcunits.from_digest(bare, {"cabinets:materials/Э3.pdf": "ЩУ-44, ЩУ-46"})
    assert [u["cabinet"] for u in names["units"]] == ["ЩУ-44", "ЩУ-46"]
    first = plcunits.plan(one["units"])["facts"]["units"]
    split = plcunits.plan(two["units"], before=first)["units"]
    assert [u["id"] for u in split] == ["PLC1", "PLC2"], "прежний PLC1 остаётся первым шкафом схемы"


def test_what_is_found_is_kept_and_only_the_rest_is_read_again(tmp_path):
    """Owner 04.12: «за каждый прогон пытается всё извлечь, кладёт в кэш, если что-то не понятно — уточняет». The
    doubtful channels of the first pass are the work of the next one, sheet by sheet; what was found or read by hand
    leaves the list; a known fact is never overwritten silently; a question is asked once."""
    import plcfind
    d = str(tmp_path)
    dig = {"files": [{"file": "materials/Э3.pdf", "channels": [
        {"page": 12, "module": "A1", "channel": "I0", "dir": "in", "device": "", "distance": 10},
        {"page": 12, "module": "A1", "channel": "I1", "dir": "in", "device": "SB1", "distance": 90},
        {"page": 12, "module": "A1", "channel": "I2", "dir": "in", "device": "SB2", "distance": 5},
        {"page": 14, "module": "A2", "channel": "Q0", "dir": "out", "device": "", "distance": 0}]}]}
    first = plcfind.todo(d, dig)
    assert first["doubtful"] == 3 and first["rows"] == 3 and [s["page"] for s in first["sheets"]] == [12, 14]
    got = plcfind.update(d, add=[{"key": "channel:materials/Э3.pdf:A1.I0", "value": "SQ1 — концевик", "src": "лист 12"}])
    assert got["added"] == ["channel:materials/Э3.pdf:A1.I0"]
    plcfind.update(d, checked=[{"file": "materials/Э3.pdf", "pages": [14]}])
    after = plcfind.todo(d, dig)
    assert after["rows"] == 1 and after["done"] == 2 and [r["channel"] for s in after["sheets"] for r in s["rows"]] == ["I1"]
    clash = plcfind.update(d, add=[{"key": "channel:materials/Э3.pdf:A1.I0", "value": "SB9", "src": "догадка"}])
    assert clash["conflicts"] and plcfind.facts(d)["channel:materials/Э3.pdf:A1.I0"] == "SQ1 — концевик"
    assert plcfind.update(d, ask=[{"key": "k", "question": "Что на A1.I1?"}])["asked"] == ["k"]
    assert plcfind.update(d, ask=[{"key": "k", "question": "Что на A1.I1?"}])["asked"] == [], "второй раз не спрашивает"
    plcfind.update(d, answer=[{"key": "k", "answer": "кнопка пуска"}])
    assert plcfind.facts(d)["k"] == "кнопка пуска" and plcfind.todo(d, dig)["questions"] == []


def test_the_server_keeps_the_findings_and_asks_about_cabinets_once(tmp_path):
    proj = tmp_path / "початок"
    (proj / "_work" / "drawing").mkdir(parents=True)
    spec = __import__("importlib.util").util.spec_from_file_location("plc_server_for_find", SEED / "server.py")
    srv = __import__("importlib.util").util.module_from_spec(spec)
    spec.loader.exec_module(srv)
    dk = srv._drawkit()
    pdf = proj / "materials" / "Э3.pdf"
    pdf.parent.mkdir()
    pdf.write_bytes(b"%PDF-1.4 test scheme with precomputed observations")
    source = {"file": "materials/Э3.pdf", "sha256": dk.sha256(str(pdf))}
    (proj / "_work" / "drawing" / "scheme.json").write_text(json.dumps({"version": dk.DIGEST_VERSION,
        "scope": "materials", "sources": [source], "files": [
        {**source, "title": "Э3", "sheets": [{"title": "Схема"}],
         "parts": {"TM241CE40T": {"count": 3, "pages": [4, 20, 33]}},
         "channels": [{"page": 12, "module": "A1", "channel": "I0", "dir": "in", "device": "", "distance": 0}]}]}),
        encoding="utf-8")
    r = _server([("plc_units", {"project_dir": str(proj)}), ("plc_findings", {"project_dir": str(proj)}),
                 ("plc_findings", {"project_dir": str(proj), "answer": [{"key": "cabinets:materials/Э3.pdf", "answer": "2"}],
                                   "add": [{"key": "channel:materials/Э3.pdf:A1.I0", "value": "SQ1", "src": "лист 12"}]}),
                 ("plc_units", {"project_dir": str(proj)})])
    first = r[2]["result"]["structuredContent"]
    assert len(first["units"]) == 1 and any("сколько шкафов" in a for a in first["ask_scheme"])
    todo = r[3]["result"]["structuredContent"]
    assert todo["rows"] == 1 and todo["questions"][0]["key"] == "cabinets:materials/Э3.pdf"
    done = r[4]["result"]["structuredContent"]
    assert done["rows"] == 0 and done["questions"] == [] and "всё выяснено" in done["next"]
    again = r[5]["result"]["structuredContent"]
    assert [u["id"] for u in again["units"]] == ["PLC1", "PLC2"] and not any("сколько шкафов" in a for a in again["ask_scheme"])
