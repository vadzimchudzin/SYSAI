from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys

import pytest

SEED = Path(__file__).resolve().parents[1] / 'hub' / 'seed' / 'plc-mechanisms'
sys.path.insert(0, str(SEED))
from contracts import Catalog  # noqa: E402
from deep_evidence import load_deep_registry as _load_deep_registry  # noqa: E402,F401
from family_library import FamilyLibrary as _FamilyLibrary  # noqa: E402,F401
from inventory import canonical_digest  # noqa: E402
sys.path.remove(str(SEED))


def put(path, value):
    path.write_text(json.dumps(value), encoding='utf-8')
    return sha256(path.read_bytes()).hexdigest()


@pytest.fixture
def files(tmp_path):
    projects, donors, payloads = [], [], []
    for project in ('p1', 'p2'):
        source = tmp_path / f'{project}.st'
        source.write_text(project, encoding='utf-8')
        digest = sha256(source.read_bytes()).hexdigest()
        mechanisms = []
        for position in (1, 2):
            locator = dict(source_id='native', source_instance='Transport', location={'box': position})
            mechanisms.append(dict(id=f'CV[{position}]', family='transports/conveyors', source_locator=locator,
                                   roles=[], rules=[{'evidence_ids': ['e/[1]'], 'disabled': True, 'pins': [3, 1]}],
                                   dependencies=[], gaps=['unresolved call'],
                                   evidence=[dict(id='e/[1]', kind='unresolved_reachability', locator=locator,
                                                  literal={'instruction_ids': [2, 1]})]))
        doc = dict(schema_version='1.0.0', project_id=project, mechanisms=mechanisms,
                   sources=[dict(source_id='native', sha256=digest, path='private-metadata')])
        artifact = tmp_path / f'{project}.json'
        artifact_hash = put(artifact, doc)
        projects.append(dict(project_id=project, path=str(artifact), sha256=artifact_hash,
                             source_paths={'native': str(source)}))
        payloads.append(doc)
        donors.append(dict(family='conveyor', variant=project, revision=3, project_id=project,
                           mechanism_id='CV[1]', source_family='transports/conveyors',
                           source_sha256=digest, artifact_sha256=artifact_hash,
                           source_locator_sha256=canonical_digest(mechanisms[0]['source_locator'])))
    return tmp_path / 'registry.json', dict(projects=projects, donors=donors, links=[]), payloads


def test_exact_observations_and_catalog_revision(files):
    path, registry, _ = files
    put(path, registry)
    c = Catalog(deep_evidence_registry=path)
    key = dict(family='conveyor', variant='p1', revision=3)
    detail = c.call('detail', key)
    assert detail['contract']['status'] == 'observed'
    assert detail['contract']['roles'] == []
    assert not detail['generation_allowed']
    [linked] = detail['deep_behavior_evidence']
    assert linked['project_id'] == 'p1' and linked['mechanism']['id'] == 'CV[1]'
    assert not linked['complete_behavior_contract']
    assert 'private-metadata' not in json.dumps(linked)
    assert not c.call('review', key)['generation_allowed']
    assert 'deep_behavior_evidence' not in c.call('detail', dict(key, revision=2))
    observed = c.call('observation', dict(project_id='p2', mechanism_id='CV[2]'))
    assert observed['mechanism']['source_locator']['location']['box'] == 2
    assert observed['mechanism']['rules'][0]['pins'] == [3, 1]
    assert observed['mechanism']['evidence'][0]['kind'] == 'unresolved_reachability'
    assert c.call('observation', dict(project_id='p3', mechanism_id='CV[2]'))['status'] == 'unknown_instance'


