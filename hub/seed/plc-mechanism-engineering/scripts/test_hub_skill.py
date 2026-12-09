"""Local integration check using the repository Hub fixtures (no MCP or cloud)."""
import posixpath
import re
from pathlib import Path

from app.net import hub

SEED = Path(__file__).resolve().parents[1]
NAME = 'plc-mechanism-engineering'
VERSION = '1.0.0'


def test_local_hub_skill_discovery_and_links(client, net_agent):
    files = {p.relative_to(SEED).as_posix(): p.read_bytes()
             for p in SEED.rglob('*') if p.is_file()
             and not any(part.startswith('.') or part == '__pycache__'
                         for part in p.relative_to(SEED).parts)}
    bundle = hub.build_zip(files)
    files = hub.read_zip(bundle)
    meta, report = hub.check(files)
    assert report == {'errors': [], 'warnings': []}
    assert hub.doc_of(files) == 'SKILL.md'
    assert (SEED.name, meta['name'], meta['version']) == (NAME, NAME, VERSION)

    links = 0
    for source, data in files.items():
        if not source.endswith('.md'):
            continue
        for url in re.findall(r'\]\(([^)]+)\)', data.decode('utf-8')):
            links += 1
            path, _, fragment = url.partition('#')
            target = posixpath.normpath(posixpath.join(posixpath.dirname(source), path)) if path else source
            assert target in files, (source, url)
            if fragment:
                assert f'id="{fragment}"' in files[target].decode('utf-8'), (source, url)
    assert links >= 4

    def discover():
        response = client.get('/agents/api/hub/manifest', headers=net_agent['headers'])
        assert response.status_code == 200
        return [entry['version'] for entry in response.json()['skills'] if entry['name'] == NAME]

    response = client.post('/hub/upload', files={'file': ('skill.zip', bundle, 'application/zip')},
                           follow_redirects=False)
    assert f'v={VERSION}' in response.headers['location']
    assert not discover()
    client.post(f'/hub/{NAME}/{VERSION}/publish')
    assert discover() == [VERSION]
