"""Render-time checks shared by the reviewed ST and LD adapters."""
import pytest

from test_hub_seed_plc_contract_gen import _controller, _instance
import plccontractgen as gen
import plcreviewedmeld as ld


@pytest.fixture(params=['ST', 'LD'])
def render(request):
    language = request.param
    adapter = gen if language == 'ST' else ld

    def run(*instances):
        return adapter.render({'controllers': [dict(_controller('UnitA', *instances), language=language)]})

    return run


@pytest.mark.parametrize('restart', ['OperatingMode', 'operatingmode'])
def test_mode_and_restart_must_not_alias_on_one_instance(render, restart):
    belt = _instance('Belt')
    belt['inputs']['Restart'] = restart
    with pytest.raises(gen.DraftError, match='Mode and Restart require separate symbols'):
        render(belt)


def test_enum_roles_cannot_be_cross_wired_between_instances(render):
    belt, lift = _instance('Belt'), _instance('Lift', True)
    lift['inputs'].update(Mode='LiftMode', Restart='OperatingMode')
    with pytest.raises(gen.DraftError, match='Lift/Restart:.*Belt/Mode'):
        render(belt, lift)


def test_same_role_enum_ports_and_compatible_booleans_can_be_shared(render):
    belt, lift = _instance('Belt'), _instance('Lift', True)
    belt['inputs']['permits']['enable'] = {'symbol': 'BeltLocal', 'invert': True}
    files = render(belt, lift)
    inputs = files['UnitA/IO/ContractInputs.st']
    for declaration in (b'OperatingMode : USINT;', b'RestartImage : USINT;', b'BeltLocal : BOOL;'):
        assert inputs.count(declaration) == 1


@pytest.mark.parametrize('first, second', [('input', 'output'), ('output', 'input'), ('output', 'output')])
def test_aliased_output_writer_or_input_is_rejected(render, first, second):
    belt, lift = _instance('Belt'), _instance('Lift', True)
    for instance, kind, symbol in [(belt, first, 'Shared'), (lift, second, 'shared')]:
        if kind == 'input':
            instance['inputs']['ManualStart'] = symbol
        else:
            instance['results']['DriveCommand'] = symbol
    with pytest.raises(gen.DraftError, match='Duplicate controller symbol: shared'):
        render(belt, lift)


def test_opposite_raw_requirements_for_readiness_are_rejected(render):
    belt = _instance('Belt')
    belt['inputs']['permits']['enable'] = belt['inputs']['stops']['local']
    with pytest.raises(gen.DraftError, match='contradictory logical bindings: BeltLocal'):
        render(belt)
