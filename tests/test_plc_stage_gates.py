"""Offline stage and package integration; these fixtures never claim a real vendor run."""
import hashlib
import json
from pathlib import Path

import pytest

from test_plc_build_evidence import compiled, plcstage

import plcpackage
import plcspec


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def fixture_spec(root, unit='', controller='TM241CE40R'):
    spec_path = Path(plcspec.path_of(str(root), unit))
    spec_path.parent.mkdir(parents=True, exist_ok=True)
    spec = json.loads(json.dumps(plcspec.SKELETON))
    spec['project'].update(name='Local fixture', controller=controller)
    spec['mechanisms'] = [{'id': 'N1', 'type': 'noria', 'title': 'Noria', 'src': 'Fixture sheet 1',
                           'in': {'speed': 'DI.I0', 'belt': 'DI.I1', 'local_stop': 'DI.I2'}, 'out': {'run': 'DQ.Q0'}}]
    if 'Haiwell' in controller:
        spec['mechanisms'][0]['in'] = {'speed': 'X0', 'belt': 'X1', 'local_stop': 'X2'}
        spec['mechanisms'][0]['out'] = {'run': 'Y0'}
    spec['expected'] = {'mechanisms': 1, 'signals': 4}
    spec_path.write_text(json.dumps(spec), encoding='utf-8')
    return spec_path


def fixture_verification(root, artifact, spec, unit='', controller='TM241CE40R', link=''):
    """Create consistent test data; not a production receipt writer."""
    receipt = Path(str(artifact) + '.plc-verification.json')
    binding = dict(version=1, unit=unit, controller=controller, link=link,
                    ide='haiwell_happy' if artifact.suffix == '.gpc' else 'machine_expert',
                    file=artifact.relative_to(root).as_posix(), sha256=digest(artifact),
                    build_sha256=digest(Path(str(artifact) + '.build.json')),
                    spec_file=spec.relative_to(root).as_posix(), spec_sha256=digest(spec))
    provenance = dict(source='engineer', actor='Synthetic fixture', at='2026-12-08T14:20:11+03:00')
    evidence = dict(binding=binding, spec=dict(verdict='approved', reference='fixture:spec-review', **provenance),
                    test=dict(verdict='verified', method='simulator', reference='fixture:test-run', **provenance),
                    connection=dict(verdict='verified', target=f'fixture:{unit}', operation='connect',
                                    reference='fixture:link-check', **provenance))
    receipt.write_text(json.dumps(evidence), encoding='utf-8')
    return receipt


def fixtures(root, size, order='parallel', failed=False):
    models = ['TM241CE40R', 'Haiwell T32S2T', 'TM241CE40T'][:size]
    names = ['plc/Line-PLC1.project', 'hawell/PLC2/Line.gpc', 'plc/Line-PLC3.project'][:size]
    units = [dict(id=f'PLC{i}', controller=model) for i, model in enumerate(models, 1)]
    update = lambda stage, state, **kw: plcstage.update(str(root), stage, state, **kw)
    update('materials', 'done', facts={'scope': 'full', 'order': order, 'units': units})
    update('decisions', 'done')
    files = []
    for info, name in zip(units, names):
        uid = info['id']
        artifact = root / name
        artifact.parent.mkdir(parents=True, exist_ok=True)
        artifact.write_bytes(b'SYNTHETIC PLC ' + uid.encode())
        spec = fixture_spec(root, uid, info['controller'])
        build = compiled(artifact, source='engineer' if artifact.suffix == '.gpc' else 'me_build')
        verification = fixture_verification(root, artifact, spec, uid, info['controller'])
        update('plc', 'done', unit=uid)
        if failed and uid == 'PLC2':
            compiled(artifact, source='engineer', verdict='failed', errors=1)
            update('build', 'problem', unit=uid)
        else:
            update('build', 'done', unit=uid)
        files.append((artifact, spec, build, verification))
    (root / 'hmi').mkdir()
    (root / 'hmi' / 'Panel.cmtp').write_bytes(b'SYNTHETIC HMI')
    (root / 'docs').mkdir()
    (root / 'docs' / 'Instructions.pdf').write_bytes(b'SYNTHETIC DOCUMENT')
    return update, files


