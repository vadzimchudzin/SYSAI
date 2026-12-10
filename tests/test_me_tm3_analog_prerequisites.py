"""Fail-closed checks only. Template identity doubles are not native analog donors."""
import pytest

from test_hub_seed_plc_templates import P, _template, plctpl

import hwcat
import mekit


@pytest.mark.parametrize('requested', ['TM3AI4', 'TM3AI4G', 'TM3AI4/G'])
def test_catalog_or_family_label_does_not_supply_native_analog_object(tmp_path, requested):
    output = tmp_path / 'no-native-object.project'
    assert requested not in mekit.models()['modules']
    with pytest.raises(mekit.KitError, match=r'\.project Machine Expert.*IO_Bus') as exc:
        mekit.compose('TM241CE40T', ['TM3DI32K', requested], str(output))
    assert requested in str(exc.value)
    assert not output.exists()


def test_shared_cpu_order_alias_does_not_choose_physical_electrical_variant():
    assert mekit.model('TM241CE40T/U') == plctpl.model('TM241CE40T/U') == 'TM241CE40T'
    assert mekit.model('TM241CE40U') == plctpl.model('TM241CE40U') == 'TM241CE40U'
    assert not hwcat.find_controller('TM241CE40T/U')['ok']
    assert hwcat.find_controller('TM241CE40T')['cpu']['output'] == 'transistor source'
    assert hwcat.find_controller('TM241CE40U')['cpu']['output'] == 'transistor sink'
    assert plctpl.model('TM3AI4/U') != 'TM3AI4'


@pytest.mark.parametrize('requested', ['TM3AI4', 'TM3AI4G', 'TM3AI4/G'])
def test_vendor_group_label_in_template_is_not_an_exact_module(tmp_path, requested):
    _template(tmp_path / 'group.project', 'TM241CE40T/U', ['TM3AI4/G'])
    found = plctpl.pick('TM241CE40T', [requested], extra=str(tmp_path))
    assert found['match'] is None
    assert 'TM3AI4/G' in found['closest'][0]['diff']['identity'][0]


def test_template_does_not_use_analog_display_name_as_an_order_number(tmp_path):
    file = _template(tmp_path / 'display-only.project', 'TM241CE40T/U', ['TM3AI4'])
    project = P.MEProject.open(str(file))
    module = mekit._bus_modules(project)[0]
    obj = project.object(module)
    assert obj['DefaultDeviceInfo']['Name'] == 'TM3AI4'
    obj['DefaultDeviceInfo']['OrderNumber'] = ''
    project.a.store(module.guid + '.object', obj)
    project.save(str(file))
    report = plctpl.describe(str(file))
    assert report['modules'] == ['']
    assert 'Module_1' in report['identity_issues'][0]
    assert plctpl.pick('TM241CE40T', ['TM3AI4'], extra=str(tmp_path))['match'] is None
    assert plctpl.pick('TM241CE40T', [], extra=str(tmp_path))['match'] is None


def test_duplicate_bus_positions_do_not_match_even_with_right_inventory(tmp_path):
    _template(tmp_path / 'duplicate-position.project', 'TM241CE40T/U',
              ['TM3DI32K', 'TM3DQ16TK'], names={2: 'Module_01'})
    result = plctpl.pick('TM241CE40T', ['TM3DQ16TK', 'TM3DI32K'], extra=str(tmp_path))
    assert result['match'] is None
    assert result['closest'][0]['order_known'] is False
    assert 'порядок не известен' in result['closest'][0]['diff']['order']
