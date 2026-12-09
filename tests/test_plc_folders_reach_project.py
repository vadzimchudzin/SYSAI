"""hub/seed/plc-kit — the subfolders of the ST folder reach the project as its folders.

07.12, a run on `main`: plc_project_build read only the top of the ST folder (os.listdir), so a block the agent put in
a subfolder never reached the project, and a program could not be laid out the way finished projects are (a folder of
mechanisms, a folder of lists, …). Now a subfolder of the ST folder is a folder of the project.

Here, on artificial projects (the engine fixture, with a controller built by hand where one is needed, as in
test_hub_seed_plc_project — no customer data):
- a file of a subfolder becomes an object shown in the folder of the same name, «A/B» included, in an application and
  at the project level, for ST, for a ladder and for a drawn block the template keeps;
- building again moves an object the project already holds to the folder of its file and names it; a file at the top
  of the ST folder moves nothing — the object stays where the engineer keeps it;
- subfolders kept by tools («.», «_») and subfolders with a project.json of their own are not the program; one name in
  two subfolders is an error that names both files;
- moving an object keeps its other properties; the check after the write names an object that stands in another
  folder; taking the program out takes its folders out and leaves the folders that show what is not the program.

Not proven here: that Machine Expert shows these folders. The shape of a folder of an application (the «Devices» view,
the project level, a link to the application) is written the way projects saved by Machine Expert hold it; no file
written here was opened in Machine Expert.

The file is test_plc_… for the reason test_plc_loopguard.py gives: it takes the helpers of test_hub_seed_plc_project,
which puts the plc-kit seed folder on sys.path."""
import importlib.util
import json
from pathlib import Path

import pytest

from test_hub_seed_plc_project import FB, FIXTURE, _server, _src, _template

import mearchive as M  # noqa: E402  (the plc-kit seed folder is on sys.path after the import above)
import meproject as P  # noqa: E402
import plcbuild  # noqa: E402
import plcgen  # noqa: E402
import plcme  # noqa: E402
import plcproj  # noqa: E402

import test_hub_seed_plc_gen as gen  # noqa: E402  (its specification of three mechanisms)

LAYOUT = {"Main": "", "Noria": "Mechanisms", "Scale": "Mechanisms/Functions", "GVL": "Lists", "Motor": "Types"}
PROGRAM = ("pou", "gvl", "type")
LADDER = "PROGRAM Start\nVAR\n\tA : BOOL;\n\tX : BOOL;\nEND_VAR\n{LD}\nA -> X\n{/LD}\n"
# a block of one's own for the fans of the generator's specification (made up here, the pins of test_hub_seed_plc_gen)
FAN = ("FUNCTION_BLOCK Fan_class\nVAR_INPUT\n\tAZ: BOOL;\n\tusl: BOOL;\n\tpusk: BOOL;\n\tsbros: BOOL;\nEND_VAR\n"
       "VAR_OUTPUT\n\tvkl: BOOL;\n\tavar: BOOL;\nEND_VAR\n\nIF sbros THEN\n\tavar := FALSE;\nEND_IF\n"
       "IF NOT AZ THEN\n\tavar := TRUE;\nEND_IF\nvkl := pusk AND usl AND NOT avar;\n")
FAN_PINS = {"AZ": "ok", "usl": "@permit", "vkl": "@on", "avar": "@alarm", "sbros": "@reset", "pusk": "={id}_want"}
OTHER = "0b0c5f0a-1d1c-4c58-9f0e-6a3f1d2e4b77"        # a property made up here: what an object holds beside its folder


def _laid_out(tmp_path):
    """The ST folder of test_hub_seed_plc_project laid out by LAYOUT: the block of a mechanism and its function, the
    list and the type each in a folder of its own, the program at the top."""
    src = _src(tmp_path)
    for name, folder in LAYOUT.items():
        if folder:
            (src / folder).mkdir(parents=True, exist_ok=True)
            (src / f"{name}.st").rename(src / folder / f"{name}.st")
    return src


def _folders(model) -> dict:
    return {x["name"]: x["folder"] for x in model.pous + model.gvls + model.types}


def _shown(path) -> dict:
    """{object: the folder it is shown in} read back from the written file."""
    return _folders(plcme.Project.load(str(path)))


def _same_bytes(p) -> bool:
    """Every object of the project decodes and encodes to the bytes it is kept in."""
    return all(M.dump(M.load(blob, p.a.storage), p.a.storage) == blob
               for name, blob in p.a.entries.items() if M.classify(name, blob) == "archive")