@pytest.mark.parametrize(('size', 'order'), [(2, 'parallel'), (3, 'sequential')])
def test_all_units_allow_handoff_and_package(tmp_path, size, order):
    update, files = fixtures(tmp_path, size, order)
    status = plcstage.update(str(tmp_path))
    assert status['plc_ready'] and status['hmi_allowed'] and status['next'] == 'hmi'
    assert {r['unit']: r['file'] for r in status['plc_gates']} == {
        f'PLC{i}': file.relative_to(tmp_path).as_posix() for i, (file, *_) in enumerate(files, 1)}
    assert all(r['ready'] and not r['issues'] for r in status['plc_gates'])
    assert not plcpackage.build(str(tmp_path))['ready']  # PLC success only offers a separate HMI action.
    for i in range(1, size + 1):
        update('hmi', 'work', unit=f'PLC{i}')
        update('hmi', 'done', unit=f'PLC{i}')
    update('docs', 'work')
    assert update('docs', 'done')['next'] == ''
    got = plcpackage.build(str(tmp_path))
    assert got['ready'] and got['plc_ready'] and not got['issues']


@pytest.mark.parametrize(('failure', 'issue'), [
    ('failed', 'build'), ('no_native', 'build'), ('changed_native', 'build'), ('no_build', 'build'),
    ('changed_build_receipt', 'verification'), ('no_verification', 'verification'), ('wrong_unit', 'verification'),
    ('no_spec', 'spec'), ('invalid_spec', 'spec'), ('changed_spec', 'verification'),
    ('missing_test', 'test'), ('unverified_test', 'test'), ('missing_connection', 'connection'),
    ('unverified_connection', 'connection'), ('missing_target', 'connection'), ('unapproved_spec', 'spec'),
])
def test_one_failed_unit_blocks_all_handoff_and_completion(tmp_path, failure, issue):
    size = 2 if failure == 'failed' else 3
    update, files = fixtures(tmp_path, size, failed=failure == 'failed')
    # When evidence is lost, historical marks from an earlier successful run must not keep the project ready.
    if failure != 'failed':
        for i in range(1, size + 1):
            update('hmi', 'done', unit=f'PLC{i}')
        update('docs', 'done')
    native, spec, build, verification = files[1]
    if failure == 'no_native':
        native.unlink()
    elif failure == 'changed_native':
        native.write_bytes(b'CHANGED')
    elif failure == 'no_build':
        build.unlink()
    elif failure == 'changed_build_receipt':
        compiled(native, source='engineer', at='2026-12-09T14:20:11+03:00')
    elif failure == 'no_verification':
        verification.unlink()
    elif failure == 'no_spec':
        spec.unlink()
    elif failure == 'invalid_spec':
        spec.write_text('not JSON', encoding='utf-8')
    elif failure == 'changed_spec':
        spec.write_bytes(spec.read_bytes() + b'\n')
    elif failure != 'failed':
        rec = json.loads(verification.read_text(encoding='utf-8'))
        if failure == 'wrong_unit':
            rec['binding']['unit'] = 'PLC1'
        elif failure.startswith('missing_'):
            key = failure.removeprefix('missing_')
            if key == 'target':
                del rec['connection']['target']
            else:
                del rec[key]
        elif failure == 'unapproved_spec':
            rec['spec']['verdict'] = 'draft'
        else:
            rec[failure.removeprefix('unverified_')]['verdict'] = 'generated'
        verification.write_text(json.dumps(rec), encoding='utf-8')
    status = plcstage.update(str(tmp_path))
    assert not status['plc_ready'] and not status['hmi_allowed']
    assert status['next'] == 'build' and status['next_unit'] == 'PLC2'
    assert [r['ready'] for r in status['plc_gates']] == ([True, False, True] if size == 3 else [True, False])
    assert issue in {i['stage'] for i in status['plc_gates'][1]['issues']}
    assert status['stages'][-1]['state'] != 'done'
    previous = (tmp_path / 'pipeline.json').read_bytes()
    for stage, extra in [('hmi', {'unit': 'PLC1'}), ('docs', {})]:
        for state in ('work', 'done'):
            with pytest.raises(plcstage.StageError):
                update(stage, state, **extra)
    assert (tmp_path / 'pipeline.json').read_bytes() == previous
    package = plcpackage.build(str(tmp_path))
    assert not package['ready'] and not package['plc_ready']
    assert any(i.get('unit') == 'PLC2' and i['stage'] == issue for i in package['issues'])


def test_unit_roster_corruption_does_not_silently_remove_requirements(tmp_path):
    update, _ = fixtures(tmp_path, 2)
    pipeline = tmp_path / 'pipeline.json'
    data = json.loads(pipeline.read_text(encoding='utf-8'))
    data['facts']['units'].append(dict(data['facts']['units'][1], id='plc2'))
    pipeline.write_text(json.dumps(data), encoding='utf-8')
    original = pipeline.read_bytes()
    assert not plcstage.update(str(tmp_path))['plc_ready']
    assert not plcpackage.build(str(tmp_path))['ready']
    assert pipeline.read_bytes() == original
    assert update('', '', facts={'units': data['facts']['units'][:2]})['plc_ready']


