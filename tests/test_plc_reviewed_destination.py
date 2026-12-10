"""Path guards exercised against a persisted intake review, not mocked plans."""
import os

import pytest

import test_plc_reviewed_generation as reviewed

plcgen = reviewed.plcgen


def _tree(root):
    # Preserve dangling links in the snapshot without following them.
    return {str(p.relative_to(root)): ('link', os.readlink(p)) if p.is_symlink()
            else ('directory',) if p.is_dir() else ('file', p.read_bytes())
            for p in root.rglob('*')}


@pytest.mark.parametrize('case', ['existing', 'direct-link', 'dangling-leaf',
                                  'parent-alias', 'parent-swap', 'leaf-arrives',
                                  'source-change', 'detached-fresh', 'windows-path-checked',
                                  'windows-reparse-parent'])
def test_persisted_review_destination(tmp_path, monkeypatch, case, tmp_path_factory):
    project = tmp_path / 'project'
    project.mkdir()
    generate = plcgen.generate_reviewed
    checked = False

    def check(spec, output, **action):
        nonlocal checked
        if checked:
            return generate(spec, output, **action)
        checked = True
        detached = tmp_path / 'detached'
        detached.mkdir()
        parent = tmp_path / 'parent'
        parent.mkdir()
        target = detached / 'draft'
        candidate = parent / 'draft'
        if case == 'existing':
            candidate.write_bytes(b'original')
        elif case == 'direct-link':
            target.mkdir()
            (target / 'original').write_bytes(b'original')
            candidate.symlink_to(target)
        elif case == 'dangling-leaf':
            candidate.symlink_to(target)
        elif case == 'parent-alias':
            candidate = tmp_path / 'alias' / 'draft'
            candidate.parent.symlink_to(detached)
        elif case == 'windows-reparse-parent':
            from pathlib import Path
            from types import SimpleNamespace
            import stat

            lstat = Path.lstat

            def report_reparse(path):
                info = lstat(path)
                if path == parent:
                    return SimpleNamespace(st_mode=info.st_mode,
                                           st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT)
                return info

            before = _tree(tmp_path)
            with monkeypatch.context() as patch:
                patch.setattr(plcgen, '_reviewed_output_mode', lambda: 'windows_path_checked')
                patch.setattr(Path, 'lstat', report_reparse)
                with pytest.raises(plcgen.GenError, match='symlink or junction'):
                    generate(spec, candidate, **action)
            assert _tree(tmp_path) == before
            return generate(spec, output, **action)
        elif case == 'windows-path-checked':
            with monkeypatch.context() as patch:
                patch.setattr(plcgen, '_reviewed_output_mode', lambda: 'windows_path_checked')
                result = generate(spec, target, **action)
                assert result['output_path_safety'] == 'windows_path_checked'
                assert 'trusted local destination' in result['output_path_warning']
                assert all((target / name).is_file() for name in result['written'])
                before = _tree(tmp_path)
                with pytest.raises(plcgen.GenError, match='already exists'):
                    generate(spec, target, **action)
                assert _tree(tmp_path) == before
            return generate(spec, output, **action)
        elif case == 'detached-fresh':
            result = generate(spec, target, **action)
            assert result['written']
            assert all((target / name).is_file() for name in result['written'])
            return generate(spec, output, **action)

        before = _tree(tmp_path)
        original_spec = spec.read_bytes()
        prepare = reviewed.plcreviewedgen.prepare
        if case in ('parent-swap', 'leaf-arrives', 'source-change'):
            def prepare_then_change(*args):
                nonlocal before
                result = prepare(*args)
                if case == 'parent-swap':
                    parent.rename(tmp_path / 'old-parent')
                    parent.mkdir()  # Same absolute path, different directory.
                elif case == 'leaf-arrives':
                    candidate.symlink_to(target)
                else:
                    spec.write_text(spec.read_text().replace('"id": "M0"', '"id": "Changed"'))
                before = _tree(tmp_path)
                return result
            with monkeypatch.context() as patch:
                patch.setattr(reviewed.plcreviewedgen, 'prepare', prepare_then_change)
                with pytest.raises(plcgen.GenError, match='changed|already exists'):
                    generate(spec, candidate, **action)
        else:
            with pytest.raises(plcgen.GenError, match='already exists|symlink'):
                generate(spec, candidate, **action)
        assert _tree(tmp_path) == before
        if case == 'source-change':
            spec.write_bytes(original_spec)
        return generate(spec, output, **action)

    monkeypatch.setattr(plcgen, 'generate_reviewed', check)
    reviewed.test_persisted_review_generates_and_rejects_stale_spec(
        project, monkeypatch, 'st', False, False, tmp_path_factory)
    assert checked


def test_reviewed_writer_uses_verified_directory_identity(tmp_path):
    from plccontractgen import _write_reviewed_new

    if os.name != 'posix' or not {os.open, os.mkdir} <= os.supports_dir_fd:
        pytest.skip('requires POSIX directory handles')
    parent = tmp_path / 'parent'
    parent.mkdir()
    fd = os.open(parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        moved = parent.rename(tmp_path / 'moved')
        parent.mkdir()
        artifact = 'PLC1/Programs/DriveScan.st'
        assert _write_reviewed_new({artifact: b'draft'}, fd, 'output') == (artifact,)
        assert (moved / 'output' / artifact).read_bytes() == b'draft'
        assert not list(parent.iterdir())
    finally:
        os.close(fd)


def test_legacy_regeneration_preserves_linked_backup(tmp_path):
    import json
    from test_hub_seed_plc_gen import _spec, _write

    spec = _spec()
    source, out = _write(tmp_path, spec)
    plcgen.generate(source, out)
    generated = out / 'Routes.st'
    backup = tmp_path / 'backup.st'
    try:
        os.link(generated, backup)
    except OSError as exc:
        pytest.skip(f'hard links unavailable: {exc}')
    original = backup.read_bytes()
    spec['routes'] = []
    source.write_text(json.dumps(spec))
    plcgen.generate(source, out)
    assert generated.read_bytes() != original
    assert backup.read_bytes() == original