def _property_keys(node) -> list:
    return sorted(P._guid(k.value if isinstance(k, M.Prim) else k) for k in node.meta["Properties"].keys())


# ------------------------------------------------------------------------------------- the folder of ST as it is read
def test_an_object_carries_the_folder_of_its_file(tmp_path):
    src = _laid_out(tmp_path)
    assert plcbuild.st_files(str(src)) == [
        ("Main.st", ""), ("Lists/GVL.st", "Lists"), ("Mechanisms/Noria.st", "Mechanisms"),
        ("Mechanisms/Functions/Scale.st", "Mechanisms/Functions"), ("Types/Motor.st", "Types")]
    assert _folders(plcbuild.load_dir(str(src))) == LAYOUT


def test_folders_kept_by_tools_and_another_program_are_not_the_program(tmp_path):
    src = _laid_out(tmp_path)
    for folder, name in ((".git", "Hook"), ("_old", "Noria"), ("Mechanisms/_draft", "Draft"), ("PLC2", "Other")):
        (src / folder).mkdir(parents=True)
        (src / folder / f"{name}.st").write_text(f"PROGRAM {name}\nVAR\nEND_VAR\n", encoding="utf-8")
    (src / "PLC2" / "project.json").write_text("{}", encoding="utf-8")      # the ST folder of another controller
    # `_old/Noria.st` would be a second Noria: read, it stops the load
    assert _folders(plcbuild.load_dir(str(src))) == LAYOUT


def test_one_name_in_two_subfolders_is_an_error_that_names_both_files(tmp_path):
    src = _laid_out(tmp_path)
    (src / "Drives").mkdir()
    (src / "Drives" / "noria.st").write_text(FB + "\n", encoding="utf-8")      # IEC names have no case
    with pytest.raises(plcme.PlcError, match=r"Mechanisms/Noria\.st: объект Noria уже есть в Drives/noria\.st"):
        plcbuild.load_dir(str(src))


# --------------------------------------------------------------------------------------------- the project as written
def test_a_file_of_a_subfolder_is_shown_in_the_same_folder_of_the_application(tmp_path):
    model = plcbuild.load_dir(str(_laid_out(tmp_path)))
    out = tmp_path / "out" / "Line.project"
    rep = plcproj.create(model, str(_template(tmp_path)), str(out))
    assert rep["verify"] == [] and rep["moved"] == [] and sorted(rep["created"]) == ["GVL", "Main", "Motor", "Noria", "Scale"]
    assert _shown(out) == LAYOUT
    p = P.MEProject.open(str(out))
    app = p.applications()[0]
    folders = {n.name: n for n in p.objects() if n.kind == "folder"}
    assert sorted(folders) == ["Functions", "Lists", "Mechanisms", "Types"]      # «Старое» of the template went with its program
    # a folder of an application: the «Devices» view, the project level, a link to the application or to its folder
    for name, shown_in in (("Mechanisms", app), ("Lists", app), ("Types", app), ("Functions", folders["Mechanisms"])):
        f = folders[name]
        assert f.parent == P.NULL and p._link(f) == (P.VIEW_DEVICES, shown_in.guid)
        assert P._guid(p.object(f)["StructuredViewGuid"]) == P.VIEW_DEVICES
    # a folder is a view: the objects still live in the application, and the channels and the tasks find them there
    assert all(n.parent == app.guid for n in p.objects() if n.kind in PROGRAM)
    assert p.opcua() == ["GVL.Start_1", "GVL.SP_1", "GVL.x0_0"] and [t["pous"] for t in p.tasks()] == [["Main"]]
    assert _same_bytes(p)


def test_at_the_project_level_the_folders_are_of_the_pous_view(tmp_path):
    out = tmp_path / "flat.project"
    source = plcbuild.load_dir(str(_laid_out(tmp_path)))
    source.controller = ""  # intentionally targetless archive fixture; only the top-level folder view is tested
    rep = plcproj.create(source, str(FIXTURE), str(out))
    assert rep["verify"] == [] and _shown(out) == LAYOUT
    p = P.MEProject.open(str(out))
    folders = {n.name: n for n in p.objects() if n.kind == "folder"}
    assert sorted(folders) == ["Functions", "Lists", "Mechanisms", "Types"]
    assert all(P._guid(p.object(f)["StructuredViewGuid"]) == P.VIEW_POUS and f.parent == P.NULL for f in folders.values())
    assert p._link(folders["Mechanisms"]) == (None, None)
    assert p._link(folders["Functions"]) == (P.VIEW_POUS, folders["Mechanisms"].guid)
    assert all(n.parent == P.NULL for n in p.objects() if n.kind in PROGRAM) and _same_bytes(p)


