"""Exact routing at the shared source-reviewed preparation boundary."""
from hashlib import sha256
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

from test_plc_implementation_plan import instance, map_project, plan_for

KIT = Path(__file__).resolve().parents[1] / 'hub/seed/plc-kit'
sys.path.append(str(KIT))
import plcmechanisms
import plcreviewedgen


def _fixture(tmp_path, monkeypatch, language):
    plan, targets, records = plan_for(instance('Drive', 'PLC1', 'noria', 'ordinary'))
    row, record = plan['instances'][0], records[0]
    row['contract']['revision'] = record['contract_pin']['revision'] = 1
    for selected in (targets[0], row['style'], record['style']):
        selected['language'] = language
    project_map = tmp_path / 'map.json'
    project_map.write_text(json.dumps(dict(schema_version=1, projects=[map_project(tmp_path, records)])))
    monkeypatch.setenv('SYSAI_PLC_MECHANISM_IMPLEMENTATION_MAP', str(project_map))
    monkeypatch.setenv('SYSAI_PLC_MECHANISM_IMPLEMENTATION_MAP_SHA256', sha256(project_map.read_bytes()).hexdigest())
    schedule = dict(tasks=[dict(name='Cyclic', program='DriveScan', period_ms=25, priority=10)],
                    instances={'Drive': dict(task='Cyclic', fb_type='ReviewedDrive',
                                             mode='DriveMode', restart='DriveRestart')})
    return plan, targets, schedule


@pytest.mark.parametrize('environment,language', [('Haiwell Happy', 'ld'), ('Haiwell Happy', 'ST'), ('Machine Expert', 'ld')])
def test_no_renderer_or_catalog_fallback(monkeypatch, environment, language):
    monkeypatch.setattr(plcmechanisms, '_reviewed_me_ld', lambda: pytest.fail('Unexpected adapter load'))
    monkeypatch.setattr(plcmechanisms, '_reviewed_haiwell_ld', lambda: pytest.fail('Unexpected adapter load'))
    monkeypatch.setattr(plcmechanisms, '_api', lambda **_: pytest.fail('Unexpected catalog access'))
    plan, targets, _ = plan_for(instance())
    targets[0].update(environment=environment, language=language)
    with pytest.raises(plcreviewedgen.gen.DraftError, match='No reviewed renderer for exact target'):
        plcreviewedgen.prepare(plan, targets, {})


def test_haiwell_missing_adapter_or_config_never_uses_another_route(monkeypatch):
    monkeypatch.setattr(plcmechanisms, '_reviewed_me_ld', lambda: pytest.fail('Unexpected adapter load'))
    monkeypatch.setattr(plcmechanisms, '_api', lambda **_: pytest.fail('Unexpected catalog access'))
    plan, targets, _ = plan_for(instance())
    targets[0].update(environment='Haiwell Happy', language='LD')
    with monkeypatch.context() as absent:
        absent.setattr(plcmechanisms, '_reviewed_haiwell_ld', lambda: None)
        with pytest.raises(plcreviewedgen.gen.DraftError, match='No reviewed renderer for exact target'):
            plcreviewedgen.prepare(plan, targets, {})
    monkeypatch.setattr(plcmechanisms, '_reviewed_haiwell_ld', lambda: SimpleNamespace(render=lambda *_: pytest.fail('Unexpected rendering')))
    monkeypatch.delenv('SYSAI_PLC_MECHANISM_HAIWELL_NATIVE_CONFIG', raising=False)
    monkeypatch.delenv('SYSAI_PLC_MECHANISM_HAIWELL_NATIVE_CONFIG_SHA256', raising=False)
    with pytest.raises(plcreviewedgen.gen.DraftError, match='operator-pinned native configuration'):
        plcreviewedgen.prepare(plan, targets, {})


def test_missing_ld_adapter_leaves_existing_st_route_open(tmp_path, monkeypatch):
    monkeypatch.setattr(plcmechanisms, '_reviewed_me_ld', lambda: None)
    plan, targets, schedule = _fixture(tmp_path, monkeypatch, 'ST')
    files, evidence = plcreviewedgen.prepare(plan, targets, schedule)
    assert b'Drive(' in files['PLC1/Programs/DriveScan.st']
    assert evidence['deployment_approved'] is False
    targets[0]['language'] = 'LD'
    with pytest.raises(plcreviewedgen.gen.DraftError, match='No reviewed renderer for exact target'):
        plcreviewedgen.prepare(plan, targets, schedule)


@pytest.mark.skipif(not (KIT / 'plcreviewedmeld.py').is_file(), reason='requires integrated Machine Expert LD adapter')
def test_pinned_exact_ld_policy_uses_native_ladder_and_rejects_st_evidence(tmp_path, monkeypatch):
    plan, targets, schedule = _fixture(tmp_path, monkeypatch, 'LD')
    files, evidence = plcreviewedgen.prepare(plan, targets, schedule)
    assert b'{LD}\n' in files['PLC1/Programs/DriveScan.st']
    assert json.loads(files['PLC1/draft.json'])['language'] == 'LD'
    assert evidence['compiled'] is False
    assert evidence['deployment_approved'] is False

    plan, targets, schedule = _fixture(tmp_path, monkeypatch, 'ST')
    targets[0]['language'] = plan['instances'][0]['style']['language'] = 'LD'
    with pytest.raises(plcreviewedgen.gen.DraftError, match='implementation_unresolved'):
        plcreviewedgen.prepare(plan, targets, schedule)
