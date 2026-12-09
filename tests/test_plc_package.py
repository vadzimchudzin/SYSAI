"""hub/seed/plc-kit/plcpackage — «Пакет заказчику»: the folder, the archive, the manifest and the verdict.

The tests build a small project in a temporary folder (nothing from the customer, nothing written outside it) and
prove that the package holds exactly the results, that every file has its checksum, that the status is a draft
until every stage in the scope is done and the engineer has confirmed the compilation, and that drafts in _work/
do not go to the customer.
"""
import hashlib
import json
import sys
import zipfile
from pathlib import Path

import pytest

SEED = Path(__file__).resolve().parent.parent / "hub" / "seed" / "plc-kit"
sys.path.append(str(SEED))
import plcpackage  # noqa: E402
import plcstage  # noqa: E402
import plcspec  # noqa: E402

from test_plc_build_evidence import compiled  # noqa: E402
from test_plc_stage_gates import fixture_verification, synthetic_equipment_review  # noqa: E402


def _project(tmp_path: Path, scope: str = "full") -> Path:
    root = tmp_path / "Линия 1"
    (root / "plc").mkdir(parents=True)
    (root / "hmi").mkdir()
    (root / "docs").mkdir()
    (root / "_work" / "st").mkdir(parents=True)
    (root / "plc" / "Линия1.project").write_bytes(b"PROJECT-BYTES")
    (root / "plc" / "notes.txt").write_text("черновик", encoding="utf-8")
    (root / "_work" / "st" / "Main.st").write_text("PROGRAM Main\nEND_PROGRAM\n", encoding="utf-8")
    (root / "hmi" / "Панель.cmtp").write_bytes(b"HMI-BYTES")
    (root / "docs" / "Руководство.docx").write_bytes(b"DOCX-BYTES")
    (root / "project.md").write_text("# Линия 1\n", encoding="utf-8")
    plcstage.update(str(root), facts={"scope": scope})
    return root


def _spec(root: Path, complete: bool = True) -> None:
    out = Path(plcspec.path_of(str(root)))
    out.parent.mkdir(parents=True, exist_ok=True)
    data = json.loads(json.dumps(plcspec.SKELETON))
    data["project"].update(name="Линия 1", controller="TM241CE40R")
    if complete:
        data["mechanisms"] = [{"id": "N1", "type": "noria", "title": "Норий 1", "src": "Э3 л.2",
                               "in": {"speed": "DI.I0", "belt": "DI.I1", "local_stop": "DI.I2"},
                               "out": {"run": "DQ.Q0"}}]
        data["expected"] = {"mechanisms": 1, "signals": 4}
    out.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def _mark_all_done(root: Path, except_: tuple = ()) -> None:
    if "build" not in except_:
        # the build closes by the record of a clean build of the project file, not by a word (OD-1, item 3)
        artifact = root / "plc" / "Линия1.project"
        compiled(artifact)
        spec = Path(plcspec.path_of(str(root)))
        if spec.is_file():
            fixture_verification(root, artifact, spec)
    for key, _, _ in plcstage.STAGES:
        if key not in except_:
            plcstage.update(str(root), stage=key, state="done")


def test_package_holds_only_results_and_checksums(tmp_path, monkeypatch):
    root = _project(tmp_path)
    got = plcpackage.build(str(root))
    pkg = root / got["folder"]
    manifest = json.loads((pkg / "manifest.json").read_text(encoding="utf-8"))
    paths = sorted(f["path"] for f in manifest["files"])
    assert paths == ["docs/Руководство.docx", "hmi/Панель.cmtp", "plc/Линия1.project", "project.md"]
    assert not (pkg / "plc" / "notes.txt").exists()
    assert not any(p.startswith("_work") for p in paths)
    for f in manifest["files"]:
        assert hashlib.sha256((pkg / f["path"]).read_bytes()).hexdigest() == f["sha256"]


def test_draft_until_every_stage_done_and_compile_confirmed(tmp_path):
    root = _project(tmp_path)
    _spec(root)
    got = plcpackage.build(str(root))
    assert got["status"] == "черновик" and got["ready"] is False
    assert any(i["stage"] == "build" for i in got["issues"])


def test_ready_only_when_all_stages_done(tmp_path, synthetic_equipment_review):
    root = _project(tmp_path)
    _spec(root)
    _mark_all_done(root)
    got = plcpackage.build(str(root))
    assert got["status"] == "готов к отправке"
    assert got["issues"] == []
    report = (root / got["folder"] / "PACKAGE.md").read_text(encoding="utf-8")
    assert "Компиляция проекта Machine Expert" in report


def test_a_project_file_changed_after_the_compilation_keeps_the_package_a_draft(tmp_path, synthetic_equipment_review):
    """pipeline.json still says the build is done; the record was made for other bytes. The package reads the build
    as it stands against the record, so it does not go to the customer as ready, and the record is not packed."""
    root = _project(tmp_path)
    _spec(root)
    _mark_all_done(root)
    assert plcpackage.build(str(root))["ready"] is True
    (root / "plc" / "Линия1.project").write_bytes(b"PROJECT-BYTES-EDITED")
    got = plcpackage.build(str(root))
    assert got["ready"] is False and got["status"] == "черновик"
    assert any((i["stage"], i["state"], i["note"]) ==
               ("build", "todo", "файл проекта изменён после компиляции") for i in got["issues"])
    assert json.loads((root / "pipeline.json").read_text(encoding="utf-8"))["stages"]["build"]["state"] == "done"
    manifest = json.loads((root / got["folder"] / "manifest.json").read_text(encoding="utf-8"))
    assert not any(f["path"].endswith(".build.json") for f in manifest["files"])


