"""Native file readback and offline IL semantics, not vendor execution."""
from itertools import product
from random import Random

import pytest

from test_haiwell_gpc_format import gpcprog
from test_hub_seed_plc_contract_gen import _controller, _instance
import plccontractgen as gen
import plcreviewedhaiwell as hh


PINS = dict(Mode='V0', Restart='V1', ManualStart='M0', AutoStart='M1', Reset='M2',
            StopAsserted='M3', Permitted='M4', PhysicalFault='M5', FaultLatched='M6', DriveCommand='M7')
SCRATCH = tuple(f'M{i}' for i in range(8, 16))


def _instance_clear():
    inst = _instance('Belt')
    inst['contract']['policy'].update(start_delay_ms=0, warm_fault='clear')
    return inst


def test_policy_and_target_fail_closed():
    inst = _instance_clear()
    hh.validate_policy(inst['contract'])
    for change, text in [({'start_delay_ms': 10}, 'current-scan elapsed time'),
                         ({'warm_fault': 'retain'}, 'retained fault'),
                         ({'cold_fault': 'retain'}, 'retained fault')]:
        contract = inst['contract'] | {'policy': inst['contract']['policy'] | change}
        with pytest.raises(hh.HaiwellQualificationError, match=text):
            hh.validate_policy(contract)
    with pytest.raises(hh.HaiwellQualificationError, match='feedback timeout'):
        hh.validate_policy(_instance('Lift', True)['contract'])
    ctl = _controller('Cabinet', inst)
    with pytest.raises(gen.DraftError, match='exact Haiwell Happy LD'):
        hh.render({'controllers': [ctl]})
    ctl.update(target='Haiwell Happy', language='LD')
    with pytest.raises(hh.HaiwellQualificationError, match='exact native binding'):
        hh.render({'controllers': [ctl]})
    with pytest.raises(hh.HaiwellQualificationError, match='qualified feedback producer'):
        hh.render({'controllers': [ctl]}, reviewed_running_permits=[('Belt', 'Lift', 'enable')])


def _offline_scan(networks, memory, outputs=(PINS['DriveCommand'], PINS['FaultLatched'])):
    """Only the precise contact, branch and coil subset emitted by the proof."""
    for network in networks:
        stack = []
        for line in network:
            op, *args = line.replace(',', '').split()
            if op in ('ANDB', 'ORB'):
                branch, main = stack.pop(), stack.pop()
                stack.append((main and branch) if op == 'ANDB' else (main or branch))
            elif op == 'OUT':
                assert len(stack) == 1
                memory[args[0]] = stack.pop()
            else:
                if op.endswith(('<>', '=')):
                    prefix = op.rstrip('<>=')
                    addr, constant = args
                    assert constant.startswith('K')
                    val = (memory[addr] == int(constant[1:])) ^ op.endswith('<>')
                else:
                    prefix = op.rstrip('I')
                    val = bool(memory[args[0]]) ^ op.endswith('I')
                if prefix == 'LD':
                    stack.append(val)
                elif prefix == 'AND':
                    stack[-1] = stack[-1] and val
                elif prefix == 'OR':
                    stack[-1] = stack[-1] or val
                else:
                    raise AssertionError(line)
        assert not stack
    return tuple(memory[addr] for addr in outputs)


def _scan(*, restart='none', mode='manual', manual=False, auto=False, reset=False,
          stop=False, permit=True, fault=False, duration_ms=10):
    return dict(duration_ms=duration_ms, mode=mode, restart=restart, manual_start=manual,
                auto_start=auto, reset=reset, stops=dict(local=stop, remote=False),
                permits=dict(enable=permit), faults=dict(trip=fault), feedback=None)


def _apply(networks, memory, scan):
    values = dict(Mode={'off': 0, 'manual': 1, 'auto': 2}[scan['mode']],
                  Restart={'none': 0, 'warm': 1, 'cold': 2}[scan['restart']],
                  ManualStart=scan['manual_start'], AutoStart=scan['auto_start'], Reset=scan['reset'],
                  StopAsserted=any(scan['stops'].values()), Permitted=all(scan['permits'].values()),
                  PhysicalFault=any(scan['faults'].values()))
    memory.setdefault('SM2', False)
    memory.update({PINS[key]: val for key, val in values.items()})
    return _offline_scan(networks, memory)


