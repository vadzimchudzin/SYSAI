"""Exercise the actual plc-kit JSON-RPC server, including a standalone Hub ZIP."""
from copy import deepcopy
import json
from pathlib import Path
import shlex
import shutil
import subprocess
import sys

import pytest

from test_hub_seed_plc_contract_gen import _controller, _instance


SEED = Path(__file__).resolve().parents[1] / 'hub' / 'seed'
VALIDATE = 'plc_contract_validate'
TRACE = 'plc_contract_trace'
DRAFT = 'plc_contract_generate_draft'


def _rpc(command, cwd, *messages):
    requests = [dict(jsonrpc='2.0', id=i, **msg) for i, msg in enumerate(messages, 1)]
    proc = subprocess.run(command, cwd=cwd, input=''.join(json.dumps(r) + '\n' for r in requests),
                          encoding='utf-8', capture_output=True, check=True, timeout=20)
    assert not proc.stderr
    responses = [json.loads(line) for line in proc.stdout.splitlines()]
    assert [r['id'] for r in responses] == list(range(1, len(requests) + 1))
    return [r['result'] for r in responses]


def _call(name, **arguments):
    return dict(method='tools/call', params=dict(name=name, arguments=arguments))


@pytest.fixture(params=['seed', 'bundle'])
def command(request, tmp_path):
    if request.param == 'seed':
        return [sys.executable, str(SEED / 'plc-kit' / 'server.py')]

    from app.net import hub, hub_bundles

    bundle = hub_bundles.package('plc-kit')
    files = hub.read_zip(bundle['blob'])
    root = SEED / 'plc-kit'
    for old in root.rglob('*'):
        rel = old.relative_to(root)
        if old.is_file() and not any(part.startswith('.') or part == '__pycache__' for part in rel.parts) and old.suffix != '.pyc':
            assert files[rel.as_posix()] == old.read_bytes()
    expected_runtime = {'_contract_runtime/executable_contracts.py', '_contract_runtime/executable-contracts.schema.json'}
    assert {name for name in files if name.startswith('_contract_runtime/')} == expected_runtime
    installed = tmp_path / 'isolated' / 'plc-kit'
    for name, data in files.items():
        path = installed / name
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_bytes(data)
    assert not (installed.parent / 'plc-mechanisms').exists()
    meta, _ = hub.parse_skill_md(files[hub.TOOL_DOC].decode('utf-8'))
    interpreter, entry = shlex.split(meta['run'])
    assert interpreter == 'python'
    return [sys.executable, str(installed / entry)]


def test_contract_review_and_scan_trace(command, tmp_path):
    contract = _instance('Belt')['contract']
    bad = {**contract, 'artifact_path': '/private/evidence.json'}
    scan = dict(duration_ms=10, restart='cold', mode='manual', manual_start=False, auto_start=False,
                reset=False, stops=dict(local=False, remote=False), permits=dict(enable=True),
                faults=dict(trip=False), feedback=None)
    idle = {**scan, 'restart': 'none'}
    start = {**idle, 'manual_start': True}
    stop = {**start, 'stops': dict(local=True, remote=False)}
    init, listed, review, invalid, trace, rejected, override = _rpc(
        command, tmp_path, dict(method='initialize'), dict(method='tools/list'),
        _call(VALIDATE, contract=contract), _call(VALIDATE, contract=bad),
        _call(TRACE, contract=contract, scans=[scan, idle, start, start, stop]),
        _call(TRACE, contract=contract, scans=[idle]),
        _call(VALIDATE, contract=contract, registry_path='/private/registry.json'))
    assert init['serverInfo']['name'] == 'plc-kit'
    tools = {item['name']: item for item in listed['tools']}
    assert 'plc_info' in tools
    assert all(tools[key]['inputSchema']['additionalProperties'] is False for key in (VALIDATE, TRACE, DRAFT))
    assert tools[VALIDATE]['inputSchema']['properties']['contract']['additionalProperties'] is False
    assert tools[DRAFT]['annotations']['readOnlyHint'] is False
    assert 'deployment approval' in tools[DRAFT]['description']
    data = review['structuredContent']
    assert data['runnable'] and data['valid'] and not data['deployment_approved']
    data = invalid['structuredContent']
    assert not data['valid'] and data['errors'][0]['path'] == '$.artifact_path'
    assert [f['outputs']['drive_command'] for f in trace['structuredContent']['frames']] == [False, False, False, True, False]
    failed = rejected['structuredContent']
    assert not failed['frames'] and failed['scan_errors'][0]['code'] == 'cold_start_required'
    assert override['isError']


