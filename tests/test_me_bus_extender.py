"""TM3 bus extender: the layout comes from the manufacturer device descriptions, not from an assumption.

TM3XTRA1.xml / TM3XREC1.xml of Machine Expert V2.2 say: IO_Bus ("IO bus - TM3") has a 'Local IO' connector for up to 7
modules and a 'Remote IO' connector (interface MSD.TM2-3.ExpansionBus.TM3XTRA1, max 1) for the transmitter; the
transmitter carries the receiver TM3XREC1 as a <Fixed> module (the IDE creates it itself); the receiver has a parent
connector MSD.TM2-3.ExpansionBus for up to 7 remote modules. plcmebus turns a checked plan into that order; me_job puts it
in, finds the receiver by its device identification and reads every level back. The fake Machine Expert follows the
same descriptions; that the real IDE does the same is the engineer's check on a computer with Machine Expert.
"""
import importlib
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'hub/seed/plc-kit'))
sys.path.insert(0, str(ROOT / 'hub/seed/machine-expert'))
sys.path.insert(0, str(ROOT / 'tests'))
import plcmebus as bus  # noqa: E402
from test_plc_me_bus_plan import DESC, _mod  # noqa: E402

NS = 'http://www.3s-software.com/schemas/DeviceDescription-1.0.xsd'


def _ext_xml(model, type_, id_, parent):
    return (f'<DeviceDescription xmlns="{NS}"><Device><DeviceIdentification><Type>{type_}</Type><Id>{id_}</Id>'
            f'<Version>1.0.1.22</Version></DeviceIdentification><DeviceInfo><Name>{model}</Name>'
            f'<OrderNumber>{model}</OrderNumber></DeviceInfo>'
            f'<Connector role="child" interface="MSD.TM2-3.ExpansionBus.{model}"><HostParameterSet/></Connector>'
            f'{parent}</Device></DeviceDescription>').encode()


TRA = bus.descriptor(_ext_xml('TM3XTRA1', 51426, '101a 0450',
                              '<Connector role="parent" interface="MSD.TM2-3.ExpansionBus.TM3XREC1"><Fixed><Module>'
                              '<DeviceIdentification deviceType="51427" deviceId="101a 0451" version="1.0.1.22"/>'
                              '</Module></Fixed></Connector>'))
REC = bus.descriptor(_ext_xml('TM3XREC1', 51427, '101a 0451',
                              '<Connector role="parent" interface="MSD.TM2-3.ExpansionBus"><Var max="7"/></Connector>'))
FULL = dict(DESC, TM3XTRA1=TRA, TM3XREC1=REC)
EXT = {'model': 'TM3XTRA1', 'evidence': 'Спецификация п.12'}
REAL = Path('/home/user/me-ext')


def test_descriptor_reads_the_fixed_receiver_and_the_remote_limit():
    assert TRA['parents'][0]['fixed'] == [{'type': '51427', 'id': '101a 0451', 'version': '1.0.1.22'}]
    assert REC['parents'] == [{'interface': 'MSD.TM2-3.ExpansionBus', 'max': 7, 'fixed': []}]


@pytest.mark.skipif(not (REAL / 'TM3XTRA1.xml').exists(), reason='the ME V2.2 descriptions are not on this machine')
def test_the_real_me_descriptions_give_the_same_layout():
    tra = bus.descriptor((REAL / 'TM3XTRA1.xml').read_bytes())
    rec = bus.descriptor((REAL / 'TM3XREC1.xml').read_bytes())
    assert (tra['type'], tra['id'], rec['type'], rec['id']) == ('51426', '101a 0450', '51427', '101a 0451')
    r = bus.check({'modules': [_mod(i) for i in range(1, 10)], 'extender': EXT},
                  dict(DESC, TM3XTRA1=tra, TM3XREC1=rec))
    assert r['ready'], r['questions']
    assert r['extender_layout']['remote_max'] == 7


def test_an_extender_without_its_device_descriptions_is_a_question_not_a_guess():
    r = bus.check({'modules': [_mod(i) for i in range(1, 10)], 'extender': EXT}, DESC)
    assert not r['ready'] and any('TM3XTRA1 and TM3XREC1' in q for q in r['questions'])
    with pytest.raises(bus.BusError):
        bus.me_create_inputs(r)


def test_layout_rules_local_first_and_limits_from_the_descriptions():
    mods = [_mod(i) for i in range(1, 4)]
    mods[0]['segment'] = 'remote'
    q = ' | '.join(bus.check({'modules': mods, 'extender': EXT}, FULL)['questions'])
    assert 'local modules must come before the extender' in q
    many = [dict(_mod(i), segment='local' if i <= 2 else 'remote') for i in range(1, 11)]
    q = ' | '.join(bus.check({'modules': many, 'extender': EXT}, FULL)['questions'])
    assert '8 remote modules exceed the 7 the TM3XREC1 description allows' in q


