"""Offline stage and package integration; these fixtures never claim a real vendor run."""
import hashlib
import json
import sys
from types import SimpleNamespace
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
    ide = 'haiwell_happy' if artifact.suffix == '.gpc' else 'machine_expert'
    state = plcstage.read(str(root))
    config = next((u for u in state['facts'].get('units', []) if u['id'] == unit), state['facts'])
    picked, config_hash = plcstage._verification_config(str(root.resolve()), config, unit,
                                                       bool(plcstage.units_of(state)), ide, controller)
    binding = dict(version=2, unit=unit, controller=controller, link=link, ide=ide,
                   language=picked['language'], style=picked['style'], config_sha256=config_hash,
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


@pytest.fixture
def synthetic_equipment_review(monkeypatch):
    calls = []

    def review(project_dir, *, binding, unit):
        calls.append((project_dir, binding, unit))
        return dict(status='compatible', approved=True, reason='Synthetic fixture',
                    configuration_sha256='a' * 64, catalog_revision='b' * 64, claim_bundle_revision='c' * 64,
                    engineering_input_sha256='d' * 64, binding_sha256='e' * 64)

    bridge = SimpleNamespace(review=review, verify_snapshot=lambda project_dir, *, reviews: True)
    monkeypatch.setitem(sys.modules, 'plcequipmentgate', bridge)
    return bridge, calls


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
def test_all_units_allow_handoff_and_package(tmp_path, size, order, synthetic_equipment_review):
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
    assert got['ready'] and got['plc_ready'] and got['equipment_ready'] and not got['issues']
    _, calls = synthetic_equipment_review
    expected = [f'PLC{i}' for i in range(1, size + 1)]
    assert [u['id'] for _, b, u in calls[-2 * size:]] == expected * 2
    assert all(b['unit'] == u['id'] for _, b, u in calls)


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


def test_cli_records_supplied_results_and_does_not_run_vendor(tmp_path, synthetic_equipment_review):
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


def test_plc_only_does_not_offer_hmi_and_hmi_only_package_does_not_export_plc(tmp_path, synthetic_equipment_review):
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
    assert package['equipment_ready'] is None and package['equipment_reviews'] == []


@pytest.mark.parametrize('mutation', ['language', 'style', 'modules', 'cabinet', 'source_reference',
                                      'create_io', 'change_io', 'remove_io', 'project_metadata', 'legacy_binding'])
def test_receipts_expire_on_effective_configuration_changes(tmp_path, mutation):
    update, files = fixtures(tmp_path, 2)
    folder = tmp_path / '_work' / 'st' / 'PLC1'
    folder.mkdir(parents=True)
    io_map = folder / 'io_map.json'
    native, spec, build, receipt = files[0]
    project = str(tmp_path)
    if mutation in ('change_io', 'remove_io'):
        io_map.write_text('[{"channel":"I0"}]')
    update('', '', facts={'units': [{'id': 'PLC1', 'language': 'st', 'style': '630-01-LD',
                                      'src': 'sheet 1', 'cabinet': 'Cabinet 1'}]})
    fixture_verification(tmp_path, native, spec, 'PLC1')
    baseline = plcstage.update(project)
    assert baseline['plc_ready'] and baseline['plc_gates'][0]['binding']['language'] == 'st'
    for uid in ('PLC1', 'PLC2'):
        update('hmi', 'done', unit=uid)
    update('docs', 'done')
    choices = {'language': {'language': 'ld'}, 'style': {'style': '630-02-LD'},
               'modules': {'controller': 'TM241CE40R + TM3DI32K'}, 'cabinet': {'cabinet': 'Cabinet A'},
               'source_reference': {'src': 'sheet 1 rev B'}}
    old_record = json.loads(receipt.read_bytes())
    if mutation in choices:
        unit = dict(plcstage.read(project)['facts']['units'][0], **choices[mutation])
        update('', '', facts={'units': [unit]})
    elif mutation in ('change_io', 'create_io'):
        io_map.write_text('[{"channel":"I1"}]')
    elif mutation == 'remove_io':
        io_map.unlink()
    elif mutation == 'project_metadata':
        (folder / 'project.json').write_text('{"controller":"TM241CE40R + TM3DI32K"}')
    else:
        old_record['binding']['version'] = 1
        for field in ('language', 'style', 'config_sha256'):
            del old_record['binding'][field]
        receipt.write_text(json.dumps(old_record))
    status = plcstage.update(project)
    first, second = status['plc_gates']
    assert not status['plc_ready'] and not status['hmi_allowed'] and second['ready'] and not first['ready']
    assert status['next_unit'] == 'PLC1'
    if mutation == 'modules' and first['binding'] is None:
        assert any('спецификации не совпадают' in i['note'] for i in first['issues'])
        assert not plcpackage.build(project)['ready']
        with pytest.raises(plcstage.StageError):
            plcstage.record_verification(project, old_record)
        return
    assert first['binding']['version'] == 2
    if mutation == 'language':
        assert first['binding']['language'] == 'ld'
    if mutation != 'legacy_binding':
        assert first['binding']['config_sha256'] != baseline['plc_gates'][0]['binding']['config_sha256']
    assert (first['binding']['sha256'], first['binding']['spec_sha256'], first['binding']['build_sha256']) == (
        digest(native), digest(spec), digest(build))
    assert any(i['stage'] == 'verification' for i in first['issues'])
    assert not plcpackage.build(project)['ready']
    with pytest.raises(plcstage.StageError):
        plcstage.record_verification(project, old_record)


def test_cosmetic_updates_do_not_invalidate_verified_config(tmp_path):
    update, _ = fixtures(tmp_path, 2)
    status = update('', '', facts={'units': [{'id': 'PLC1', 'title': 'New display title'}], 'order': 'sequential'})
    assert status['plc_ready'] and status['hmi_allowed']


def test_happy_st_cannot_accept_verification(tmp_path):
    update, files = fixtures(tmp_path, 2)
    update('', '', facts={'units': [{'id': 'PLC2', 'language': 'st'}]})
    native, spec, _, receipt = files[1]
    fixture_verification(tmp_path, native, spec, 'PLC2', 'Haiwell T32S2T')
    with pytest.raises(plcstage.StageError):
        plcstage.record_verification(str(tmp_path), json.loads(receipt.read_bytes()))
    assert not plcstage.update(str(tmp_path))['plc_ready']


def test_extra_native_makes_package_draft(tmp_path, synthetic_equipment_review):
    update, _ = fixtures(tmp_path, 2)
    for uid in ('PLC1', 'PLC2'):
        update('hmi', 'done', unit=uid)
    update('docs', 'done')
    assert plcpackage.build(str(tmp_path))['ready']
    (tmp_path / 'plc' / 'Unrelated-PLC9.project').write_bytes(b'OTHER')
    result = plcpackage.build(str(tmp_path))
    assert not result['ready']
    assert any('Unrelated-PLC9.project' in issue['note'] for issue in result['issues'])


def test_dropping_failed_unit_retains_surviving_stages(tmp_path):
    update, _ = fixtures(tmp_path, 2, failed=True)
    status = update('', '', facts={'drop_units': ['PLC2']})
    assert plcstage.read(str(tmp_path))['stages']['build']['state'] == 'done'
    assert status['plc_ready'] and plcstage.update(str(tmp_path))['plc_ready']


def test_native_path_cannot_name_two_cabinets(tmp_path):
    update, files = fixtures(tmp_path, 2)
    native = files[0][0]
    ambiguous = native.rename(native.with_name('Line-PLC1-PLC2.project'))
    compiled(ambiguous)
    status = plcstage.update(str(tmp_path))
    assert not status['plc_gates'][0].get('file')
    assert any('другой шкаф' in issue['note'] for issue in status['plc_gates'][0]['issues'])


@pytest.mark.parametrize('key', ['revision', 'line_id', 'cabinet_id', 'spec_revision'])
def test_engineering_identifiers_are_retained_and_bound(tmp_path, key):
    update, _ = fixtures(tmp_path, 2)
    status = update('', '', facts={'units': [{'id': 'PLC1', key: 'A2'}]})
    assert plcstage.read(str(tmp_path))['facts']['units'][0][key] == 'A2'
    assert not status['plc_gates'][0]['ready'] and status['plc_gates'][1]['ready']
    update('', '', facts={'units': [{'id': 'PLC1', 'title': 'New title'}]})
    assert plcstage.read(str(tmp_path))['facts']['units'][0][key] == 'A2'


def test_conflicting_spec_hardware_cannot_be_reapproved(tmp_path):
    update, files = fixtures(tmp_path, 2)
    config = 'TM241CE40R + TM3DI32K'
    update('', '', facts={'units': [{'id': 'PLC1', 'controller': config}]})
    native, spec, _, _ = files[0]
    spec_data = json.loads(spec.read_bytes())
    spec_data['project']['controller'] = 'TM241CE40R'
    spec.write_text(json.dumps(spec_data))  # model-assignment writes can synchronize the spec automatically
    receipt = fixture_verification(tmp_path, native, spec, 'PLC1', config)
    with pytest.raises(plcstage.StageError):
        plcstage.record_verification(str(tmp_path), json.loads(receipt.read_bytes()))
    spec_data['project']['controller'] = 'Schneider Electric TM241CE40R, TM3DI32K'
    spec.write_text(json.dumps(spec_data))
    receipt = fixture_verification(tmp_path, native, spec, 'PLC1', config)
    assert plcstage.record_verification(str(tmp_path), json.loads(receipt.read_bytes()))['plc_ready']


def test_package_snapshot_race_clears_exported_ready_flags(tmp_path, monkeypatch, synthetic_equipment_review):
    update, files = fixtures(tmp_path, 2)
    for uid in ('PLC1', 'PLC2'):
        update('hmi', 'done', unit=uid)
    update('docs', 'done')
    original_seen = plcstage.seen
    calls = 0

    def see_then_change(root):
        nonlocal calls
        calls += 1
        if calls == 2:
            files[0][3].unlink()
        return original_seen(root)

    monkeypatch.setattr(plcstage, 'seen', see_then_change)
    package = plcpackage.build(str(tmp_path))
    manifest = json.loads((tmp_path / package['folder'] / 'manifest.json').read_bytes())
    assert not package['ready']
    for output in (package, manifest):
        assert not output['plc_ready'] and not output['hmi_allowed']
        assert not any(gate['ready'] for gate in output['plc_gates'])


def test_hardware_signature_retains_bus_order_quantity_and_sku_suffix():
    signature = plcstage._hardware_signature
    expected = signature('TM241CE40R + 2×TM3DI32K + TM3DQ16T')
    assert signature('Schneider Electric TM241CE40R, TM3DI32K, TM3DI32K, TM3DQ16T') == expected
    assert signature('TM241CE40R + TM3DQ16T + 2×TM3DI32K') != expected
    assert signature('TM241CE40R + TM3DI32K + TM3DQ16T') != expected
    assert signature('TM241CE40T + 2×TM3DI32K + TM3DQ16T') != expected


def test_documented_equipment_identity_round_trips_through_unit_plan(tmp_path):
    import plcunits
    identity = dict(line_id='line-1', cabinet_id='cab-A', spec_revision='rev-2')
    result = plcunits.plan([dict(id='PLC1', controller='TM241CE40R', **identity)])
    plcstage.update(str(tmp_path), facts=result['facts'])
    saved = plcstage.read(str(tmp_path))['facts']['units'][0]
    assert {k: saved[k] for k in identity} == identity


@pytest.mark.parametrize('failure', ['missing_bridge', 'missing_bundle', 'incompatible', 'false_approval',
                                    'missing_digest', 'exception', 'digest_changed', 'final_incompatible', 'mixed_bundles',
                                    'no_snapshot_helper', 'non_boolean_snapshot', 'missing_input_digest',
                                    'invalid_binding_digest', 'final_binding_changed'])
def test_equipment_delivery_fails_closed(tmp_path, monkeypatch, synthetic_equipment_review, failure):
    update, _ = fixtures(tmp_path, 2)
    for i in (1, 2):
        uid = f'PLC{i}'
        update('hmi', 'done', unit=uid)
    update('docs', 'done')
    bridge, calls = synthetic_equipment_review
    original = bridge.review

    def review(project_dir, *, binding, unit):
        result = original(project_dir, binding=binding, unit=unit)
        if binding['unit'] != 'PLC2':
            return result
        if failure == 'missing_bundle':
            return dict(status='needs_evidence', approved=False, reason='missing bundle')
        if failure == 'incompatible' or (failure == 'final_incompatible' and len(calls) > 2):
            return dict(status='incompatible', approved=False, reason='constraint failed')
        if failure == 'false_approval':
            result['approved'] = 1
        if failure == 'mixed_bundles':
            result['claim_bundle_revision'] = '9' * 64
        if failure == 'missing_digest':
            result.pop('claim_bundle_revision')
        if failure == 'exception':
            raise ValueError('bad operator bundle')
        if failure == 'missing_input_digest':
            result.pop('engineering_input_sha256')
        if failure == 'invalid_binding_digest':
            result['binding_sha256'] = 'x' * 64
        if failure == 'final_binding_changed' and len(calls) > 2:
            result['binding_sha256'] = '9' * 64
        if failure == 'digest_changed' and len(calls) > 2:
            result['configuration_sha256'] = 'f' * 64
        return result

    bridge.review = review
    if failure == 'no_snapshot_helper':
        del bridge.verify_snapshot
    if failure == 'non_boolean_snapshot':
        bridge.verify_snapshot = lambda *a, **kw: 1
    if failure == 'missing_bridge':
        monkeypatch.setitem(sys.modules, 'plcequipmentgate', None)
    result = plcpackage.build(str(tmp_path))
    manifest = json.loads((tmp_path / result['folder'] / 'manifest.json').read_bytes())
    assert not result['ready'] and result['status'] == 'черновик'
    for output in (result, manifest):
        assert output['plc_evidence_ready'] and not output['equipment_ready']
        assert not output['plc_ready'] and not output['hmi_allowed']
        assert any(issue['stage'] == 'equipment' for issue in output['issues'])
    if failure in ('digest_changed', 'final_incompatible', 'final_binding_changed'):
        assert [binding['unit'] for _, binding, _ in calls] == ['PLC1', 'PLC2', 'PLC1', 'PLC2']
