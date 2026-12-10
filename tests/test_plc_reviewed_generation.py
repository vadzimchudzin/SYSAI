"""Exercise actual registry policy resolution, ST rendering and write gates."""
from copy import deepcopy
from hashlib import sha256
import json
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
    request = dict(plan=plan, targets=targets)
    def source_request(project, unit, spec):
        checked.append((project, unit))
        return request
    monkeypatch.setattr(plcgen.plcspec, 'source_behavior_request', source_request)
    output = tmp_path / 'generated'
    result = plcgen.generate_reviewed(spec, output, project_dir=tmp_path, unit=scope['controller'],
                                      schedule=schedule)
    assert checked == [(tmp_path, scope['controller'])] * 2
    assert result['compiled'] is False and result['deployment_approved'] is False
    source = (output / 'PLC1/Programs/DriveScan.st').read_text()
    assert 'DelayMs := UDINT#75' in source and 'ScanMs := UDINT#25' in source
    assert 'StopAsserted := (NOT ContractInputs.' in source and 'Permitted := (ContractInputs.' in source
    generated = {p: p.read_bytes() for p in output.rglob('*') if p.is_file()}
    with pytest.raises(plcgen.GenError, match='already exists'):
        plcgen.generate_reviewed(spec, output, project_dir=tmp_path, unit=scope['controller'],
                                 schedule=schedule)
    assert {p: p.read_bytes() for p in output.rglob('*') if p.is_file()} == generated
    changed = deepcopy(plan)
    changed['points'][0]['address'] = '%IX99.0'
    request['plan'] = changed
    rejected = tmp_path / 'rejected'
    with pytest.raises(plcgen.GenError, match='binding_revision_mismatch'):
        plcgen.generate_reviewed(spec, rejected, project_dir=tmp_path, unit=scope['controller'],
                                 schedule=schedule)
    assert not rejected.exists()
    monkeypatch.setattr(plcmechanisms, '_api', original_api)
    evidence = tmp_path / 'review.txt'
    evidence.write_bytes(b'test only')
    project_map = tmp_path / 'project-map.json'
    project_map.write_text(json.dumps(dict(schema_version=1, projects=[dict(project_id=plan['project_id'],
        implementation_registry=dict(path=str(registry), sha256=digest),
        review_evidence=[dict(path=str(evidence), sha256=sha256(evidence.read_bytes()).hexdigest())])])))
    monkeypatch.setenv('SYSAI_PLC_MECHANISM_IMPLEMENTATION_MAP', str(project_map))
    monkeypatch.setenv('SYSAI_PLC_MECHANISM_IMPLEMENTATION_MAP_SHA256', sha256(project_map.read_bytes()).hexdigest())
    _, loaded = original_api(project_id=plan['project_id'], implementations=True)
    assert loaded.call('implementation_plan', dict(plan=plan, targets=targets))['status'] == 'draft_candidate'
    with pytest.raises(plcmechanisms.BindingError, match='No operator implementation configuration'):
        original_api(project_id='another-project', implementations=True)
    evidence.write_bytes(b'new unreviewed bytes')
    with pytest.raises(plcmechanisms.BindingError, match='Cannot load'):
        original_api(project_id=plan['project_id'], implementations=True)


def test_managed_catalog_uses_exact_reviewed_style_on_unqualified_family(tmp_path, monkeypatch):
    from test_plc_implementation_plan import map_project
    plan, targets, records = plan_for(instance('mechanism:abcd', 'PLC1', 'noria', 'ordinary'))
    plan['instances'][0]['contract']['revision'] = 1
    records[0]['contract_pin']['revision'] = 1
    project_map = tmp_path / 'map.json'
    project_map.write_text(json.dumps(dict(schema_version=1, projects=[map_project(tmp_path, records)])))
    monkeypatch.setenv('SYSAI_PLC_MECHANISM_IMPLEMENTATION_MAP', str(project_map))
    monkeypatch.setenv('SYSAI_PLC_MECHANISM_IMPLEMENTATION_MAP_SHA256', sha256(project_map.read_bytes()).hexdigest())
    schedule = dict(tasks=[dict(name='Cyclic', program='DriveScan', period_ms=25, priority=10)],
                    instances={'mechanism:abcd': dict(task='Cyclic', fb_type='ReviewedDrive', mode='DriveMode', restart='DriveRestart')})
    import plcbehavior_evidence as source_evidence
    mid = 'mechanism:abcd'
    cid = 'PLC1'
    scope, inst = plan['controllers'][0], plan['instances'][0]
    pins = {point['id']: dict(unit=cid, ide_channel=f'P{i}', address=point['address'],
                             plc_type=point['plc_type'], polarity=point['polarity'])
            for i, point in enumerate(plan['points'])}
    context = dict(project_id=plan['project_id'], points=pins,
                   catalog=plcmechanisms.project_implementation_catalog(plan['project_id']))
    card = dict(id=cid, cabinet_id=scope['cabinet'], line_id=scope['line'])
    picks = dict(ide='machine_expert', language='st')
    choice, = source_evidence.styles(context, card, picks, mid, inst['contract'])
    review = dict(rows=[dict(unit=cid, source_mechanism_id=mid, selection=dict(contract=inst['contract']),
                             style=dict(record=choice['style'], dependencies=choice['dependencies']),
                             dependencies=dict(status='none_declared'),
                             bindings=[dict(b, signal=b['point'], channel=pins[b['point']]['ide_channel'])
                                       for b in inst['bindings']])])
    request = source_evidence.request(context, card, picks, review)
    # Filesystem ownership/revision is covered by the intake lifecycle tests.
    # At this seam keep the real backend request assembly and pinned catalog.
    monkeypatch.setattr(plcgen.plcspec, 'source_behavior_request', lambda *_: request)
    spec = tmp_path / 'source.json'
    spec.write_text('{"source_ownership":{"unit":"PLC1"}}')
    output = tmp_path / 'generated'
    result = plcgen.generate_reviewed(spec, output, project_dir=tmp_path, unit=cid, schedule=schedule)
    assert result['compiled'] is False
    assert (output / 'PLC1/Programs/DriveScan.st').is_file()
    for environment in ('Machine Expert', 'Haiwell Happy'):
        with pytest.raises(plcreviewedgen.gen.DraftError, match='LD is unsupported'):
            plcreviewedgen.prepare(plan, [dict(controller='PLC1', environment=environment, language='LD')], schedule)
