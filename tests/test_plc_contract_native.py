import hashlib
import json

import pytest

from test_hub_seed_plc_contract_gen import _controller, _instance

import mekit
import plccontractnative as native
import plcproj
import plctpl


def _claim(device, channel, variable):
    return dict(device=device, channel=channel, variable=variable)


def _fixture():
    a = _controller('PLC1', _instance('Belt'))
    b = _controller('PLC2', _instance('Lift', True))
    b['tasks'][0]['period_ms'] = 25
    return dict(controllers=[b, a]), {
        'PLC1': dict(model='TM241CE40T', modules=['TM3DI32K'], io_map=[
            _claim('Module_1', 'I0', 'ContractInputs.BeltLocal'),
            _claim('DQ', 'Q0', 'ContractOutputs.BeltDrive')]),
        'PLC2': dict(model='TM241CE40T', modules=['TM3DQ32TK', 'TM3DI32K'], io_map=[
            _claim('Module_2', 'I0', 'ContractInputs.LiftFeedback'),
            _claim('Module_1', 'Q0', 'ContractOutputs.LiftDrive')]),
    }


def test_two_native_units_with_template_and_kit(tmp_path):
    project, specs = _fixture()
    template = tmp_path / 'template.project'
    mekit.compose('TM241CE40T', specs['PLC2']['modules'], str(template))
    specs['PLC2']['template_file'] = template
    original = template.read_bytes()
    out = tmp_path / 'out'
    manifest = native.package(project, specs, out)
    assert json.loads((out / 'manifest.json').read_text()) == manifest
    assert manifest['assembly'] == 'offline_readback_verified'
    assert manifest['compilation'] == 'not_run'
    assert sorted(p.name for p in out.iterdir()) == ['PLC1.project', 'PLC2.project', 'manifest.json']
    assert template.read_bytes() == original
    for uid, fb, instance, period, kind in [('PLC1', 'FB_Belt', 'Belt', '10ms', 'kit'),
                                            ('PLC2', 'FB_Lift', 'Lift', '25ms', 'template')]:
        path = out / f'{uid}.project'
        row = manifest['units'][uid]
        assert row['template']['kind'] == kind
        assert hashlib.sha256(path.read_bytes()).hexdigest() == row['sha256']
        assert plcproj.container(str(path)) == 'sealed'
        assert plctpl.describe(str(path))['modules'] == specs[uid]['modules']
        back = plcproj.load(str(path))
        assert {p['name']: p['folder'] for p in back.pous} == {fb: 'FB', 'Main': 'Programs'}
        assert {g['name']: g['folder'] for g in back.gvls} == {'ContractInputs': 'IO', 'ContractOutputs': 'IO'}
        assert f'{instance}(' in next(p['body'] for p in back.pous if p['name'] == 'Main')
        assert [(t['interval'], t['pous']) for t in back.tasks] == [(period, ['Main'])]
        assert {(c['device'], c['channel'], c['variable']) for c in plcproj.io(str(path)) if c['variable']} == {
            (c['device'], c['channel'], 'Application.' + c['variable']) for c in specs[uid]['io_map']}


@pytest.mark.parametrize(('defect', 'message'), [
    ('unit', 'match every contract unit'), ('model', 'Expected model'), ('id', 'наборе'),
    ('order', 'Native hardware mismatch'), ('missing_io', 'Explicit nonempty'),
    ('unknown_channel', 'Missing or ambiguous'), ('wrong_scope', 'matching I/O direction'),
    ('unknown_variable', 'matching I/O direction'), ('duplicate', 'Duplicate I/O'),
])
def test_rejects_invalid_engineering_without_publishing_any_unit(tmp_path, defect, message):
    project, specs = _fixture()
    b = specs['PLC2']
    if defect == 'unit':
        specs.pop('PLC2')
    elif defect == 'model':
        b.pop('model')
    elif defect == 'id':
        b['model'] = 'PLC2'
    elif defect == 'order':
        t = tmp_path / 'wrong-order.project'
        mekit.compose(b['model'], list(reversed(b['modules'])), str(t))
        b['template_file'] = t
    elif defect == 'missing_io':
        b['io_map'].clear()
    elif defect == 'unknown_channel':
        b['io_map'][0]['channel'] = 'I99'
    elif defect == 'wrong_scope':
        b['io_map'][0]['variable'] = 'ContractOutputs.LiftAlarm'
    elif defect == 'unknown_variable':
        b['io_map'][0]['variable'] = 'ContractInputs.BeltLocal'
    elif defect == 'duplicate':
        b['io_map'].append(dict(b['io_map'][0], variable='ContractInputs.LiftTrip'))
    out = tmp_path / 'out'
    with pytest.raises(native.NativeError, match=message):
        native.package(project, specs, out)
    assert not out.exists()


def test_does_not_replace_output(tmp_path):
    project, specs = _fixture()
    (tmp_path / 'keep').write_text('original')
    with pytest.raises(native.NativeError, match='already exists'):
        native.package(project, specs, tmp_path)
    assert (tmp_path / 'keep').read_text() == 'original'