def test_draft_isolated_output_without_approval_or_overwrite(command, tmp_path):
    project = dict(controllers=[_controller('CabinetA', _instance('Belt')),
                                _controller('CabinetB', _instance('Lift', True))])
    dest = tmp_path / 'draft'
    [first] = _rpc(command, tmp_path, _call(DRAFT, project=project, out_dir=str(dest)))
    data = first['structuredContent']
    assert not data['compiled'] and not data['deployment_approved']
    before = {p.relative_to(dest).as_posix(): p.read_bytes() for p in dest.rglob('*') if p.is_file()}
    assert set(data['files']) == set(before)
    for cabinet in ('CabinetA', 'CabinetB'):
        assert 'not donor replay' in before[f'{cabinet}/Programs/Main.st'].decode()
        assert not json.loads(before[f'{cabinet}/draft.json'])['compiled']

    hh = deepcopy(project)
    hh['controllers'][1]['target'] = 'Haiwell Happy'
    ld = deepcopy(project)
    ld['controllers'][1]['language'] = 'LD'
    invalid = deepcopy(project)
    invalid['controllers'][0]['tasks'][0]['instances'][0]['contract']['private_path'] = '/private/registry.json'
    rejected = _rpc(command, tmp_path, _call(DRAFT, project=project, out_dir=str(dest)),
                    _call(DRAFT, project=hh, out_dir=str(tmp_path / 'hh')),
                    _call(DRAFT, project=ld, out_dir=str(tmp_path / 'ld')),
                    _call(DRAFT, project=invalid, out_dir=str(tmp_path / 'invalid')),
                    _call(DRAFT, project=project, out_dir='relative'))
    assert all(r['isError'] for r in rejected)
    for result, message in zip(rejected, ('already exists', 'does not support ST', 'LD draft serialization',
                                          'private_path', 'absolute path')):
        assert message in result['content'][0]['text']
    assert all(not (tmp_path / dirname).exists() for dirname in ('hh', 'ld', 'invalid', 'relative'))
    assert before == {p.relative_to(dest).as_posix(): p.read_bytes() for p in dest.rglob('*') if p.is_file()}


def test_offline_draft_cannot_write_into_managed_project(command, tmp_path):
    managed = tmp_path / 'managed'
    drawing = managed / '_work/drawing'
    drawing.mkdir(parents=True)
    (drawing / 'scheme.json').write_text(json.dumps(dict(version=2, scope='materials', sources=[],
                                                        files=[], errors=[])), encoding='utf-8')
    [started] = _rpc(command, tmp_path, _call('plc_intake_start', project_dir=str(managed)))
    assert started['structuredContent']['status'] == 'needs_clarification', started
    marker = managed / '_work/drawing/plc-intake.json'
    before = marker.read_bytes()
    project = dict(controllers=[_controller('CabinetA', _instance('Belt'))])
    dest = managed / '_work' / 'nested' / 'draft'
    dest.parent.mkdir()
    offline = tmp_path / 'offline'
    denied, allowed = _rpc(command, tmp_path, _call(DRAFT, project=project, out_dir=str(dest)),
                           _call(DRAFT, project=project, out_dir=str(offline)))
    assert denied['isError'], denied
    assert 'plc_generate' in denied['content'][0]['text']
    assert not list(dest.parent.iterdir())
    assert marker.read_bytes() == before
    assert not allowed['structuredContent']['deployment_approved']
    assert (offline / 'CabinetA/Programs/Main.st').is_file()


def test_opt_in_plan_review_and_explicit_candidate_generation(command, tmp_path):
    from test_hub_seed_plc_contract_plan import fixture
    from app.net import hub, hub_bundles

    plan, executable = fixture()
    name = 'plc_contract_plan_review'
    server = Path(command[1])
    companion = server.parent.parent / 'plc-mechanisms'
    if not companion.exists():
        [missing] = _rpc(command, tmp_path, _call(name, plan=plan, executable=executable))
        assert missing['isError'] and 'trusted plc-mechanisms bundle' in missing['content'][0]['text']
        for rel, data in hub.read_zip(hub_bundles.package('plc-mechanisms')['blob']).items():
            path = companion / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)

    snapshot = set(tmp_path.rglob('*'))
    malformed = deepcopy(executable)
    malformed['instances'][0]['inputs']['Mode']['artifact_path'] = '/private/source.json'
    listed, legacy, opted_out, reviewed, blocked, rejected, null = _rpc(
        command, tmp_path, dict(method='tools/list'), _call('plc_mechanism_plan_review', plan=plan),
        _call(name, plan=plan), _call(name, plan=plan, executable=executable),
        _call(name, plan=plan, executable=malformed),
        _call(name, plan=plan, executable=executable, out_dir=str(tmp_path / 'implicit')),
        _call(name, plan=plan, executable=None))
    tool = next(t for t in listed['tools'] if t['name'] == name)
    assert tool['annotations']['readOnlyHint'] and not tool['inputSchema']['additionalProperties']
    assert tool['inputSchema']['required'] == ['plan']
    assert set(tool['inputSchema']['properties']) == {'plan', 'executable'}
    assert rejected['isError'] and null['isError']
    for reply in (opted_out, reviewed, blocked):
        assert reply['structuredContent']['qualification_review'] == legacy['structuredContent']
    assert opted_out['structuredContent']['review']['status'] == 'not_requested'
    assert opted_out['structuredContent']['candidate'] is None
    assert blocked['structuredContent']['review']['status'] == 'blocked'
    assert blocked['structuredContent']['candidate'] is None
    data = reviewed['structuredContent']
    assert data['review']['status'] == 'draft_candidate', data['review']
    assert not data['review']['generation_allowed'] and not data['review']['deployment_approved']
    assert not data['qualification_review']['generation_allowed']
    assert any(i['code'] == 'project_evidence_unverified' for i in data['qualification_review']['issues'])
    candidate = data['candidate']
    assert candidate['draft_generation_only'] and candidate['unresolved']
    assert set(candidate['provenance']) == {'CtrlA', 'CtrlB'}
    assert {p for p in set(tmp_path.rglob('*')) - snapshot if '__pycache__' not in p.parts} == set()
    [generated] = _rpc(command, tmp_path,
                       _call(DRAFT, project=candidate['project'], out_dir=str(tmp_path / 'explicit')))
    assert not generated['structuredContent']['compiled']
    assert (tmp_path / 'explicit' / 'CtrlA' / 'Programs' / 'Main0.st').is_file()
    assert (tmp_path / 'explicit' / 'CtrlB' / 'Programs' / 'Main1.st').is_file()