def test_me_create_inputs_put_the_extender_between_the_segments_and_keep_module_names():
    mods = [_mod(i, 'TM3DI16', [{'channel': 'I0', 'tag': f'S{i}', 'evidence': 'p'}]) for i in range(1, 10)]
    out = bus.me_create_inputs(bus.check({'modules': mods, 'extender': EXT}, FULL))
    roles = [m.get('role') or m.get('parent') or 'local' for m in out['modules']]
    assert roles == ['local'] * 7 + ['extender', 'receiver', 'receiver']
    ext = out['modules'][7]
    assert (ext['model'], ext['type'], ext['id'], ext['version']) == ('TM3XTRA1', '51426', '101a 0450', '1.0.1.22')
    assert ext['receiver']['id'] == '101a 0451'
    assert [r['device'] for r in out['io_map']] == [f'Module_{i}' for i in range(1, 10)]


# ----------------------------------------------------------------------------------- me_job with the fake IDE
@pytest.fixture()
def ide(monkeypatch):
    fake = importlib.import_module('fake_machine_expert')
    job = importlib.import_module('me_job')
    for name in ('projects', 'system', 'device_repository'):
        if hasattr(fake, name):
            monkeypatch.setattr(job, name, getattr(fake, name), raising=False)
    return fake, job


def _project(fake, tmp_path):
    p = fake.Project(str(tmp_path / 'x.project'))
    p.add('TM241CE40R', 4096, '101a 0711', '5.0.8.2')
    return p


def _modules(n_local, n_remote):
    di = {'model': 'TM3DI32K', 'type': '51403', 'id': '101a 0403', 'version': '1.0.2.2'}
    ext = {'model': 'TM3XTRA1', 'type': '51426', 'id': '101a 0450', 'version': '1.0.1.22', 'role': 'extender',
           'receiver': {'model': 'TM3XREC1', 'type': '51427', 'id': '101a 0451', 'version': '1.0.1.22'}}
    return [dict(di) for _ in range(n_local)] + [ext] + [dict(di, parent='receiver') for _ in range(n_remote)]


def _tree(obj):
    return {o.get_name(): _tree(o) for o in obj.get_children(False)}


def test_job_puts_the_transmitter_on_io_bus_and_remote_modules_on_the_fixed_receiver(ide, tmp_path):
    fake, job = ide
    p = _project(fake, tmp_path)
    said = job.add_modules(p, _modules(7, 2))
    ctrl = job.find_device(p)
    io = next(o for o in ctrl.get_children(False) if o.get_name() == 'IO_Bus')
    tree = _tree(io)
    assert list(tree) == [f'Module_{i}' for i in range(1, 8)] + ['TM3XTRA1']
    assert tree['TM3XTRA1'] == {'TM3XREC1_fixed': {'Module_8': {}, 'Module_9': {}}}
    assert said[7] == 'TM3XTRA1 (TM3XTRA1 + TM3XREC1)' and said[-1] == 'Module_9 (TM3DI32K, за удлинителем)'


def test_job_fails_closed_when_the_receiver_does_not_appear(ide, tmp_path, monkeypatch):
    fake, job = ide
    monkeypatch.setenv('FAKE_ME_EXT', 'nofixed')
    with pytest.raises(job.JobError, match='не создал приёмник TM3XREC1'):
        job.add_modules(_project(fake, tmp_path), _modules(1, 1))


def test_job_refuses_a_remote_module_without_an_extender_before_it(ide, tmp_path):
    fake, job = ide
    mods = [m for m in _modules(1, 1) if m.get('role') != 'extender']
    with pytest.raises(job.JobError, match='за удлинителем'):
        job.add_modules(_project(fake, tmp_path), mods)


def test_job_reports_an_overfull_receiver_with_the_module_named(ide, tmp_path):
    fake, job = ide
    with pytest.raises(job.JobError, match='Module_9 .*приёмник'):
        job.add_modules(_project(fake, tmp_path), _modules(1, 8))


def test_local_only_lists_stay_as_they_were(ide, tmp_path):
    fake, job = ide
    mods = [m for m in _modules(2, 0) if m.get('role') != 'extender']
    assert job.add_modules(_project(fake, tmp_path), mods) == ['Module_1 (TM3DI32K)', 'Module_2 (TM3DI32K)']