def test_scope_change_cannot_turn_failed_plc_into_hmi_only(tmp_path):
    update, _ = fixtures(tmp_path, 2, failed=True)
    with pytest.raises(plcstage.StageError, match='нельзя переключить'):
        update('hmi', 'done', unit='PLC1', facts={'scope': 'hmi'})
    assert plcstage.update(str(tmp_path))['scope'] == 'full'


def test_cli_records_supplied_results_and_does_not_run_vendor(tmp_path):
    import subprocess
    import sys

    update, files = fixtures(tmp_path, 2)
    receipt_path = files[1][-1]
    request = json.loads(receipt_path.read_bytes())
    receipt_path.unlink()
    source = tmp_path / '_work' / 'external-evidence.json'
    source.write_text(json.dumps(request), encoding='utf-8')
    cli = [sys.executable, str(Path(plcstage.__file__)), 'record-verification',
           '--project-dir', str(tmp_path), '--input', str(source)]
    assert not plcstage.update(str(tmp_path))['plc_ready']
    saved_pipeline = (tmp_path / plcstage.FILE).read_bytes()
    assert not receipt_path.exists()
    result = subprocess.run(cli, check=True, capture_output=True, text=True)
    assert json.loads(result.stdout)['plc_ready']
    assert json.loads(receipt_path.read_bytes()) == request
    assert (tmp_path / plcstage.FILE).read_bytes() == saved_pipeline

    request['connection']['verdict'] = 'failed'
    assert not plcstage.record_verification(str(tmp_path), request)['plc_ready']
    for uid in ('PLC1', 'PLC2'):
        with pytest.raises(plcstage.StageError, match='подключения'):
            update('hmi', 'work', unit=uid)
    request['connection']['verdict'] = 'verified'
    assert plcstage.record_verification(str(tmp_path), request)['plc_ready']
    for i in range(1, 3):
        update('hmi', 'done', unit=f'PLC{i}')
    update('docs', 'done')
    assert plcpackage.build(str(tmp_path))['ready']


@pytest.mark.parametrize('invalid', ['stale', 'wrong_unit', 'missing_provenance', 'unknown_operation', 'missing_zone'])
def test_writer_rejects_unbound_or_unattributed_results(tmp_path, invalid):
    _, files = fixtures(tmp_path, 2)
    native, _, _, receipt = files[-1]
    before = receipt.read_bytes()
    record = json.loads(before)
    if invalid == 'stale':
        native.write_bytes(b'NEW ARTIFACT')
        compiled(native, source='engineer')
    elif invalid == 'wrong_unit':
        record['binding']['unit'] = 'PLC1'
    elif invalid == 'missing_provenance':
        del record['test']['actor']
    elif invalid == 'missing_zone':
        record['spec']['at'] = '2026-12-09T15:22:00'
    else:
        record['connection']['operation'] = 'simulate'
    with pytest.raises(plcstage.StageError):
        plcstage.record_verification(str(tmp_path), record)
    assert receipt.read_bytes() == before
    assert not list(native.parent.glob('.plc-verification-*'))


def test_plc_only_does_not_offer_hmi_and_hmi_only_package_does_not_export_plc(tmp_path):
    old = tmp_path / 'old'
    old.mkdir()
    files = fixture_spec(old)
    native = old / 'plc' / 'Line.project'
    native.parent.mkdir()
    native.write_bytes(b'FIXTURE')
    compiled(native)
    fixture_verification(old, native, files)
    plcstage.update(str(old), facts={'scope': 'plc'})
    for stage in ('materials', 'decisions', 'plc', 'build', 'docs'):
        result = plcstage.update(str(old), stage, 'done')
    assert result['plc_ready'] and not result['hmi_allowed'] and not result['next']
    assert plcpackage.build(str(old))['ready']

    alone = tmp_path / 'panel'
    alone.mkdir()
    fixture_spec(alone)
    (alone / 'plc').mkdir()
    (alone / 'plc' / 'Input.project').write_bytes(b'PLC REFERENCE MATERIAL')
    (alone / 'hmi').mkdir()
    (alone / 'hmi' / 'Panel.cmtp').write_bytes(b'SYNTHETIC HMI')
    plcstage.update(str(alone), facts={'scope': 'hmi'})
    for stage in ('materials', 'decisions', 'hmi', 'docs'):
        result = plcstage.update(str(alone), stage, 'done')
    assert not result['plc_ready'] and result['hmi_allowed'] and result['plc_gates'] == []
    package = plcpackage.build(str(alone))
    assert package['ready'] and not (alone / package['folder'] / 'plc').exists()