def test_hub_packages_reviewed_me_ld_as_an_atomic_runtime(tmp_path, monkeypatch):
    from app.net import hub, hub_bundles

    # Since 4291bdb packaging plc-kit with the reviewed Haiwell adapter also checks that the
    # haiwell-happy sibling seed is complete, so the sibling is part of this fixture too.
    for name in ('plc-kit', 'plc-mechanisms', 'haiwell-happy'):
        shutil.copytree(SEED / name, tmp_path / name, ignore=shutil.ignore_patterns('__pycache__'))
    monkeypatch.setattr(hub_bundles, 'ROOT', tmp_path)
    monkeypatch.setattr(hub, 'allowed_hosts', lambda: hub.DEFAULT_HOSTS)
    kit = tmp_path / 'plc-kit'
    adapter = kit / 'plcreviewedmeld.py'
    codec = kit / 'meldtyped.py'
    # Real modules are exercised after integration; seed stand-ins allow this
    # release contract to be tested independently on the library branch.
    has_real_adapter = adapter.exists() or codec.exists()
    if not has_real_adapter:
        adapter.write_bytes(b'import meldtyped\n')
        codec.write_bytes(b'MARKER = "test-only"\n')
    assert adapter.is_file() and codec.is_file()
    files = hub.read_zip(hub_bundles.package('plc-kit')['blob'])
    assert files[adapter.name] == adapter.read_bytes()
    assert files[codec.name] == codec.read_bytes()
    hh_guard = kit / 'plcreviewedhaiwell.py'
    if hh_guard.is_file():
        assert files[hh_guard.name] == hh_guard.read_bytes()
    sibling = hub.read_zip(hub_bundles.package('plc-mechanisms')['blob'])
    assert 'implementation_plan.py' in sibling
    assert not {adapter.name, codec.name, hh_guard.name}.intersection(sibling)
    if has_real_adapter:
        installed = tmp_path / 'installed'
        for package, contents in (('plc-kit', files), ('plc-mechanisms', sibling)):
            for name, content in contents.items():
                path = installed / package / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(content)
        project = dict(controllers=[dict(_controller('Cabinet', _instance('Belt'), _instance('Lift', True)), language='LD')])
        result = subprocess.run([sys.executable, '-E', '-c', """
import json
import sys
from pathlib import Path
import meldtyped
import plcreviewedmeld

assert Path(plcreviewedmeld.__file__).resolve().parent == Path.cwd()
assert Path(meldtyped.__file__).resolve().parent == Path.cwd()
project = json.load(sys.stdin)
contract = project['controllers'][0]['tasks'][0]['instances'][0]['contract']
assert plcreviewedmeld.validate_policy(contract) is None
files = plcreviewedmeld.render(project, reviewed_running_permits=[('Belt', 'Lift', 'enable')])
source = files['Cabinet/Programs/Main.st'].decode()
networks = meldtyped.loads(source.split('{LD}', 1)[1].split('{/LD}', 1)[0])
sample, producer, consumer = networks
assert sample['coils'][0]['var'] == 'RunFb_Lift'
producer, consumer = producer['call'][1], consumer['call'][1]
assert [producer['instance'], consumer['instance']] == ['Lift', 'Belt']
assert producer['inputs'][producer['pins'].index('Feedback')] == ('var', 'RunFb_Lift')
permit = consumer['inputs'][consumer['pins'].index('Permitted')]
assert 'Lift.DriveCommand' in repr(permit) and 'RunFb_Lift' in repr(permit)
assert json.loads(files['Cabinet/draft.json'])['compiled'] is False
"""], cwd=installed / 'plc-kit', input=json.dumps(project), text=True, capture_output=True, timeout=15)
        assert result.returncode == 0, result.stderr

    for path in (adapter, codec):
        original = path.read_bytes()
        path.unlink()
        with pytest.raises(hub.HubError, match='Machine Expert LD'):
            hub_bundles.package('plc-kit')
        path.write_bytes(original)