def test_a_ladder_and_a_drawn_block_of_the_template_go_to_the_folder_of_their_file(tmp_path):
    t = P.MEProject.open(str(FIXTURE))
    drawn = t.text(t.find("FB_Motor", "pou")[0])[0].rstrip("\n") + "\n\n" + plcbuild.DRAWN_NOTE + "\n"
    src = _src(tmp_path)
    for folder, name, text in (("Ladders", "Start", LADDER), ("Drives", "FB_Motor", drawn)):
        (src / folder).mkdir()
        (src / folder / f"{name}.st").write_text(text, encoding="utf-8")
    out = tmp_path / "out.project"
    source = plcbuild.load_dir(str(src))
    source.controller = ""  # engine fixture contains no PLC
    rep = plcproj.create(source, str(FIXTURE), str(out))
    # the ladder is new and stands in its folder at once; the drawn block is the template's own, kept and moved
    assert rep["verify"] == [] and "Start" in rep["created"] and "FB_Motor" in rep["kept"] and rep["moved"] == ["FB_Motor"]
    shown = _shown(out)
    assert (shown["Start"], shown["FB_Motor"], shown["Main"]) == ("Ladders", "Drives", "")
    (src / "Ladders" / "Start.st").rename(src / "Drives" / "Start.st")
    rep = plcproj.update(str(out), plcbuild.load_dir(str(src)))
    assert rep["verify"] == [] and rep["moved"] == ["Start"] and _shown(out)["Start"] == "Drives"


def test_building_again_moves_an_object_to_the_folder_of_its_file_and_a_file_at_the_top_moves_nothing(tmp_path):
    src, out = _src(tmp_path), tmp_path / "Line.project"
    plcproj.create(plcbuild.load_dir(str(src)), str(_template(tmp_path)), str(out))
    assert set(_shown(out).values()) == {""}
    before = P.MEProject.open(str(out))
    motor = before.find("Motor", "type")[0].guid
    (src / "Types").mkdir()
    (src / "Motor.st").rename(src / "Types" / "Motor.st")
    rep = plcproj.update(str(out), plcbuild.load_dir(str(src)))
    assert rep["moved"] == ["Motor"] and rep["verify"] == [] and not rep["created"] and not rep["updated"]
    assert sorted(rep["kept"]) == ["GVL", "Main", "Motor", "Noria", "Scale"]
    after = P.MEProject.open(str(out))
    assert after.find("Motor", "type")[0].guid == motor                    # the same object, shown elsewhere
    assert after.a.entries[motor + ".object"] == before.a.entries[motor + ".object"]      # its text is not written again
    assert _shown(out) == {"Main": "", "Noria": "", "Scale": "", "GVL": "", "Motor": "Types"} and _same_bytes(after)
    # the same folder again: nothing to move
    assert plcproj.update(str(out), plcbuild.load_dir(str(src)))["moved"] == []
    # a file at the top names no folder: the object stays where it is shown
    (src / "Types" / "Motor.st").rename(src / "Motor.st")
    rep = plcproj.update(str(out), plcbuild.load_dir(str(src)))
    assert rep["moved"] == [] and rep["verify"] == [] and _shown(out)["Motor"] == "Types"


def test_moving_an_object_keeps_its_other_properties(tmp_path):
    p = P.MEProject.open(str(FIXTURE))
    fb = p.find("FB_Motor", "pou")[0]
    props = fb.meta["Properties"]
    props.items.append([P._g(OTHER), M.Obj(OTHER, [("Note", M.F_STRING, None, "kept")])])
    fb.meta["Properties"] = M.retag(props)
    p.a.store(fb.guid + ".meta", fb.meta)
    drives, spare = p.add_folder("Drives"), p.add_folder("Spare")

    def reopened():
        p.save(str(tmp_path / "moved.project"))
        q = P.MEProject.open(str(tmp_path / "moved.project"))
        assert _same_bytes(q)
        return q, q.find("FB_Motor", "pou")[0]

    p.set_folder(fb, drives)
    q, node = reopened()
    assert _property_keys(node) == sorted([OTHER, P.T_FOLDER_PROP]) and q.folder_of(node).name == "Drives"
    p.set_folder(fb, spare)                                   # moved again: one link, not two
    q, node = reopened()
    assert _property_keys(node) == sorted([OTHER, P.T_FOLDER_PROP]) and q.folder_of(node).name == "Spare"
    p.set_folder(fb, None)
    q, node = reopened()
    assert _property_keys(node) == [OTHER] and q.folder_of(node) is None
    assert next(v for k, v in node.meta["Properties"].items if _property_keys(node) == [OTHER])["Note"] == "kept"
    # an object with the folder as its only property is left with none
    gvl = p.find("GVL_In", "gvl")[0]
    p.set_folder(gvl, drives)
    p.set_folder(gvl, None)
    q, _ = reopened()
    assert _property_keys(q.find("GVL_In", "gvl")[0]) == []
    with pytest.raises(P.ProjectError, match="не папка"):
        p.set_folder(gvl, fb)