def test_native_clear_untimed_proof_roundtrip(tmp_path):
    networks = hh._clear_untimed_networks(PINS, SCRATCH)
    path = tmp_path / 'offline-proof.gpc'
    path.write_bytes(gpcprog.build(networks, project='Offline proof only'))
    readback = gpcprog.read(path)
    assert readback['complete'], readback
    assert len(readback['blocks']) == 1
    assert readback['blocks'][0]['language'] == 'LD'
    actual = readback['blocks'][0]['networks']
    assert actual == networks

    # Repeated starts, reset/physical-fault priority, same-scan permit/stop drop,
    # restart with both starts held, rearm, and arbitrary positive durations.
    scans = [_scan(restart='cold'), _scan(manual=True), _scan(), _scan(permit=False),
             _scan(manual=True), _scan(), _scan(manual=True), _scan(stop=True),
             _scan(manual=True), _scan(fault=True, reset=True), _scan(reset=True),
             _scan(), _scan(reset=True), _scan(mode='auto', auto=True, restart='warm'),
             _scan(mode='auto', auto=True), _scan(mode='auto'), _scan(mode='auto', auto=True)]
    rng = Random(63)
    scans.extend(_scan(mode=rng.choice(['off', 'manual', 'auto']),
                       restart=rng.choice(['none'] * 12 + ['warm', 'cold']),
                       duration_ms=rng.randrange(1, 301),
                       **dict(zip(('manual', 'auto', 'reset', 'stop', 'permit', 'fault'),
                                  (bool(rng.getrandbits(1)) for _ in range(6))))) for _ in range(750))
    result = gen._validator().__globals__['run_trace'](_instance_clear()['contract'], scans)
    assert result['scan_errors'] == []
    expected = [(r['outputs']['drive_command'], r['outputs']['fault_latched']) for r in result['frames']]
    addresses = SCRATCH + (PINS['DriveCommand'], PINS['FaultLatched'])
    for bits in product((False, True), repeat=len(addresses)):
        memory = dict(zip(addresses, bits))
        assert [_apply(actual, memory, scan) for scan in scans[:17]] == expected[:17]
        # Both restart kinds overwrite prior phase, edge and readiness, all
        # independent of arbitrary pre-restart state and active fault input.
        for restart, fault in product(('warm', 'cold'), (False, True)):
            memory = dict(zip(addresses, bits))
            assert _apply(actual, memory, _scan(restart=restart, fault=fault)) == (False, fault)
            assert _apply(actual, memory, _scan(manual=True)) == (not fault, fault)
    memory = dict.fromkeys(addresses, True)
    assert [_apply(actual, memory, scan) for scan in scans] == expected


def _configured():
    inst = _instance_clear()
    inst['inputs']['stops']['local'] = dict(symbol='BeltLocal', invert=True)
    inst['inputs']['ManualStart'] = dict(symbol='BeltManual', invert=True)
    inst['inputs']['Reset'] = dict(symbol='BeltReset', invert=True)
    project = {'controllers': [dict(_controller('Cabinet', inst), target='Haiwell Happy', language='LD')]}
    config = dict(cpu='AC10S0R', modules=[], addresses=dict(OperatingMode='V0', RestartImage='V1',
                  BeltManual='X0', BeltAuto='X1', BeltReset='X2', BeltLocal='X3', BeltRemote='X4',
                  BeltEnable='M1', BeltTrip='X5', BeltDrive='Y0', BeltAlarm='M2'),
                  scratch_bits=[f'M{i}' for i in range(100, 111)])
    return project, config


