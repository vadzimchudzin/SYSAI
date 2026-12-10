"""Package delivery through the real local equipment bridge and synthetic reviewed inputs."""
import copy
import json
from pathlib import Path

import pytest

from test_plc_equipment_bridge import bridge, case, write_json  # noqa: F401
from test_plc_stage_gates import compiled, fixture_verification, plcpackage, plcspec, plcstage


@pytest.fixture
def package_case(case):
    project, bundle, snapshot, units = case
    _, _, original = units['PLC1']
    original_claims = [c for c in snapshot['claims'] if (
        c['scope'].get('configuration', c['scope']).get('unit_id') == 'PLC1')]
    snapshot['claims'] = []
    roster = []
    sources = {}
    for i, unit in enumerate(units, 1):
        args, source, _ = units[unit]
        spec = copy.deepcopy(plcspec.SKELETON)
        spec['project'].update(name=f'Synthetic {unit}', controller='TM241C24R + TM3DI16')
        spec['types']['network_fixture'] = {'in': [], 'out': []}
        spec['mechanisms'] = [dict(id='fixture', type='network_fixture', title='Fixture', src='Fixture sheet')]
        spec['signals'] = [dict(id='start', dir='in', channel='Module_1.I0')]
        spec['expected'] = dict(mechanisms=1, signals=1)
        revision = write_json(project / args['spec_file'], spec)
        assert plcspec.check(spec)['summary']['complete']
        scope = dict(unit_id=unit, line_id=f'Line{i}', cabinet_id=f'Cab{i}', spec_revision=revision)
        cfg = dict(copy.deepcopy(original), **scope)
        write_json(source, dict(version=1, configuration=cfg))
        sources[unit] = source
        for original_claim in original_claims:
            claim = copy.deepcopy(original_claim)
            claim['claim_id'] = f"{unit}-{claim['claim_id']}"
            if 'configuration' in claim['scope']:
                claim['scope']['configuration'] = cfg
            else:
                claim['scope'] = scope
            snapshot['claims'].append(claim)
        roster.append(dict(id=unit, controller=spec['project']['controller'], language='st',
                           line_id=scope['line_id'], cabinet_id=scope['cabinet_id'], spec_revision=revision))
    write_json(bundle, snapshot)
    root = str(project)
    plcstage.update(root, 'materials', 'done', facts=dict(scope='plc', units=roster))
    plcstage.update(root, 'decisions', 'done')
    for row in roster:
        unit = row['id']
        native = project / 'plc' / f'Fixture-{unit}.project'
        native.parent.mkdir(exist_ok=True)
        native.write_bytes(f'Synthetic native bytes {unit}'.encode())
        compiled(native)
        fixture_verification(project, native, Path(plcspec.path_of(root, unit)), unit, row['controller'])
        plcstage.update(root, 'plc', 'done', unit=unit)
        plcstage.update(root, 'build', 'done', unit=unit)
    plcstage.update(root, 'docs', 'done')
    return project, bundle, snapshot, sources


def test_approved_both_cabinets_emit_bound_package(package_case):
    project, _, _, _ = package_case
    got = plcpackage.build(str(project))
    assert got['ready'] and got['plc_ready'] and got['plc_evidence_ready'] and got['equipment_ready'], got
    reviews = got['equipment_reviews']
    assert [(r['unit'], r['status']) for r in reviews] == [('PLC1', 'compatible'), ('PLC2', 'compatible')]
    assert reviews[0]['binding_sha256'] != reviews[1]['binding_sha256']
    manifest = json.loads((project / got['folder'] / 'manifest.json').read_bytes())
    assert manifest['equipment_reviews'] == reviews
    assert not any('equipment.json' in file['path'] for file in manifest['files'])


@pytest.mark.parametrize('failure', ['missing_bundle', 'missing_input', 'incompatible', 'stale_firmware', 'cross_unit', 'input_bytes_race',
                                    'native_bytes_race', 'bundle_bytes_race'])
def test_equipment_bridge_keeps_package_draft(package_case, monkeypatch, failure):
    project, bundle, snapshot, sources = package_case
    second = sources['PLC2']
    expected = 'equipment'
    if failure == 'missing_bundle':
        monkeypatch.delenv(bridge.BUNDLE_ENV)
    elif failure == 'missing_input':
        second.unlink()
    elif failure == 'incompatible':
        for claim in snapshot['claims']:
            if claim['predicate'] == 'physical_facts' and claim['scope']['instance_id'] == 'input' and claim['claim_id'].startswith('PLC2-'):
                claim['value']['groups'][0]['polarity'] = 'source'
        write_json(bundle, snapshot)
    elif failure == 'stale_firmware':
        source = json.loads(second.read_bytes())
        source['configuration']['modules'][0]['firmware'] = 'F2'
        write_json(second, source)
    elif failure == 'cross_unit':
        second.write_bytes(sources['PLC1'].read_bytes())
    else:
        original = plcpackage.shutil.copy2

        def copy_with_change(src, dst):
            result = original(src, dst)
            if str(src).endswith('Fixture-PLC2.project'):
                if failure == 'input_bytes_race':
                    second.write_bytes(second.read_bytes() + b'\n')
                elif failure == 'bundle_bytes_race':
                    bundle.write_bytes(bundle.read_bytes() + b'\n')
                else:
                    Path(src).write_bytes(b'Native bytes changed after copy')
            return result

        monkeypatch.setattr(plcpackage.shutil, 'copy2', copy_with_change)
        if failure == 'native_bytes_race':
            expected = 'verification'
    got = plcpackage.build(str(project))
    assert not got['ready'] and not got['plc_ready'] and not got['equipment_ready'] and not got['hmi_allowed']
    assert any(i['stage'] == expected for i in got['issues']), got
    response = json.loads((project / got['folder'] / 'manifest.json').read_bytes())
    assert not response['plc_ready'] and not response['equipment_ready'] and not response['hmi_allowed']
    if failure == 'incompatible':
        assert got['equipment_reviews'][1]['status'] == 'incompatible'


@pytest.mark.parametrize('target', ['input', 'bundle', 'primary_artifact'])
def test_final_all_cabinet_snapshot_catches_earlier_review_drift(package_case, monkeypatch, target):
    project, bundle, snapshot, sources = package_case
    original = bridge.review
    count = 0

    def review_then_change(project_dir, *, binding, unit):
        nonlocal count
        verdict = original(project_dir, binding=binding, unit=unit)
        count += 1
        if count == 4:
            assert verdict['approved'] and binding['unit'] == 'PLC2'
            if target == 'input':
                sources['PLC1'].unlink()
            elif target == 'bundle':
                bundle.write_bytes(bundle.read_bytes() + b'\n')
            else:
                artifact = snapshot['claims'][0]['artifact_sha256']
                (bundle.with_name(bundle.name + '.artifacts') / artifact).write_bytes(b'Changed')
        return verdict

    monkeypatch.setattr(bridge, 'review', review_then_change)
    got = plcpackage.build(str(project))
    assert count == 4  # two controlled MCP passes, then a common byte check
    assert not got['ready'] and not got['equipment_ready'] and not got['plc_ready'] and not got['hmi_allowed']
    assert got['plc_evidence_ready']
    assert any('общий снимок' in i['note'] for i in got['issues'])
