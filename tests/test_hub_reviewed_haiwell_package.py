"""Exercise actual Hub ZIPs, not source-tree imports or vendor compilation."""
import io
import json
import shlex
import shutil
import subprocess
import sys
from zipfile import ZipFile

import pytest

from app.net import hub, hub_bundles


RUNTIME = (
    'gpcprog.py', 'gpchw.py', 'gpcops.py', 'gpc.py', 'gpcaddress.py',
    'templates/empty_ac10s0r.gpc', 'templates/cpu_s1.json',
)
VERSIONS = {'plc-kit': ('2.23.4', '2.23.5'), 'haiwell-happy': ('1.11.0', '1.12.0')}


@pytest.fixture
def seeds(tmp_path, monkeypatch):
    root = tmp_path / 'seed'
    for name in (*VERSIONS, 'plc-mechanisms'):
        shutil.copytree(hub_bundles.ROOT / name, root / name,
                        ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
    monkeypatch.setattr(hub_bundles, 'ROOT', root)
    return root


@pytest.mark.parametrize('dependency', RUNTIME)
def test_packager_rejects_missing_haiwell_runtime(seeds, dependency):
    (seeds / 'haiwell-happy' / dependency).unlink()
    for name in VERSIONS:
        with pytest.raises(hub.HubError) as error:
            hub_bundles.package(name)
        assert dependency in str(error.value)


@pytest.mark.parametrize('dependency', ('plcreviewedhaiwell.py', 'plccontractgen.py'))
def test_packager_rejects_missing_reviewed_adapter(seeds, dependency):
    (seeds / 'plc-kit' / dependency).unlink()
    with pytest.raises(hub.HubError) as error:
        hub_bundles.package('plc-kit')
    assert dependency in str(error.value)


def test_legacy_standalone_seeds_do_not_require_reviewed_runtime(seeds):
    legacy = {'plc-kit': '2.22.0', 'haiwell-happy': '1.11.0'}
    for name, (_, current) in VERSIONS.items():
        manifest = seeds / name / 'TOOL.md'
        manifest.write_bytes(manifest.read_bytes().replace(
            f'version: {current}'.encode(), f'version: {legacy[name]}'.encode(), 1))
    (seeds / 'plc-kit' / 'plcreviewedhaiwell.py').unlink()
    (seeds / 'haiwell-happy' / 'gpcaddress.py').unlink()
    assert hub_bundles.package('haiwell-happy')['version'] == '1.11.0'
    shutil.rmtree(seeds / 'haiwell-happy')
    assert hub_bundles.package('plc-kit')['version'] == '2.22.0'


_RENDER = '''
import json
from pathlib import Path
import sys

root = Path.cwd()
sys.path.insert(0, str(root / 'plc-kit'))
import plcreviewedhaiwell as reviewed
assert Path(reviewed.__file__).parent == root / 'plc-kit'
payload = json.load(sys.stdin)
payload['config']['scratch_bits'] = [f'M{100 + i}' for i in range(reviewed.SCRATCH_BITS_PER_INSTANCE)]
try:
    files = reviewed.render(payload['project'], native_config=payload['config'])
except reviewed.HaiwellQualificationError as exc:
    assert sys.argv[1:] == ['missing'], str(exc)
    assert 'Native Haiwell GPC tooling is unavailable' in str(exc), str(exc)
else:
    assert not sys.argv[1:], 'Missing native dependency still produced artifacts'
    assert set(files) == {'Cabinet/Main.gpc', 'Cabinet/draft.json', 'Cabinet/project.json'}
    draft = json.loads(files['Cabinet/draft.json'])
    assert draft['compiled'] is draft['engineering_qualified'] is draft['deployment_approved'] is False
    assert draft['instances'][0]['timing']['kind'] == 'untimed_scan'
    assert draft['instances'][0]['timing']['schedule_programmed'] is False
    validator = sys.modules['_sysai_contractgen_executable_contracts']
    assert Path(validator.__file__).parent == root / 'plc-kit' / '_contract_runtime'
    assert Path(reviewed._gpcaddress().__file__).parent == root / 'haiwell-happy'
    native = reviewed._gpcprog()
    assert Path(native.__file__).parent == root / 'haiwell-happy'
    decoded = native.read(files['Cabinet/Main.gpc'])
    assert decoded['complete'] and decoded['project'] == 'Cabinet'
    assert [row['name'] for row in decoded['modules']] == ['AC10S0R']
    main, = decoded['blocks']
    assert main['language'] == 'LD' and main['name'] == 'Main'
    assert main['networks'][0] == ['LDI X3', 'LD X4', 'ORB', 'OUT M100']
'''


_TIMER = '''
import json
from pathlib import Path
import sys

root = Path.cwd()
sys.path.insert(0, str(root / 'plc-kit'))
import plcreviewedhaiwell as reviewed
assert Path(reviewed.__file__).parent == root / 'plc-kit'
payload = json.load(sys.stdin)
project, config = payload['project'], payload['config']
config['scratch_bits'] = [f'M{100 + i}' for i in range(reviewed.SCRATCH_BITS_PER_INSTANCE)]
policy = project['controllers'][0]['tasks'][0]['instances'][0]['contract']['policy']
policy['start_delay_ms'] = 32767
try:
    reviewed.render(project, native_config=config)
except reviewed.HaiwellQualificationError as exc:
    assert 'start delay needs current-scan elapsed time' in str(exc), str(exc)
else:
    raise AssertionError('Public renderer accepted a timed policy')

binding = dict(schema='haiwell-offline-start-delay-v1', elapsed_ms_input='V10', elapsed_ms_snapshot='V11',
               instances={'Belt': dict(eligible_bit='M150', remaining_ms_word='V12')})
files = reviewed._render_offline_start_delay(project, native_config=config, offline_timing=binding)
assert set(files) == {'offline-start-delay.gpc', 'offline-start-delay.json'}
meta = json.loads(files['offline-start-delay.json'])
assert meta['status'] == 'offline_proof'
assert meta['compiled'] is meta['engineering_qualified'] is meta['deployment_approved'] is False
assert meta['native_clock_qualified'] is False
assert meta['elapsed_ms_range'] == [1, 32767]
assert meta['requires_coherent_injected_elapsed'] is True
assert meta['offline_timing'] == binding
native = reviewed._gpcprog()
assert Path(native.__file__).parent == Path(reviewed._gpcaddress().__file__).parent == root / 'haiwell-happy'
reopened = native.read(files['offline-start-delay.gpc'])
assert reopened['complete'] and reopened['project'] == 'Cabinet'
main, = reopened['blocks']
assert main['language'] == 'LD'
assert main['networks'][0] == ['LD SM0', 'MOV V10, V11']
assert any('SUB V12, V11, V12' in rung for rung in main['networks'])
policy['start_delay_ms'] = 32768
try:
    reviewed._render_offline_start_delay(project, native_config=config, offline_timing=binding)
except reviewed.HaiwellQualificationError as exc:
    assert 'signed word limit 32767 ms' in str(exc), str(exc)
else:
    raise AssertionError('Private offline renderer accepted a delay outside the signed-word limit')
'''


_FEEDBACK = '''
import json
from pathlib import Path
import sys

root = Path.cwd()
sys.path.insert(0, str(root / 'plc-kit'))
import plcreviewedhaiwell as reviewed
assert Path(reviewed.__file__).parent == root / 'plc-kit'
payload = json.load(sys.stdin)
project, config = payload['project'], payload['config']
config['scratch_bits'] = [f'M{100 + i}' for i in range(reviewed.SCRATCH_BITS_PER_INSTANCE)]
instance = project['controllers'][0]['tasks'][0]['instances'][0]
instance['contract']['profile'] = 'single_drive_feedback'
instance['contract']['policy']['feedback_timeout_ms'] = 20
instance['inputs']['Feedback'] = 'BeltFeedback'
config['addresses']['BeltFeedback'] = 'M3'
try:
    reviewed.render(project, native_config=config)
except reviewed.HaiwellQualificationError as exc:
    assert 'feedback timeout needs current-scan elapsed time' in str(exc), str(exc)
else:
    raise AssertionError('Public renderer accepted a feedback policy')

binding = dict(schema='sysai.haiwell.offline-feedback.v1', elapsed_ms_input='V10',
               elapsed_ms_snapshot='V11',
               instances={'Belt': dict(monitor_bit='M150', feedback_remaining_ms_word='V12')})
try:
    reviewed._render_offline_start_delay(project, native_config=config, offline_timing={
        **binding, 'schema': 'haiwell-offline-start-delay-v1',
        'instances': {'Belt': dict(eligible_bit='M150', remaining_ms_word='V12')},
    })
except reviewed.HaiwellQualificationError as exc:
    assert 'feedback timeout needs current-scan elapsed time' in str(exc), str(exc)
else:
    raise AssertionError('Private start-delay renderer accepted feedback')

files = reviewed._render_offline_feedback(project, native_config=config, offline_timing=binding)
# Neither name can be picked up as a managed project or an ordinary program draft.
assert set(files) == {'offline-feedback.gpc', 'offline-feedback.json'}
meta = json.loads(files['offline-feedback.json'])
assert meta['status'] == 'offline_proof'
assert meta['compiled'] is meta['engineering_qualified'] is meta['deployment_approved'] is False
assert meta['native_clock_qualified'] is False
assert meta['offline_timing'] == binding
assert meta['elapsed_ms_range'] == [1, 32767]
assert meta['requires_coherent_injected_elapsed'] is True
audit, = meta['instances']
assert audit['timing']['kind'] == 'offline_injected_feedback'
assert audit['timing']['feedback_timeout_ms'] == 20
assert audit['timing']['schedule_programmed'] is False
native = reviewed._gpcprog()
assert Path(native.__file__).parent == Path(reviewed._gpcaddress().__file__).parent == root / 'haiwell-happy'
reopened = native.read(files['offline-feedback.gpc'])
assert reopened['complete'] and reopened['project'] == 'Cabinet'
assert [row['name'] for row in reopened['modules']] == ['AC10S0R']
main, = reopened['blocks']
assert main['language'] == 'LD' and main['name'] == 'Main'
assert main['networks'][0] == ['LD SM0', 'MOV V10, V11']
assert any('SUB V12, V11, V12' in rung for rung in main['networks'])
assert any('ANDI M3' in rung for rung in main['networks'])
'''


_PUBLIC_RETENTION_BOUNDARY = '''
import json
from pathlib import Path
import sys

root = Path.cwd()
sys.path.insert(0, str(root / 'plc-kit'))
import plcreviewedhaiwell as reviewed
assert Path(reviewed.__file__).parent == root / 'plc-kit'
payload = json.load(sys.stdin)
project, config = payload['project'], payload['config']
config['scratch_bits'] = [f'M{100 + i}' for i in range(reviewed.SCRATCH_BITS_PER_INSTANCE)]
policy = project['controllers'][0]['tasks'][0]['instances'][0]['contract']['policy']
for warm, cold in [('retain', 'clear'), ('clear', 'retain'), ('retain', 'retain')]:
    policy.update(warm_fault=warm, cold_fault=cold)
    try:
        reviewed.render(project, native_config=config)
    except reviewed.HaiwellQualificationError as exc:
        assert 'retained fault storage' in str(exc), str(exc)
    else:
        raise AssertionError(f'Public renderer accepted warm={warm} cold={cold}')
'''


_RETENTION = '''
import json
from pathlib import Path
import sys

root = Path.cwd()
sys.path.insert(0, str(root / 'plc-kit'))
import plcreviewedhaiwell as reviewed
assert Path(reviewed.__file__).parent == root / 'plc-kit'
payload = json.load(sys.stdin)
project, config = payload['project'], payload['config']
config['scratch_bits'] = [f'M{100 + i}' for i in range(reviewed.SCRATCH_BITS_PER_INSTANCE)]
instance = project['controllers'][0]['tasks'][0]['instances'][0]
policy = instance['contract']['policy']
policy.update(warm_fault='retain', cold_fault='clear')
binding = dict(schema='sysai.haiwell.offline-retention.v1', instances={'Belt': dict(
    retained_fault_input='V20', retained_fault_snapshot='V21', fault_state_bit='M151',
    restore_pending_bit='M153',
)})
timing = dict(schema='haiwell-offline-start-delay-v1', elapsed_ms_input='V10',
              elapsed_ms_snapshot='V11',
              instances={'Belt': dict(eligible_bit='M150', remaining_ms_word='V12')})
files = reviewed._render_offline_retention(project, native_config=config, offline_retention=binding)
policy['start_delay_ms'] = 7
try:
    reviewed._render_offline_start_delay(project, native_config=config, offline_timing=timing)
except reviewed.HaiwellQualificationError as exc:
    assert 'retained fault storage' in str(exc), str(exc)
else:
    raise AssertionError('Older private start-delay renderer accepted a retained fault policy')
timed_files = reviewed._render_offline_retention(project, native_config=config,
                                                offline_retention=binding, offline_timing=timing)
instance['contract']['profile'] = 'single_drive_feedback'
policy['feedback_timeout_ms'] = 11
instance['inputs']['Feedback'] = 'BeltFeedback'
config['addresses']['BeltFeedback'] = 'M3'
feedback = dict(schema='sysai.haiwell.offline-feedback.v1', elapsed_ms_input='V10',
                elapsed_ms_snapshot='V11', instances={'Belt': dict(
                    eligible_bit='M150', remaining_ms_word='V12', monitor_bit='M152',
                    feedback_remaining_ms_word='V13',
                )})
try:
    reviewed._render_offline_feedback(project, native_config=config, offline_timing=feedback)
except reviewed.HaiwellQualificationError as exc:
    assert 'retained fault storage' in str(exc), str(exc)
else:
    raise AssertionError('Older private feedback renderer accepted a retained fault policy')
feedback_files = reviewed._render_offline_retention(project, native_config=config,
                                                   offline_retention=binding, offline_timing=feedback)

native = reviewed._gpcprog()
assert Path(native.__file__).parent == Path(reviewed._gpcaddress().__file__).parent == root / 'haiwell-happy'
validator = sys.modules['_sysai_contractgen_executable_contracts']
assert Path(validator.__file__).parent == root / 'plc-kit' / '_contract_runtime'
for outputs, offline_timing in [(files, None), (timed_files, timing), (feedback_files, feedback)]:
    assert set(outputs) == {'offline-retention.gpc', 'offline-retention.json'}
    meta = json.loads(outputs['offline-retention.json'])
    assert meta['status'] == 'offline_proof'
    assert meta['compiled'] is meta['engineering_qualified'] is meta['deployment_approved'] is False
    assert meta['native_clock_qualified'] is meta['native_retention_qualified'] is False
    assert meta['offline_retention'] == binding
    assert meta['retained_fault_word_range'] == [0, 1]
    assert meta['requires_coherent_restart_image'] is True
    assert meta['restart_input']['vendor_detection'] is False
    assert meta['valid_looking_stale_snapshot_detectable'] is False
    assert meta.get('offline_timing') == offline_timing
    reopened = native.read(outputs['offline-retention.gpc'])
    assert reopened['complete'] and reopened['project'] == 'Cabinet'
    assert [row['name'] for row in reopened['modules']] == ['AC10S0R']
    main, = reopened['blocks']
    assert main['language'] == 'LD' and main['name'] == 'Main'
    networks = main['networks']
    snapshot_rung = ['LD= V1, K1', 'OR= V1, K2', 'LD= V0, K0', 'OR= V0, K1',
                     'OR= V0, K2', 'ANDB', 'MOV V20, V21']
    if offline_timing is None:
        assert networks[0] == snapshot_rung
    else:
        assert meta['elapsed_ms_range'] == [1, 32767]
        assert meta['requires_coherent_injected_elapsed'] is True
        assert networks[:2] == [['LD SM0', 'MOV V10, V11'], snapshot_rung]
        assert any('SUB V12, V11, V12' in rung for rung in networks)
    assert any('OUT M151' in rung for rung in networks)
    assert any('OUT M153' in rung for rung in networks)
    assert any('LD= V21, K0' in rung and 'OR= V21, K1' in rung for rung in networks)
    if offline_timing == feedback:
        assert any('SUB V13, V11, V13' in rung for rung in networks)
'''


_DEPENDENCY = """
import json
from pathlib import Path
import sys

root = Path.cwd()
sys.path.insert(0, str(root / 'plc-kit'))
import plcreviewedhaiwell as reviewed

assert Path(reviewed.__file__).parent == root / 'plc-kit'
payload = json.load(sys.stdin)
project, config = payload['project'], payload['config']
config['scratch_bits'] = [f'M{100 + i}' for i in range(2 * reviewed.SCRATCH_BITS_PER_INSTANCE)]
timing = dict(schema='sysai.haiwell.offline-feedback.v1', elapsed_ms_input='V10',
              elapsed_ms_snapshot='V11',
              instances={'Belt': dict(monitor_bit='M150', feedback_remaining_ms_word='V12')})
files = reviewed._render_offline_running_permits(
    project, native_config=config, offline_timing=timing,
    dependencies=[dict(consumer='Feeder', producer='Belt', permit='enable', relationship='confirmed-running')],
    reviewed_running_permits=[('Feeder', 'Belt', 'enable')], feedback_sample_bits={'Belt': 'M40'},
)
# No managed project or ordinary draft is produced by the private helper.
assert set(files) == {'offline-running-permit.gpc', 'offline-running-permit.json'}
meta = json.loads(files['offline-running-permit.json'])
assert meta['schema'] == 'sysai.haiwell.offline-running-permit.v1'
assert meta['status'] == 'offline_proof'
for key in ('compiled', 'engineering_qualified', 'deployment_approved', 'native_feedback_qualified',
            'native_clock_qualified', 'native_retention_qualified'):
    assert meta[key] is False, key
assert meta['dependency_adapter'] == 'running_permit_v1'
assert meta['execution_order'] == ['Belt', 'Feeder']
assert meta['reviewed_running_permits'] == [['Feeder', 'Belt', 'enable']]
assert meta['feedback_sample_bits'] == {'Belt': 'M40'}
assert meta['requires_coherent_input_image'] is meta['requires_coherent_injected_elapsed'] is True
assert meta['offline_timing'] == timing
native = reviewed._gpcprog()
assert Path(native.__file__).parent == Path(reviewed._gpcaddress().__file__).parent == root / 'haiwell-happy'
reopened = native.read(files['offline-running-permit.gpc'])
assert reopened['complete'] and reopened['project'] == 'Cabinet'
assert [row['name'] for row in reopened['modules']] == ['AC10S0R']
main, = reopened['blocks']
assert main['language'] == 'LD' and main['name'] == 'Main'
networks = main['networks']
sample = networks.index(['LDI M3', 'OUT M40'])
assert [line for rung in networks for line in rung if 'M3' in line.split()] == ['LDI M3']
producer = next(i for i, rung in enumerate(networks) if 'OUT Y0' in rung)
permit = networks.index(['LD M25', 'LD Y0', 'LD M40', 'ANDB', 'ANDB', 'OUT M112'])
consumer = next(i for i, rung in enumerate(networks) if 'OUT M27' in rung)
assert sample < producer < permit < consumer
assert any('ANDI M40' in rung for rung in networks)  # Producer feedback monitor uses the same sample.
"""


_PUBLIC_DEPENDENCY_BOUNDARY = """
import json
from pathlib import Path
import sys
from unittest.mock import patch

root = Path.cwd()
sys.path.insert(0, str(root / 'plc-kit'))
import plcreviewedgen as route
import plcreviewedhaiwell as reviewed

assert Path(route.__file__).parent == root / 'plc-kit'
plan = dict(controllers=['Cabinet'], dependencies=[dict(source='Belt', target='Feeder')],
            links=[], resources=[])
targets = [dict(controller='Cabinet', environment='Haiwell Happy', language='LD')]
with (patch.object(route, '_haiwell_config_pin', return_value=None),
      patch.object(route.mechanisms, '_api', side_effect=AssertionError('Public path requested execution'))):
    try:
        route.prepare(plan, targets, {})
    except route.gen.DraftError as exc:
        assert 'Reviewed Haiwell LD does not execute dependencies' in str(exc), str(exc)
    else:
        raise AssertionError('Installed public Haiwell route accepted a dependency')

payload = json.load(sys.stdin)
try:
    reviewed.render(payload['project'], reviewed_running_permits=[('Feeder', 'Belt', 'enable')],
                    native_config=payload['config'])
except reviewed.HaiwellQualificationError as exc:
    assert 'running permits require a qualified feedback producer' in str(exc), str(exc)
else:
    raise AssertionError('Installed public Haiwell renderer accepted a reviewed running permit')
"""


def _untimed_instance(name):
    contract = dict(
        schema_version='1.0.0', contract_id=name, revision=1, family='conveyor', profile='single_drive',
        origin=dict(kind='specified_policy', style=None, evidence=[], gaps=[]),
        signals=dict(stops=['local', 'remote'], permits=['enable'], faults=['trip']),
        policy=dict(authority='selected_start_all_stop', startup='fresh_edge_after_ready',
                    stop='immediate', fault='latch_until_reset', reset='clear_only_when_inactive',
                    permit_loss='drop_and_require_fresh_edge', mode_change='drop_and_require_fresh_edge',
                    warm_fault='clear', cold_fault='clear', run_retention='never', start_delay_ms=0,
                    feedback_timeout_ms=None),
    )
    return dict(
        name=name, fb_type=f'FB_{name}', contract=contract,
        inputs=dict(Mode='OperatingMode', Restart='RestartImage', ManualStart=f'{name}Manual',
                    AutoStart=f'{name}Auto', Reset=f'{name}Reset', permits=dict(enable=f'{name}Enable'),
                    stops=dict(local=dict(symbol=f'{name}Local', invert=True), remote=f'{name}Remote'),
                    faults=dict(trip=f'{name}Trip')),
        results=dict(DriveCommand=f'{name}Drive', FaultLatched=f'{name}Alarm'),
    )


def _clear_untimed_payload():
    instance = _untimed_instance('Belt')
    task = dict(name='MAST', program='Main', period_ms=10, priority=15, instances=[instance])
    project = dict(controllers=[dict(id='Cabinet', target='Haiwell Happy', language='LD', tasks=[task])])
    config = dict(cpu='AC10S0R', modules=[],
                  addresses=dict(OperatingMode='V0', RestartImage='V1', BeltManual='X0', BeltAuto='X1',
                                 BeltReset='X2', BeltLocal='X3', BeltRemote='X4', BeltEnable='M1',
                                 BeltTrip='X5', BeltDrive='Y0', BeltAlarm='M2'))
    return json.dumps(dict(project=project, config=config))


def _dependency_payload():
    payload = json.loads(_clear_untimed_payload())
    task = payload['project']['controllers'][0]['tasks'][0]
    config = payload['config']
    producer, = task['instances']
    # Use a separate physical enable for the consumer and an active-low
    # producer feedback point so readback proves normalization and conjunction.
    consumer = _untimed_instance('Feeder')
    config['addresses'].update({
        f'Feeder{suffix}': f'M{address}'
        for address, suffix in enumerate(
            ('Manual', 'Auto', 'Reset', 'Local', 'Remote', 'Enable', 'Trip', 'Drive', 'Alarm'), 20)
    })
    producer['contract']['profile'] = 'single_drive_feedback'
    producer['contract']['policy']['feedback_timeout_ms'] = 20
    producer['inputs']['Feedback'] = dict(symbol='BeltFeedback', invert=True)
    config['addresses']['BeltFeedback'] = 'M3'
    task['instances'][:] = [consumer, producer]  # Intentionally reverse execution order.
    return json.dumps(payload)


def test_installed_reviewed_haiwell_zip_pair(tmp_path, seeds):
    # The validator is public runtime; the operator's implementation registry is not.
    (seeds / 'plc-mechanisms' / 'implementation-registry.json').write_text('private test sentinel')
    installed = tmp_path / 'installed'
    for name, (old, version) in VERSIONS.items():
        item = hub_bundles.package(name)
        assert item['version'] == version
        known = {'current': old, 'versions': {old: 'published'}}
        assert hub_bundles.state_of(version, known)['state'] == 'update'
        folder = installed / name
        with ZipFile(io.BytesIO(item['blob'])) as archive:
            names = set(archive.namelist())
            assert not any('registry' in path for path in names)
            if name == 'plc-kit':
                assert not names.intersection(RUNTIME)
                assert {path for path in names if path.startswith('_contract_runtime/')} == {
                    '_contract_runtime/executable_contracts.py',
                    '_contract_runtime/executable-contracts.schema.json',
                }
            archive.extractall(folder)
        request = dict(jsonrpc='2.0', id=1, method='initialize', params={'protocolVersion': '2025-06-18'})
        meta, _ = hub.parse_skill_md((folder / 'TOOL.md').read_text(encoding='utf-8'))
        _, *args = shlex.split(hub.tool_spec(meta)['run'])
        list_tools = dict(jsonrpc='2.0', id=2, method='tools/list')
        proc = subprocess.run([sys.executable, '-E', *args], cwd=folder, timeout=15,
                              input=''.join(json.dumps(msg) + '\n' for msg in (request, list_tools)),
                              text=True, capture_output=True)
        assert proc.returncode == 0, proc.stderr
        initialize, listing = map(json.loads, proc.stdout.splitlines())
        info = initialize['result']['serverInfo']
        tools = {tool['name'] for tool in listing['result']['tools']}
        assert tools
        private_markers = ('offline', 'feedback', 'retain', 'retention', 'dependency', 'running_permit')
        assert not any(any(part in tool.lower() for part in private_markers) for tool in tools)
        assert (info['name'], info['version']) == (name, version)

    payload = _clear_untimed_payload()

    def render(script, *args, render_payload=payload):
        proc = subprocess.run([sys.executable, '-I', '-c', script, *args], cwd=installed,
                              text=True, input=render_payload, capture_output=True, timeout=15)
        assert proc.returncode == 0, proc.stderr

    render(_RENDER)
    render(_TIMER)
    render(_FEEDBACK)
    render(_PUBLIC_RETENTION_BOUNDARY)
    render(_RETENTION)
    render(_PUBLIC_DEPENDENCY_BOUNDARY, render_payload=_dependency_payload())
    render(_DEPENDENCY, render_payload=_dependency_payload())
    (installed / 'haiwell-happy' / 'gpcaddress.py').unlink()
    render(_RENDER, 'missing')


_LOADER = """
from pathlib import Path
import sys

root = Path.cwd()
sys.path.insert(0, str(root / 'plc-kit'))
import plccontractgen as gen
name = '_sysai_contractgen_executable_contracts'
if sys.argv[1] == 'corrupt':
    try:
        gen._validator()
    except gen.DraftError as exc:
        assert 'Executable contract validator is unavailable' in str(exc)
        assert name not in sys.modules
    else:
        raise AssertionError('Corrupt source validator was masked by packaged fallback')
else:
    assert gen._validator()() == sys.argv[1]
"""


def test_validator_uses_source_first_and_never_masks_a_corrupt_candidate(tmp_path):
    local = tmp_path / 'plc-kit'
    packaged = local / '_contract_runtime'
    packaged.mkdir(parents=True)
    shutil.copyfile(hub_bundles.ROOT / 'plc-kit' / 'plccontractgen.py', local / 'plccontractgen.py')
    filename = 'executable_contracts.py'
    (packaged / filename).write_text('def validate_contract(): return "packaged"\n')
    source = tmp_path / 'plc-mechanisms' / filename
    source.parent.mkdir()

    def load(expected):
        proc = subprocess.run([sys.executable, '-I', '-B', '-c', _LOADER, expected], cwd=tmp_path,
                              text=True, capture_output=True, timeout=10)
        assert proc.returncode == 0, proc.stderr

    load('packaged')
    source.write_text('def validate_contract(): return "source"\n')
    load('source')
    source.write_text('def invalid syntax\n')
    load('corrupt')
    source.write_text('def validate_contract(): return "source"\nraise RuntimeError("bad runtime")\n')
    load('corrupt')
