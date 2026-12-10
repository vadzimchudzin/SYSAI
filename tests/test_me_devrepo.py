import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'hub/seed/plc-kit'))
hwcat = sys.modules.setdefault('hwcat', importlib.import_module('hwcat'))

spec = importlib.util.spec_from_file_location('me_devrepo', ROOT / 'tools/re/me_devrepo.py')
me_devrepo = importlib.util.module_from_spec(spec)
sys.modules.setdefault('me_devrepo', me_devrepo)
spec.loader.exec_module(me_devrepo)


def test_expand_order_numbers():
    assert me_devrepo.expand('TM241CEC24T/U') == ['TM241CEC24T', 'TM241CEC24U']
    assert me_devrepo.expand('TM3DI16/G') == ['TM3DI16', 'TM3DI16G']
    assert me_devrepo.expand('TM3XTRA1') == ['TM3XTRA1']


def test_parse_device_xml(tmp_path):
    d = tmp_path / '51401' / '101a 0401' / '1.0.2.2'
    d.mkdir(parents=True)
    (d / 'device.xml').write_text(
        '<DeviceDescription><Device><DeviceIdentification><Type>51401</Type><Id>101a 0401</Id>'
        '<Version>1.0.2.2</Version></DeviceIdentification><DeviceInfo><OrderNumber>TM3DI16/G</OrderNumber>'
        '</DeviceInfo></Device></DeviceDescription>', encoding='utf-8')
    got = me_devrepo.scan(tmp_path)
    assert got['TM3DI16G'] == {'type': 51401, 'id': '101a 0401', 'version': '1.0.2.2', 'order': 'TM3DI16/G'}


def test_catalog_has_me_devices_for_tm241_and_tm3():
    assert hwcat.me_device('TM241CE40R') == {'type': 4096, 'id': '101a 0715', 'version': '5.2.11.18'}
    assert hwcat.me_device('tm3di16g')['id'] == '101a 0401'


def test_device_tree_order_and_limits():
    t = hwcat.me_device_tree('TM241CE40R', ['TM3DI16', 'TM3DQ16T', 'TM3AI4'])
    assert t['controller']['id'] == '101a 0715'
    assert [m['slot'] for m in t['io_bus']] == [1, 2, 3]
    assert t['io_bus'][1]['model'] == 'TM3DQ16T'
    with pytest.raises(hwcat.MeDeviceError):
        hwcat.me_device_tree('TM241CE40R', ['TM3DI16'] * 8)
    with pytest.raises(hwcat.MeDeviceError):  # 8 local before the bus extension
        hwcat.me_device_tree('TM241CE40R', ['TM3DI16'] * 8 + ['TM3XTRA1', 'TM3XREC1'])
    with pytest.raises(hwcat.MeDeviceError):  # receiver before transmitter / modules between them
        hwcat.me_device_tree('TM241CE40R', ['TM3XREC1', 'TM3XTRA1'])
    with pytest.raises(hwcat.MeDeviceError):
        hwcat.me_device_tree('TM241CE40R', ['TM3XTRA1', 'TM3DI16', 'TM3XREC1'])
    assert len(hwcat.me_device_tree('TM241CE40R', ['TM3DI16'] * 7 + ['TM3XTRA1', 'TM3XREC1', 'TM3DI8'])['io_bus']) == 10


def test_unknown_or_missing_device_is_an_error():
    with pytest.raises(hwcat.MeDeviceError):
        hwcat.me_device('TM3DIA8')  # in the catalogue, no device in the ME 2.2 repository
    with pytest.raises(hwcat.MeDeviceError):
        hwcat.me_device_tree('XYZ', [])
    with pytest.raises(hwcat.MeDeviceError):
        hwcat.me_device_tree('TM241CE40R', ['TM241CE24T'])  # a controller is not an IO-bus module


