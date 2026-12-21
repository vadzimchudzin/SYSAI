"""Offline tests of failure atomicity at the reviewed native build boundary."""
import importlib.util
import json
from pathlib import Path

import pytest

from test_hub_seed_plc_contract_gen import _controller, _instance

import mekit
import plcbuild
import plccontractgen
import plcgen
import plcproj
import plcreviewedmeld


@pytest.fixture(scope='module')
def template(tmp_path_factory):
    path = tmp_path_factory.mktemp('reviewed-native-template') / 'template.project'
    mekit.compose('TM241CE40T', ['TM3DI32K'], str(path))
    return path


def _source(tmp_path, language='ST'):
    draft = {'controllers': [dict(_controller('UnitA', _instance('Belt')), language=language)]}
    render = plccontractgen.render if language == 'ST' else plcreviewedmeld.render
    plccontractgen._write_new(render(draft), tmp_path / 'source')
    source = plcbuild.load_dir(tmp_path / 'source' / 'UnitA')
    source.controller = 'TM241CE40T + TM3DI32K'
    assert source.check() == []
    return source


def _map():
    return [dict(device='Module_1', channel='I0', variable='ContractInputs.BeltLocal'),
            dict(device='DQ', channel='Q0', variable='ContractOutputs.BeltDrive')]


@pytest.mark.parametrize('language', ['ST', 'LD'])
def test_serialized_reviewed_native_bindings_and_update(tmp_path, template, language):
    source = _source(tmp_path, language)
    output = str(tmp_path / 'nested' / 'output.project')
    original = template.read_bytes()
    rows, directions = _map(), ['input', 'output']
    result = plcproj.create(source, str(template), output, io_mode='clear', io_map=rows,
                            reviewed_directions=directions)
    assert not result['verify'] and not result['io_bind']['failed']
    assert template.read_bytes() == original
    held = [r for r in plcproj.open_project(output).io_channels() if r['variable']]
    assert {(r['device'], r['channel'], r['variable'], r['new_variable']) for r in held} == {
        (r['device'], r['channel'], 'Application.' + r['variable'], False) for r in rows}
    result = plcproj.update(output, source, io_map=rows, reviewed_directions=directions)
    assert not result['verify'] and len(result['io_bind']['bound']) == 2


@pytest.mark.parametrize('defect', ['device', 'channel', 'direction', 'type', 'variable',
                                 'duplicate_channel', 'duplicate_variable', 'empty'])
def test_preflight_leaves_destination_untouched(tmp_path, template, defect):
    source = _source(tmp_path)
    rows, directions = _map(), ['input', 'output']
    if defect == 'device':
        rows[0]['device'] = 'Missing'
    if defect == 'channel':
        rows[0]['channel'] = 'I999'
    if defect == 'direction':
        directions[0] = 'output'
    if defect == 'type':
        rows[0]['variable'] = 'ContractInputs.OperatingMode'
    if defect == 'variable':
        rows[0]['variable'] = 'ContractInputs.Missing'
    if defect == 'duplicate_channel':
        rows[1].update(device='Module_1', channel='i0', variable='ContractInputs.BeltAuto')
        directions[1] = 'input'
    if defect == 'duplicate_variable':
        rows[1].update(device='Module_1', channel='I1', variable='contractinputs.beltlocal')
        directions[1] = 'input'
    if defect == 'empty':
        rows, directions = [], []
    output = tmp_path / 'output.project'
    for existing in (False, True):
        original = template.read_bytes()
        if existing:
            output.write_bytes(original)
        with pytest.raises(plcproj.ProjectFileError):
            if existing:
                plcproj.update(str(output), source, io_map=rows, reviewed_directions=directions)
            else:
                plcproj.create(source, str(template), str(output), io_map=rows, reviewed_directions=directions)
        assert output.read_bytes() == original if existing else not output.exists()


@pytest.mark.parametrize('existing', [False, True])
def test_readback_failure_does_not_publish(tmp_path, template, monkeypatch, existing):
    source = _source(tmp_path)
    output = tmp_path / 'output.project'
    original = template.read_bytes()
    if existing:
        output.write_bytes(original)
    native_open = plcproj.open_project

    def reopen(path):
        native = native_open(path)
        if Path(path).name == 'validated.project':
            native.set_io('DQ', 'Q0', '')
        return native

    monkeypatch.setattr(plcproj, 'open_project', reopen)
    with pytest.raises(plcproj.ProjectFileError, match='readback exactly'):
        plcproj.create(source, str(template), str(output), overwrite=existing, io_map=_map(),
                       reviewed_directions=['input', 'output'])
    assert output.read_bytes() == original if existing else not output.exists()
    assert not list(tmp_path.glob('.reviewed-*'))


@pytest.mark.parametrize('contents', [None, '{}', '[]', '[null]', '[',
    '[{"device":"DI","device":"DQ","channel":"I0","variable":"C.B"}]',
    json.dumps([_map()[0], {**_map()[1], 'extra': True}]),
    json.dumps([dict(_map()[0], device=12)]), json.dumps([dict(_map()[0], variable=' ')])])
def test_reviewed_map_rejects_entire_malformed_input(tmp_path, contents):
    if contents is not None:
        (tmp_path / 'io_map.json').write_text(contents, encoding='utf-8')
    with pytest.raises(plcgen.GenError):
        plcgen.load_reviewed_io_map(tmp_path)


def test_legacy_map_filter_is_unchanged(tmp_path):
    (tmp_path / 'io_map.json').write_text(json.dumps([_map()[0], None]), encoding='utf-8')
    assert plcgen.load_io_map(tmp_path) == _map()[:1]
    with pytest.raises(plcgen.GenError):
        plcgen.load_reviewed_io_map(tmp_path)


_KIT_SERVER = None


def _kit_server():
    global _KIT_SERVER
    if _KIT_SERVER is None:
        path = Path(__file__).resolve().parents[1] / 'hub' / 'seed' / 'plc-kit' / 'server.py'
        spec = importlib.util.spec_from_file_location('plc_kit_server_for_build_preflight', path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        _KIT_SERVER = module
    return _KIT_SERVER


@pytest.mark.parametrize('defect', ['absent_map', 'empty_map', 'bad_row', 'detached', 'metadata_removed'])
def test_public_build_rejects_before_opening_native_destination(tmp_path, defect):
    server = _kit_server()

    _source(tmp_path)
    folder = tmp_path / 'source' / 'UnitA'
    meta = folder / 'project.json'
    initial = json.loads(meta.read_text(encoding='utf-8'))
    initial['controller'] = 'TM241CE40T + TM3DI32K'
    if defect != 'metadata_removed':
        initial['reviewed_source'] = dict(unit='UnitA', revision='fixture', environment='Machine Expert', language='ST')
    meta.write_text(json.dumps(initial), encoding='utf-8')
    (folder / 'reviewed-generation.json').write_text('{}', encoding='utf-8')
    if defect != 'absent_map':
        rows = [] if defect == 'empty_map' else _map() + [None] if defect == 'bad_row' else _map()
        (folder / 'io_map.json').write_text(json.dumps(rows), encoding='utf-8')
    for original in (None, b'existing file must remain byte-for-byte intact'):
        output = tmp_path / 'existing.project'
        if original is not None:
            output.write_bytes(original)
        result = server._call('plc_project_build', dict(src_dir=str(folder), out_file=str(output)))
        assert result['isError'] and result['structuredContent']['written'] is False, result
        assert output.read_bytes() == original if original is not None else not output.exists()