def test_the_check_after_the_write_names_an_object_that_stands_in_another_folder(tmp_path):
    model, out = plcbuild.load_dir(str(_laid_out(tmp_path))), tmp_path / "Line.project"
    plcproj.create(model, str(_template(tmp_path)), str(out))
    assert plcproj._verify(plcproj.load(str(out)), model) == []
    p = P.MEProject.open(str(out))
    p.set_folder(p.find("Noria", "pou")[0], p.find("Lists", "folder")[0])
    p.set_folder(p.find("Motor", "type")[0], None)
    p.save(str(out))
    assert plcproj._verify(plcproj.load(str(out)), model) == [
        "Noria: в проекте в папке «Lists», а файл лежит в «Mechanisms»", "Motor: в проекте вне папок, а файл лежит в «Types»"]


def test_taking_the_program_out_takes_its_folders_and_leaves_those_that_show_what_is_not_the_program(tmp_path):
    out = tmp_path / "Line.project"
    plcproj.create(plcbuild.load_dir(str(_laid_out(tmp_path))), str(_template(tmp_path)), str(out))
    p = P.MEProject.open(str(out))
    app = p.applications()[0]
    p.set_folder(p.find("Task Configuration")[0], p.add_folder("Задачи", app, p.add_folder("Оборудование", app)))
    p.save(str(out))
    plcproj.template(str(out), str(tmp_path / "t.project"))
    t = P.MEProject.open(str(tmp_path / "t.project"))
    assert not [n.name for n in t.objects() if n.kind in PROGRAM]
    # the engineer shows the tasks in a folder of his own: it stays, with the folder it is in
    assert sorted(n.name for n in t.objects() if n.kind == "folder") == ["Задачи", "Оборудование"]
    tasks = t.find("Task Configuration")[0]
    assert t.folder_of(tasks).name == "Задачи" and t.folder_of(t.folder_of(tasks)).name == "Оборудование"
    assert [x["name"] for x in t.tasks()] == ["MAST"]          # the build left the one task project.json names
    # asked for by name, a folder goes with the folders inside it and with what they show
    assert sorted(p.remove(p.find("Mechanisms", "folder")[0])) == ["Functions", "Mechanisms", "Noria", "Scale"]
    assert sorted(n.name for n in p.objects() if n.kind in PROGRAM) == ["GVL", "Main", "Motor"]


# ---------------------------------------------------------------------------------------------- what the agent is told
def test_the_server_builds_the_folders_and_says_what_it_moved(tmp_path):
    src, out = _laid_out(tmp_path), tmp_path / "srv" / "Line.project"
    build = ("plc_project_build", {"src_dir": str(src), "template_file": str(_template(tmp_path)), "out_file": str(out),
                                   "io": "clear"})
    r = _server([build, ("plc_pous", {"path": str(out)})])
    text, data = r[0]["content"][0]["text"], r[0]["structuredContent"]
    assert not r[0].get("isError") and "Сверка с папкой после записи: сходится." in text
    assert "Папки проекта: Lists — 1, Mechanisms — 1, Mechanisms/Functions — 1, Types — 1." in text
    assert data["folders"] == {"Lists": ["GVL"], "Mechanisms": ["Noria"], "Mechanisms/Functions": ["Scale"], "Types": ["Motor"]}
    assert data["moved"] == [] and "Перенесено" not in text
    assert {x["name"]: x["folder"] for x in json.loads(r[1]["content"][0]["text"])["pous"]} == {
        "Scale": "Mechanisms/Functions", "Noria": "Mechanisms", "Main": ""}
    assert _shown(out) == LAYOUT
    # the engineer's block moves to another folder of the ST folder: the update moves the object and names it
    (src / "Drives").mkdir()
    (src / "Mechanisms" / "Noria.st").rename(src / "Drives" / "Noria.st")
    r = _server([("plc_project_build", {"src_dir": str(src), "out_file": str(out)})])
    text = r[0]["content"][0]["text"]
    assert "Проект обновлён" in text and "Перенесено в папку своего файла: Noria → Drives." in text
    assert r[0]["structuredContent"]["moved"] == ["Noria"] and _shown(out)["Noria"] == "Drives"
    # a folder of ST without subfolders says nothing about folders
    flat = tmp_path / "flat"
    flat.mkdir()
    r = _server([("plc_project_build", {"src_dir": str(_src(flat)), "template_file": str(_template(flat)),
                                        "out_file": str(flat / "Line.project")})])
    assert "Папки проекта" not in r[0]["content"][0]["text"] and r[0]["structuredContent"]["folders"] == {}