@pytest.mark.parametrize('mutation,match', [
    ('project', 'project mismatch'), ('artifact', 'artifact hash mismatch'), ('native', 'source hash mismatch'),
    ('duplicate_instance', 'source instance'), ('unknown_evidence', 'evidence reference'),
    ('duplicate_evidence', 'Duplicate deep evidence id'), ('unknown_locator', 'locator source'),
    ('bad_kind', 'artifact schema'), ('wrong_pin', 'pin does not match'),
    ('cross_project', 'pin does not match'), ('duplicate_pin', 'duplicate deep donor'),
])
def test_invalid_registry_blocks_publication(files, mutation, match):
    path, registry, payloads = files
    p = registry['projects'][0]
    pin = registry['donors'][0]
    doc = payloads[0]
    first, second = doc['mechanisms']
    if mutation == 'artifact':
        Path(p['path']).write_text('{}')
    elif mutation == 'native':
        Path(p['source_paths']['native']).write_text('changed')
    elif mutation == 'wrong_pin':
        pin['source_locator_sha256'] = '0' * 64
    elif mutation == 'cross_project':
        pin['project_id'] = 'p2'
    elif mutation == 'duplicate_pin':
        registry['donors'].append(deepcopy(pin))
    else:
        if mutation == 'project':
            doc['project_id'] = 'wrong'
        elif mutation == 'duplicate_instance':
            second['source_locator'] = deepcopy(first['source_locator'])
        elif mutation == 'unknown_evidence':
            first['rules'][0]['evidence_ids'] = ['missing']
        elif mutation == 'duplicate_evidence':
            first['evidence'] += deepcopy(first['evidence'])
        elif mutation == 'unknown_locator':
            first['evidence'][0]['locator'] = dict(first['source_locator'], source_id='other-project-source')
        else:
            first['evidence'][0]['kind'] = 'reviewed'
        p['sha256'] = pin['artifact_sha256'] = put(Path(p['path']), doc)
    put(path, registry)
    with pytest.raises(ValueError, match=match):
        Catalog(deep_evidence_registry=path)


def test_mcp_observation(files):
    path, registry, _ = files
    put(path, registry)
    rpc = dict(jsonrpc='2.0', id=1, method='tools/call', params=dict(name='plc_mechanism_observation',
               arguments=dict(project_id='p1', mechanism_id='CV[2]')))
    response = subprocess.run([sys.executable, str(SEED / 'server.py'), '--deep-evidence-registry', str(path)],
                              input=json.dumps(rpc), text=True, capture_output=True, check=True)
    result = json.loads(response.stdout)['result']['structuredContent']
    assert result['mechanism']['id'] == 'CV[2]' and result['status'] == 'observed_unqualified'


def test_style_review_and_invalid_citation(files):
    path, registry, _ = files
    put(path, registry)
    donor = {k: registry['donors'][0][k] for k in ('project_id', 'mechanism_id', 'artifact_sha256', 'source_locator_sha256')}
    cites = [dict(donor_id='d', evidence_ids=['e/[1]'])]
    style = dict(id='drive', distinguishing_features=[], donors=[dict(id='d', **donor)],
                 clauses=[dict(id='stop', phase='stop', guard='unknown', effects=['observed write'], citations=cites)],
                 dependencies=[], differences=[], gaps=['Unresolved task reachability'])
    library = path.with_name('styles.json')
    bundle = dict(schema_version='1.0.0', families=[dict(family='conveyor', revision=2,
                  status='observed_unqualified', variants=[style])])
    put(library, bundle)
    catalog = Catalog(deep_evidence_registry=path, family_library=library)
    pin = dict(family='conveyor', revision=2, variant='drive')
    assert catalog.call('family_list', {})['variants'] == [pin]
    assert catalog.call('style_detail', dict(pin, revision=1))['status'] == 'needs_clarification'
    review = catalog.call('style_review', dict(pin, environment='Haiwell Happy', language='ST', features=[], signals=[]))
    assert review['status'] == 'blocked' and not review['generation_allowed']
    assert 'Unresolved task reachability' in review['questions']
    cites[0]['evidence_ids'] = ['missing']
    put(library, bundle)
    with pytest.raises(ValueError, match='evidence citation'):
        Catalog(deep_evidence_registry=path, family_library=library)
