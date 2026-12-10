"""Exercise the bundled PLC equipment skill in the local Hub, without its MCP."""
import re
from pathlib import Path

from app.net import hub

NAME = 'plc-equipment-engineering'
VERSION = '1.0.0'
SEED = Path(__file__).resolve().parents[1] / 'hub' / 'seed'


def test_equipment_skill_links_and_discoverability_after_upload(client, net_agent):
    bundle = hub.build_zip({p.relative_to(SEED / NAME).as_posix(): p.read_bytes()
                            for p in (SEED / NAME).rglob('*') if p.is_file()})
    files = hub.read_zip(bundle)
    assert hub.doc_of(files) == 'SKILL.md'
    meta, report = hub.check(files)
    assert report == {'errors': [], 'warnings': []}
    assert (meta['name'], meta['version']) == (NAME, VERSION)
    readme = (SEED / 'README.md').read_text(encoding='utf-8')
    assert f']({NAME}/SKILL.md)' in readme
    sources = dict(files, **{'../README.md': f'[registration]({NAME}/SKILL.md)'.encode()})
    for source, data in sources.items():
        for url in re.findall(r'\]\(([^)]+)\)', data.decode('utf-8')):
            path, _, anchor = url.partition('#')
            target = path.removeprefix(f'{NAME}/') if source == '../README.md' else str(Path(source).parent / path)
            assert target in files, (source, url)
            if anchor:
                assert f'id="{anchor}"' in files[target].decode('utf-8')

    upload = client.post('/hub/upload', files={'file': ('skill.zip', bundle, 'application/zip')},
                         follow_redirects=False)
    assert f'v={VERSION}' in upload.headers['location']

    def discover():
        manifest = client.get('/agents/api/hub/manifest', headers=net_agent['headers']).json()
        return [entry['version'] for entry in manifest['skills'] if entry['name'] == NAME]

    assert not discover()
    client.post(f'/hub/{NAME}/{VERSION}/publish')
    assert discover() == [VERSION]