# ------------------------------------------------------------------ the generator and machine-expert read the same folder
def test_machine_expert_reads_the_same_files_of_the_folder(tmp_path):
    """OD-1, item 5. machine-expert is a folder of its own on the engineer's computer, so it repeats the rule of reading
    the ST folder (mesrc.st_files) instead of importing it. The two must not drift apart: what plc_check passed is
    what me_create and me_update write."""
    spec = importlib.util.spec_from_file_location(
        "mesrc_of_machine_expert", Path(__file__).resolve().parent.parent / "hub" / "seed" / "machine-expert" / "mesrc.py")
    mesrc = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mesrc)
    src = _laid_out(tmp_path)
    for folder, name in ((".git", "Hook"), ("_old", "Noria"), ("Mechanisms/_draft", "Draft"), ("PLC2", "Other")):
        (src / folder).mkdir(parents=True)
        (src / folder / f"{name}.st").write_text(f"PROGRAM {name}\nVAR\nEND_VAR\n", encoding="utf-8")
    (src / "PLC2" / "project.json").write_text("{}", encoding="utf-8")
    assert mesrc.st_files(str(src)) == plcbuild.st_files(str(src))
    assert {o["name"]: o["folder"] for o in mesrc.load_dir(str(src))["objects"]} == _folders(plcbuild.load_dir(str(src))) == LAYOUT


def _fan_spec(tmp_path):
    """The specification of test_hub_seed_plc_gen with a block of one's own named for the fans."""
    spec = gen._spec()
    spec["types"]["fan"].update(fb="Fan_class", pins=FAN_PINS)
    return gen._write(tmp_path, spec)


def test_the_generator_finds_a_block_of_ones_own_in_a_subfolder(tmp_path):
    """OD-1, item 5. `_own_fbs` listed the top of the ST folder only: a block laid out in `Mechanisms/` — the layout the
    build already carries to the project — stopped plc_generate with «блок … не найден в папке»."""
    file, out = _fan_spec(tmp_path)
    (out / "Mechanisms").mkdir(parents=True)
    (out / "Mechanisms" / "Fan_class.st").write_text(FAN, encoding="utf-8")
    rep = plcgen.generate(str(file), str(out))
    assert "F1: Fan_class;" in (out / "Mechs.st").read_text(encoding="utf-8")
    assert "F1(AZ := F1_ok,\n\tusl := F1_permit,\n\tvkl => F1_on," in (out / "Mech.st").read_text(encoding="utf-8")
    # the block stays where it was laid out: not copied to the top, not rewritten
    assert (out / "Mechanisms" / "Fan_class.st").read_text(encoding="utf-8") == FAN and not (out / "Fan_class.st").exists()
    assert "Mechanisms" not in " ".join(rep["written"])
    model = plcbuild.load_dir(str(out))
    assert _folders(model)["Fan_class"] == "Mechanisms" and _folders(model)["Mech"] == ""
    assert [i for i in model.check() if i["level"] == "error"] == []
    # a second run finds it again and leaves it alone
    plcgen.generate(str(file), str(out))
    assert (out / "Mechanisms" / "Fan_class.st").read_text(encoding="utf-8") == FAN


@pytest.mark.parametrize("folder, other_program", [("_old", False), (".git", False), ("Mechanisms/_draft", False), ("PLC2", True)])
def test_the_generator_takes_no_block_from_a_folder_that_is_not_the_program(tmp_path, folder, other_program):
    """The rules are those of the build (plcbuild.st_files): a block in a folder kept by tools or in the ST folder of
    another controller would be used by the generator and then missing from the project."""
    file, out = _fan_spec(tmp_path)
    (out / folder).mkdir(parents=True)
    (out / folder / "Fan_class.st").write_text(FAN, encoding="utf-8")
    if other_program:
        (out / folder / "project.json").write_text("{}", encoding="utf-8")
    with pytest.raises(plcgen.GenError, match="блок Fan_class .* не найден"):
        plcgen.generate(str(file), str(out))