def test_me_devices_tool_on_the_server():
    import json, subprocess
    lines = [{"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": {}},
             {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
              "params": {"name": "me_devices", "arguments": {"controller": "TM241CE40R", "modules": ["TM3DI16"]}}},
             {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
              "params": {"name": "me_devices", "arguments": {"controller": "TM241CE40R", "modules": ["TM3DI8"] * 8}}}]
    out = subprocess.run([sys.executable, str(ROOT / 'hub/seed/plc-kit/server.py')],
                         input="\n".join(json.dumps(x) for x in lines) + "\n",
                         capture_output=True, text=True, timeout=60, encoding="utf-8").stdout.splitlines()
    r = [json.loads(x) for x in out]
    ok, bad = r[1]["result"], r[2]["result"]
    assert not ok.get("isError") and "101a 0715" in ok["content"][0]["text"] and "101a 0401" in ok["content"][0]["text"]
    assert bad.get("isError")


def test_a_model_without_a_device_names_what_me_2_2_has_and_does_not_put_it_in():
    with pytest.raises(hwcat.MeDeviceError, match='TM3DI8A.*101a 0416'):
        hwcat.me_device('TM3DIA8')
    with pytest.raises(hwcat.MeDeviceError, match=r'TM3XFHSC202 \(type 51430, id 101a 0454'):
        hwcat.me_device('TM3XFHSC202G')
    with pytest.raises(hwcat.MeDeviceError, match=r'TM3XHSC202 \(type 51440, id 101a 0461'):
        hwcat.me_device_tree('TM241CE40T', ['TM3DI16', 'TM3XHSC202G'])
    doc = hwcat._load('plc_schneider.json')
    see = {m['model']: m['me_see'] for m in doc['modules'] if m.get('me_see')}
    assert see == {'TM3DIA8': 'TM3DI8A', 'TM3XFHSC202G': 'TM3XFHSC202', 'TM3XHSC202G': 'TM3XHSC202'}
    assert all(not m.get('me_device') for m in doc['modules'] if m['model'] in see)


def test_tm2_tmc4_tm4_devices_are_known_but_not_put_on_the_bus():
    assert hwcat.me_device('TM2DDI8DT') == {'type': 51200, 'id': '101a 0150', 'version': '3.1.1.15'}
    assert hwcat.me_device('tmc4ai2')['id'] == '101a 04c0'
    assert hwcat.me_device('TM4ES4')['id'] == '101a 04a0'
    with pytest.raises(hwcat.MeDeviceError, match=r'TM2DDI8DT — модуль TM2.*\(слот 2\)'):
        hwcat.me_device_tree('TM241CE40T', ['TM3DI16', 'TM2DDI8DT'])
    with pytest.raises(hwcat.MeDeviceError, match='картридж TMC4'):
        hwcat.me_device_tree('TM241CE40T', ['TMC4AI2'])
    with pytest.raises(hwcat.MeDeviceError, match='модуль TM4'):
        hwcat.me_device_tree('TM241CE40T', ['TM4ES4'])
    # every model is checked before the limit: the eighth module is a TM2, the error says so, not «8 из 7»
    with pytest.raises(hwcat.MeDeviceError, match=r'TM2DDO8TT — модуль TM2.*\(слот 8\)'):
        hwcat.me_device_tree('TM241CE40T', ['TM3DI16'] * 7 + ['TM2DDO8TT'])
    assert hwcat.me_other_note('TM3DI16') is None


def test_other_devices_section_of_the_catalog():
    doc = hwcat._load('plc_schneider.json')
    other = doc['me_other_devices']
    models = [r['model'] for r in other]
    assert len(models) == len(set(models)) == 37
    assert not set(models) & {r['model'] for r in doc['cpus'] + doc['modules']}
    assert {r['bus'] for r in other} == set(hwcat.ME_OTHER_BUS) == {'TM2', 'TMC4', 'TM4'}
    assert all(r['model'].startswith(('TM2', 'TWDNOI')) for r in other if r['bus'] == 'TM2')
    assert {r['model'] for r in other if r['bus'] != 'TM2'} == {
        'TMC4AI2', 'TMC4AQ2', 'TMC4TI2', 'TMC4HOIS01', 'TMC4PACK01', 'TM4ES4', 'TM4PDPS1'}
    assert all(set(r['me_device']) == {'type', 'id', 'version'} for r in other)