def test_missing_specification_blocks_ready(tmp_path):
    root = _project(tmp_path)
    _mark_all_done(root, except_=("hmi", "docs"))
    with pytest.raises(plcstage.StageError, match="спецификац"):
        plcstage.update(str(root), "hmi", "done")
    got = plcpackage.build(str(root))
    assert got["ready"] is False
    assert any(i["stage"] == "spec" for i in got["issues"])


def test_scope_plc_skips_hmi_stage(tmp_path):
    root = _project(tmp_path, scope="plc")
    _spec(root)
    _mark_all_done(root, except_=("hmi", "docs"))
    got = plcpackage.build(str(root))
    assert got["ready"] is False
    assert not any(i["stage"] == "hmi" for i in got["issues"])
    assert any(i["stage"] == "docs" for i in got["issues"])


def test_archive_mirrors_folder(tmp_path):
    root = _project(tmp_path)
    got = plcpackage.build(str(root), name="Линия 1 отправка")
    archive = root / got["archive"]
    with zipfile.ZipFile(archive) as z:
        names = set(z.namelist())
    assert "Линия_1_отправка/PACKAGE.md" in names
    assert "Линия_1_отправка/manifest.json" in names
    assert "Линия_1_отправка/plc/Линия1.project" in names


def test_no_results_is_an_error(tmp_path):
    root = tmp_path / "пусто"
    root.mkdir()
    with pytest.raises(plcpackage.PackageError):
        plcpackage.build(str(root))


def test_missing_panel_project_keeps_a_full_project_a_draft(tmp_path):
    root = _project(tmp_path)
    (root / "hmi" / "Панель.cmtp").unlink()
    _spec(root)
    _mark_all_done(root)
    got = plcpackage.build(str(root))
    assert got["status"] == "черновик"
    assert any(i["stage"] == "hmi" and "проект панели" in i["note"] for i in got["issues"])


def test_a_plc_project_does_not_need_a_panel(tmp_path, synthetic_equipment_review):
    root = _project(tmp_path, scope="plc")
    (root / "hmi" / "Панель.cmtp").unlink()
    _spec(root)
    _mark_all_done(root)
    assert plcpackage.build(str(root))["status"] == "готов к отправке"


def test_the_packaged_specification_is_the_one_that_was_checked(tmp_path):
    root = _project(tmp_path)
    _spec(root)
    (root / "project.spec.json").write_text('{"old": true}', encoding="utf-8")
    _mark_all_done(root)
    got = plcpackage.build(str(root))
    folder = root / got["folder"]
    packed = folder / "spec" / "project.spec.json"
    assert packed.is_file() and '"old"' not in packed.read_text(encoding="utf-8")
    assert not (folder / "project.spec.json").exists()


def test_a_zip_suffix_is_not_part_of_the_name(tmp_path):
    root = _project(tmp_path)
    _spec(root)
    first = plcpackage.build(str(root), name="release.zip")
    second = plcpackage.build(str(root), name="release")
    assert first["archive"] == second["archive"] == "_package/release.zip"


def test_package_copy_must_match_compile_snapshot(tmp_path, monkeypatch):
    root = _project(tmp_path)
    _spec(root)
    _mark_all_done(root)
    original = plcpackage.shutil.copy2

    def copy(src, dst):
        original(src, dst)
        if str(src).endswith('.project'):
            Path(dst).write_bytes(b'CHANGED DURING COPY')

    monkeypatch.setattr(plcpackage.shutil, 'copy2', copy)
    got = plcpackage.build(str(root))
    assert not got['ready']
    manifest = json.loads((root / got['folder'] / 'manifest.json').read_text(encoding='utf-8'))
    assert manifest['build_evidence'][0]['copied_match'] is False


def test_duplicate_cabinet_ids_cannot_make_package_ready(tmp_path, monkeypatch):
    root = _project(tmp_path)
    _spec(root)
    _mark_all_done(root)
    original = plcstage.seen

    def duplicated(path):
        state = original(path)
        state['facts']['units'] = [{'id': 'PLC1'}, {'id': 'plc1'}]
        return state

    monkeypatch.setattr(plcstage, 'seen', duplicated)
    got = plcpackage.build(str(root))
    assert not got['ready']
    assert any(item['stage'] == 'build' for item in got['issues'])


@pytest.mark.parametrize('mutation', ['changed_spec_copy', 'lost_verification'])
def test_package_rechecks_verification_during_copy(tmp_path, monkeypatch, mutation):
    root = _project(tmp_path)
    _spec(root)
    _mark_all_done(root)
    original = plcpackage.shutil.copy2

    def copy(src, dst):
        original(src, dst)
        if str(src).endswith('project.spec.json'):
            if mutation == 'changed_spec_copy':
                Path(dst).write_bytes(b'UNREVIEWED SPECIFICATION')
            else:
                (root / 'plc' / 'Линия1.project.plc-verification.json').unlink()

    monkeypatch.setattr(plcpackage.shutil, 'copy2', copy)
    result = plcpackage.build(str(root))
    assert not result['ready'] and result['status'] == 'черновик'
    assert any(issue['stage'] == 'verification' for issue in result['issues'])
