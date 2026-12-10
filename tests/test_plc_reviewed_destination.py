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
                                  'source-change', 'detached-fresh'])
def test_persisted_review_destination(tmp_path, monkeypatch, case):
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
    reviewed.test_persisted_review_generates_st_and_rejects_stale_spec(project, monkeypatch, False)
    assert checked
