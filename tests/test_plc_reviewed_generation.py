"""Exercise actual registry policy resolution, ST rendering and write gates."""
from copy import deepcopy
from pathlib import Path
import sys

import pytest

from test_plc_implementation_plan import instance, persist, plan_for

sys.path.append(str(Path(__file__).resolve().parents[1] / 'hub/seed/plc-kit'))
import plcgen
import plcmechanisms
import plcreviewedgen


def test_exact_registry_policy_becomes_st_and_preserves_original_files(tmp_path, monkeypatch):
    plan, targets, records = plan_for(instance())
    pin = plan['instances'][0]['contract']
    scope = plan['controllers'][0]
    points = plan['points']
    module, _ = plcmechanisms._api()
    template = module.Catalog().call('detail', dict(family='noria', variant='ordinary', revision=1))['contract']
    contract = dict(template, **pin, roles=[dict(id=port['role'], direction=point['direction'],
        plc_type=point['plc_type'], polarity=point['polarity'], meaning=port['pin'], fail_state='off', required=True)
        for port, point in zip(records[0]['ports'], points)], features=[], dependencies=[])
    registry, digest = persist(tmp_path, records)
    catalog = module.Catalog([contract], implementation_registry=registry, implementation_registry_sha256=digest)
    schedule = dict(tasks=[dict(name='Cyclic', program='DriveScan', period_ms=25, priority=10)],
                    instances={'C1': dict(task='Cyclic', fb_type='ReviewedDrive', mode='DriveMode', restart='DriveRestart')})
    original_api = plcmechanisms._api
    monkeypatch.setattr(plcmechanisms, '_api', lambda **_: (module, catalog))
    spec = tmp_path / 'source.json'
    spec.write_text('{"source_ownership":{"unit":"PLC1"}}')
    checked = []
    monkeypatch.setattr(plcgen.plcspec, 'require_source_behavior', lambda project, unit, spec: checked.append((project, unit)))
    output = tmp_path / 'generated'
    result = plcgen.generate_reviewed(spec, output, project_dir=tmp_path, unit=scope['controller'],
                                      plan=plan, targets=targets, schedule=schedule)
    assert checked == [(tmp_path, scope['controller'])] * 2
    assert result['compiled'] is False and result['deployment_approved'] is False
    source = (output / 'PLC1/Programs/DriveScan.st').read_text()
    assert 'DelayMs := UDINT#75' in source and 'ScanMs := UDINT#25' in source
    assert 'StopAsserted := (NOT ContractInputs.' in source and 'Permitted := (ContractInputs.' in source
    generated = {p: p.read_bytes() for p in output.rglob('*') if p.is_file()}
    with pytest.raises(plcgen.GenError, match='already exists'):
        plcgen.generate_reviewed(spec, output, project_dir=tmp_path, unit=scope['controller'],
                                 plan=plan, targets=targets, schedule=schedule)
    assert {p: p.read_bytes() for p in output.rglob('*') if p.is_file()} == generated
    changed = deepcopy(plan)
    changed['points'][0]['address'] = '%IX99.0'
    rejected = tmp_path / 'rejected'
    with pytest.raises(plcgen.GenError, match='binding_revision_mismatch'):
        plcgen.generate_reviewed(spec, rejected, project_dir=tmp_path, unit=scope['controller'],
                                 plan=changed, targets=targets, schedule=schedule)
    assert not rejected.exists()
    monkeypatch.setattr(plcmechanisms, '_api', original_api)
    monkeypatch.setenv('SYSAI_PLC_MECHANISM_PROJECT_ID', plan['project_id'])
    monkeypatch.setenv('SYSAI_PLC_MECHANISM_IMPLEMENTATION_REGISTRY', str(registry))
    monkeypatch.setenv('SYSAI_PLC_MECHANISM_IMPLEMENTATION_REGISTRY_SHA256', digest)
    _, loaded = original_api(project_id=plan['project_id'], implementations=True)
    assert loaded.call('implementation_plan', dict(plan=plan, targets=targets))['status'] == 'draft_candidate'
