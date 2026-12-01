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