def _device(root, type_, id_, ver, order):
    d = root / str(type_) / id_ / ver
    d.mkdir(parents=True)
    (d / 'device.xml').write_text(
        f'<DeviceDescription><Device><DeviceIdentification><Type>{type_}</Type><Id>{id_}</Id><Version>{ver}'
        f'</Version></DeviceIdentification><DeviceInfo><OrderNumber>{order}</OrderNumber></DeviceInfo></Device>'
        f'</DeviceDescription>', encoding='utf-8')


def test_check_compares_the_repository_with_the_catalog(tmp_path, capsys):
    import json
    repo = tmp_path / 'Devices'
    _device(repo, 51401, '101a 0401', '1.0.2.2', 'TM3DI16/G')
    _device(repo, 51200, '101a 0150', '3.1.1.15', 'TM2DDI8DT')
    _device(repo, 51416, '101a 0416', '1.0.2.2', 'TM3DI8A')
    _device(repo, 9, '101a 9999', '1.0', 'ATV320')                    # not a prefix of the catalog: not compared
    ident = {'type': 51401, 'id': '101a 0401', 'version': '1.0.2.2'}
    cat = {'cpus': [], 'modules': [{'model': 'TM3DI16', 'me_device': ident}, {'model': 'TM3DI16G', 'me_device': ident},
                                   {'model': 'TM3DI8A', 'me_device': {'type': 51416, 'id': '101a 0416', 'version': '1.0.2.2'}},
                                   {'model': 'TM3DIA8', 'me_see': 'TM3DI8A'}],
           'me_other_devices': [{'model': 'TM2DDI8DT', 'bus': 'TM2',
                                 'me_device': {'type': 51200, 'id': '101a 0150', 'version': '3.1.1.15'}}]}
    (tmp_path / 'cat.json').write_text(json.dumps(cat), encoding='utf-8')
    assert me_devrepo.main([str(repo), '--check', str(tmp_path / 'cat.json')]) == 0
    assert 'совпадают, устройств в репозитории: 4' in capsys.readouterr().out
    cat['modules'][0]['me_device'] = dict(ident, version='1.0.2.1')
    del cat['me_other_devices']
    (tmp_path / 'cat.json').write_text(json.dumps(cat), encoding='utf-8')
    assert me_devrepo.main([str(repo), '--check', str(tmp_path / 'cat.json')]) == 1
    out = capsys.readouterr().out
    assert 'TM3DI16 (modules): в каталоге 51401 101a 0401 1.0.2.1, в репозитории 51401 101a 0401 1.0.2.2' in out
    assert 'TM2DDI8DT: в репозитории есть (51200 101a 0150 3.1.1.15), в каталоге нет' in out
    assert 'ATV320' not in out


def test_me_devices_tool_names_why_a_tm2_module_is_refused():
    import json, subprocess
    lines = [{"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": {}},
             {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
              "params": {"name": "me_devices", "arguments": {"controller": "TM241CE40T", "modules": ["TM3DI16", "TM2DDI8DT"]}}},
             {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
              "params": {"name": "me_devices", "arguments": {"controller": "TM241CE40T", "modules": ["TM3XFHSC202G"]}}}]
    out = subprocess.run([sys.executable, str(ROOT / 'hub/seed/plc-kit/server.py')],
                         input="\n".join(json.dumps(x) for x in lines) + "\n",
                         capture_output=True, text=True, timeout=60, encoding="utf-8").stdout.splitlines()
    r = [json.loads(x) for x in out]
    tm2, hsc = r[1]["result"], r[2]["result"]
    assert tm2.get("isError") and "модуль TM2" in tm2["content"][0]["text"] and "слот 2" in tm2["content"][0]["text"]
    assert hsc.get("isError") and "в ME 2.2 есть TM3XFHSC202" in hsc["content"][0]["text"]
