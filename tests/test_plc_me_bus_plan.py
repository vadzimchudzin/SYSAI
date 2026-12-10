"""TM3 bus plan checks: the agent proposes, device descriptions and bus limits decide (offline, not IDE-checked)."""
import sys
from pathlib import Path

SEED = Path(__file__).resolve().parents[1] / 'hub/seed/plc-kit'
sys.path.insert(0, str(SEED))
import plcmebus as bus  # noqa: E402

NS = 'http://www.3s-software.com/schemas/DeviceDescription-1.0.xsd'


def _xml(model, params, types=()):
    enums = ''.join(f'<Enum identifier="T{i}"><Value>{i}</Value><VisibleName>{t}</VisibleName></Enum>'
                    for i, t in enumerate(types))
    ps = ''.join(f'<Parameter ParameterId="{4096 + i}" type="{t}"><Attributes channel="{d}"/><Name>{n}</Name></Parameter>'
                 for i, (n, t, d) in enumerate(params))
    return (f'<DeviceDescription xmlns="{NS}"><Types><EnumType name="{model}.EnumType">'
            f'<Enum identifier="Type_NotUsed"><Value>31</Value><VisibleName>Not used</VisibleName></Enum>{enums}'
            f'</EnumType></Types><Device><DeviceIdentification><Type>1</Type><Id>101a 0001</Id>'
            f'<Version>1.0</Version></DeviceIdentification><DeviceInfo><Name>{model}</Name>'
            f'<OrderNumber>{model}</OrderNumber></DeviceInfo><Connector role="child" interface="X.{model}">'
            f'<HostParameterSet>{ps}<Parameter ParameterId="12288" type="std:BYTE"><Attributes channel="input"/>'
            f'<Name>IBStatusIW0</Name></Parameter></HostParameterSet></Connector></Device></DeviceDescription>').encode()


AI4 = bus.descriptor(_xml('TM3AI4/G', [(f'IW{i}', 'std:INT', 'input') for i in range(4)],
                          ['0 - 10 V', '-10 - +10 V', '0 - 20 mA', '4 - 20 mA']))
DI16 = bus.descriptor(_xml('TM3DI16/G', [(f'I{i}', 'std:BOOL', 'input') for i in range(16)]))
DESC = {'TM3AI4/G': AI4, 'TM3DI16/G': DI16}


def _mod(pos, model='TM3DI16', channels=()):
    return {'position': pos, 'model': model, 'evidence': f'Э3 лист {60 + pos}', 'channels': list(channels)}


def test_descriptor_reads_process_channels_and_signal_types_not_status_bytes():
    assert [c['channel'] for c in AI4['channels']] == ['IW0', 'IW1', 'IW2', 'IW3']
    assert {c['plc_type'] for c in AI4['channels']} == {'INT'}
    assert '4 - 20 mA' in AI4['signal_types'] and 'Not used' not in AI4['signal_types']


def test_analog_channel_binds_as_int_iw_with_signal_and_evidence():
    plan = {'controller': 'TM241CE40R', 'modules': [_mod(1, 'TM3AI4', [
        {'channel': 'IW0', 'tag': 'PT1_Pressure', 'signal': '4-20 mA', 'evidence': 'Э3 лист 64, таблица'}])]}
    r = bus.check(plan, DESC)
    assert r['ready'], r['questions']
    b = r['bindings'][0]
    assert (b['plc_type'], b['area'], b['status']) == ('INT', '%IW', bus.STATUS)
    assert r['modules'][0]['model'] == 'TM3AI4/G'


def test_wrong_or_missing_signal_type_becomes_a_question():
    for sig in ('PT100', None):
        plan = {'modules': [_mod(1, 'TM3AI4', [{'channel': 'IW1', 'tag': 'T1', 'signal': sig, 'evidence': 'p'}])]}
        assert not bus.check(plan, DESC)['ready']


def test_more_than_local_limit_requires_extender_from_specification():
    mods = [_mod(i) for i in range(1, 10)]
    r = bus.check({'modules': mods}, DESC)
    assert any('extender' in q for q in r['questions'])
    r = bus.check({'modules': mods, 'extender': {'model': 'TM3XTRA1', 'evidence': 'Спецификация п.12'}}, DESC)
    assert any('TM3XTRA1 and TM3XREC1' in q for q in r['questions'])  # layout only from their device.xml
    from test_me_bus_extender import FULL
    r = bus.check({'modules': mods, 'extender': {'model': 'TM3XTRA1', 'evidence': 'Спецификация п.12'}}, FULL)
    assert r['ready'], r['questions']
    assert [m['segment'] for m in r['modules']].count('remote') == 2
    assert not bus.check({'modules': [_mod(i) for i in range(1, 16)],
                          'extender': {'model': 'TM3XTRA1', 'evidence': 'x'}}, DESC)['ready']


def test_unknown_model_channel_duplicate_tag_and_missing_evidence_are_questions():
    plan = {'modules': [_mod(1, 'TM3XYZ9'), _mod(2, 'TM3DI16', [
        {'channel': 'I0', 'tag': 'S1', 'evidence': 'p'}, {'channel': 'I1', 'tag': 'S1', 'evidence': 'p'},
        {'channel': 'I99', 'tag': 'S2', 'evidence': 'p'}, {'channel': 'I2', 'tag': 'S3'}])]}
    q = ' | '.join(bus.check(plan, DESC)['questions'])
    for part in ('no manufacturer device description', 'already on', 'no such channel', 'no evidence'):
        assert part in q


def test_real_tm3ai4_descriptor_when_available():
    p = Path('/home/user/me-analog-local/descriptor-local.xml')
    if not p.exists():
        return
    d = bus.descriptor(p.read_bytes())
    assert d['order'] == 'TM3AI4/G' and [c['channel'] for c in d['channels']] == ['IW0', 'IW1', 'IW2', 'IW3']
    r = bus.check({'modules': [_mod(1, 'TM3AI4', [{'channel': 'IW2', 'tag': 'LT1', 'signal': '4 - 20 mA',
                                                     'evidence': 'p'}])]}, {'TM3AI4/G': d})
    assert r['ready'], r['questions']


def test_me_create_inputs_carry_descriptor_identity_and_int_bindings():
    plan = {'modules': [_mod(1, 'TM3DI16', [{'channel': 'I0', 'tag': 'SB1', 'evidence': 'p'}]),
                        _mod(2, 'TM3AI4', [{'channel': 'IW0', 'tag': 'PT1', 'signal': '4 - 20 mA', 'evidence': 'p'}])]}
    out = bus.me_create_inputs(bus.check(plan, DESC))
    assert [m['model'] for m in out['modules']] == ['TM3DI16/G', 'TM3AI4/G'] and out['modules'][0]['type'] == '1'
    assert out['io_map'][1] == {'device': 'Module_2', 'channel': 'IW0', 'variable': 'IO.PT1', 'direction': 'input',
                                'plc_type': 'INT', 'status': bus.STATUS}
    import pytest
    with pytest.raises(bus.BusError):
        bus.me_create_inputs(bus.check({'modules': [_mod(i) for i in range(1, 9)],
                                        'extender': {'model': 'TM3XTRA1', 'evidence': 'x'}}, DESC))