def test_public_native_draft_roundtrip_preserves_polarity_and_policy(tmp_path):
    import json

    project, config = _configured()
    files = hh.render(project, native_config=config)
    assert files == hh.render(project, native_config=config)
    assert files.keys() == {'Cabinet/Main.gpc', 'Cabinet/project.json', 'Cabinet/draft.json'}
    root = tmp_path / 'out'
    gen._write_new(files, root)
    manifest = json.loads(files['Cabinet/draft.json'])
    assert manifest['native_config'] == config
    assert manifest['restart_input']['enter_run_guard'] == dict(
        signal='SM2', inhibits_drive_until_explicit_restart=True,
        requires_valid_mode_word=True, classifies_restart=False)
    assert manifest['compiled'] is manifest['deployment_approved'] is manifest['engineering_qualified'] is False
    assert manifest['instances'][0]['timing']['schedule_programmed'] is False
    reopened = gpcprog.read(root / 'Cabinet/Main.gpc')
    assert reopened['complete'] and [row['name'] for row in reopened['modules']] == ['AC10S0R']
    networks = reopened['blocks'][0]['networks']
    assert networks[0] == ['LDI X3', 'LD X4', 'ORB', 'OUT M100']
    assert networks[1] == ['LD M1', 'OUT M101']
    assert networks[2] == ['LD X5', 'OUT M102']
    scans = [_scan(restart='cold'), _scan(manual=True), _scan(stop=True), _scan(manual=True),
             _scan(fault=True), _scan(reset=True), _scan(), _scan(manual=True)]
    for scan in scans:
        scan['stops']['remote'] = scan['stops']['local']
    mem = dict.fromkeys(config['scratch_bits'] + ['Y0', 'M2'], True)
    actual = []
    for index, scan in enumerate(scans):
        mem.update(SM2=index == 0, V0=1, V1={'none': 0, 'warm': 1, 'cold': 2}[scan['restart']],
                   X0=not scan['manual_start'], X1=scan['auto_start'], X2=not scan['reset'],
                   X3=not scan['stops']['local'], X4=scan['stops']['remote'],
                   X5=scan['faults']['trip'], M1=scan['permits']['enable'])
        _offline_scan(networks, mem, outputs=('Y0', 'M2'))
        actual.append((mem['Y0'], mem['M2']))
    ref = gen._validator().__globals__['run_trace'](_instance_clear()['contract'], scans)
    assert ref['scan_errors'] == []
    assert actual == [(r['outputs']['drive_command'], r['outputs']['fault_latched']) for r in ref['frames']]


@pytest.mark.parametrize(('symbol', 'bad', 'reason'), [
    ('BeltDrive', 'X0', 'canonical'), ('BeltLocal', 'x3', 'canonical'),
    ('BeltLocal', 'X03', 'canonical'), ('BeltEnable', 'M100', 'overlapping'),
    ('BeltLocal', 'X99', 'configured physical channel'), ('RestartImage', 'V0', 'overlapping'),
])
def test_native_unsafe_or_invalid_binding_rejected(symbol, bad, reason):
    project, config = _configured()
    config['addresses'][symbol] = bad
    with pytest.raises(gen.DraftError, match=reason):
        hh.render(project, native_config=config)


def test_shared_binding_rules_are_enforced_for_native_render():
    project, config = _configured()
    inst = project['controllers'][0]['tasks'][0]['instances'][0]
    inst['inputs']['Restart'] = 'OperatingMode'
    with pytest.raises(gen.DraftError, match='Mode and Restart require separate symbols'):
        hh.render(project, native_config=config)


def test_native_binding_uses_written_s1_and_rejects_expansion_alignment_holes(monkeypatch):
    project, config = _configured()
    config['modules'] = ['H64XDT']
    config['addresses'].update(BeltLocal='X8', BeltDrive='Y8')
    native = hh._gpcprog()
    address_tools = hh._gpcaddress()
    actual_build_s1 = native.gpchw.build_s1
    actual_reservations = address_tools.AddressReservations
    encoded, reserved = [], []

    def build_s1(rows):
        s1 = actual_build_s1(rows)
        encoded.append(s1)
        return s1

    def reservations(native_arg, s1):
        assert native_arg is native and s1 is encoded[-1]
        reserved.append(s1)
        return actual_reservations(native_arg, s1)

    monkeypatch.setattr(native.gpchw, 'build_s1', build_s1)
    monkeypatch.setattr(address_tools, 'AddressReservations', reservations)
    files = hh.render(project, native_config=config)
    assert native.gpc.loads(files['Cabinet/Main.gpc']).section('hardware') == reserved[0]
    assert len(reserved) == 1
    for symbol, point in [('BeltLocal', 'X6'), ('BeltDrive', 'Y7')]:
        addresses = config['addresses'] | {symbol: point}
        with pytest.raises(gen.DraftError, match=f'{symbol}: {point} is not a configured physical channel'):
            hh.render(project, native_config=config | {'addresses': addresses})
    assert len(reserved) == 3
