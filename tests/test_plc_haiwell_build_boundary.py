"""Public stdio must reject offline Haiwell drafts even if they contain ST."""
import json
import re
from pathlib import Path

from test_plc_intake_mcp import exchange


def test_offline_haiwell_draft_preflight_blocks_machine_expert_writes(tmp_path):
    # Same markers as the public reviewed generator. Adding ST alone must
    # not change the target or make this folder a Machine Expert build input.
    source = tmp_path / 'draft'
    source.mkdir()
    manifest = source / 'project.json'
    manifest.write_text(json.dumps(dict(name='MixedProbe', controller='T60S0T',
        target='Haiwell Happy', language='LD', artifact_kind='haiwell_native_ld_draft',
        status='offline_reviewed_draft', compiled=False, engineering_qualified=False,
        deployment_approved=False)), encoding='utf-8')
    (source / 'Probe.st').write_text('PROGRAM Probe\nVAR\n inert : BOOL;\nEND_VAR\n'
                                    'inert := FALSE;\n', encoding='utf-8')
    template = (Path(__file__).resolve().parents[1] /
                'hub/seed/plc-kit/catalog/me_kit/TM241CE40T.project').read_bytes()
    project = tmp_path / 'existing.project'
    project.write_bytes(template)
    cases = [('plc_project_build', project, {}), ('plc_export', project, {'format': 'me'}),
             ('plc_project_build', tmp_path / 'fresh.project', {}),
             ('plc_build', tmp_path / 'ordinary.xml', {}),
             ('plc_build', tmp_path / 'forced.xml', {'force': True})]
    responses = exchange('plc-kit', *(('tools/call', dict(name=name, arguments=dict(
        src_dir=str(source), out_file=str(out), **options))) for name, out, options in cases))
    for result in responses:
        assert result.get('isError'), result
        assert re.search('offline.*Haiwell', result['content'][0]['text'], re.IGNORECASE), result
    assert project.read_bytes() == template
    assert not (tmp_path / 'fresh.project').exists()
    assert not (tmp_path / 'ordinary.xml').exists()
    assert not (tmp_path / 'forced.xml').exists()
