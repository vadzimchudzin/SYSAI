"""Machine Expert reviewed I/O claim tests; no vendor compilation or device access."""
from copy import deepcopy
from hashlib import sha256
import json

import pytest

from test_plc_reviewed_generation import plcmechanisms, plcreviewedgen
from test_plc_implementation_plan import instance, persist, plan_for


@pytest.fixture(params=['ST', 'LD'])
def reviewed_io(request, tmp_path, monkeypatch):
    language = request.param
    plan, targets, records = plan_for(instance('noria:01', family='noria', variant='ordinary', offset=40))
    targets[0]['language'] = language
    plan['instances'][0]['style']['language'] = language
    records[0]['style']['language'] = language
    module, _ = plcmechanisms._api()
    pin = plan['instances'][0]['contract']
    template = module.Catalog().call('detail', dict(family=pin['family'], variant=pin['variant'], revision=1))['contract']
    contract = dict(template, **pin, roles=[dict(id=port['role'], direction=point['direction'],
                    plc_type=point['plc_type'], polarity=point['polarity'], meaning=port['pin'],
                    fail_state='off', required=True)
                    for port, point in zip(records[0]['ports'], plan['points'])], features=[], dependencies=[])
    registry, digest = persist(tmp_path, records)
    catalog = module.Catalog([contract], implementation_registry=registry, implementation_registry_sha256=digest,
                             implementation_project_id=plan["project_id"],
                             implementation_evidence_digests={records[0]["evidence_sha256"]},
                             policy_validators={plcmechanisms._REVIEWED_ME_LD: plcmechanisms._reviewed_me_ld().validate_policy})
    schedule = dict(tasks=[dict(name='Cyclic', program='DriveScan', period_ms=25, priority=10)],
                    instances={'noria:01': dict(task='Cyclic', fb_type='ReviewedDrive',
                                                  mode='DriveMode', restart='DriveRestart')})
    files, evidence = plcreviewedgen.prepare(plan, targets, schedule, api=(module, catalog))
    handoff = dict(unit='PLC1', revision='source-revision', hardware='TM241CE40T + TM3DI16 + TM3DQ16TK')
    channels = ('DI.I0', 'DI.I1', 'DI.I2', 'Module_1.I15', 'DI.I4', 'DI.I5', 'DI.I6', 'DQ.Q0', 'Module_2.Q15')
    pins = {p['id']: {k: p[k] for k in ('address', 'polarity', 'plc_type')} | dict(unit='PLC1', ide_channel=ch)
            for p, ch in zip(plan['points'], channels, strict=True)}
    proof = tmp_path / 'source-evidence.json'
    monkeypatch.setenv('SYSAI_PLC_PROJECT_EVIDENCE', str(proof))

    def repin():
        proof.write_text(json.dumps(dict(project_id=plan['project_id'], sources={}, points=pins)))
        digest = sha256(proof.read_bytes()).hexdigest()
        monkeypatch.setenv('SYSAI_PLC_PROJECT_EVIDENCE_SHA256', digest)
        return digest

    repin()
    return files, evidence, handoff, targets[0], pins, repin


def test_reviewed_map_binds_raw_boolean_ports_and_keeps_logical_ports_unbound(reviewed_io):
    files, evidence, handoff, target, pins, repin = reviewed_io
    digest = repin()
    plcreviewedgen.attach_build_handoff(files, evidence, handoff, target)
    artifact = evidence['artifact_controller']
    mapping = evidence['native_io_mapping']
    assert mapping == json.loads(files[f'{artifact}/reviewed-generation.json'])['native_io_mapping']
    assert mapping['source_point_evidence_sha256'] == digest
    assert mapping['modules'] == ['TM3DI16', 'TM3DQ16TK']
    blob = files[f'{artifact}/io_map.json']
    assert mapping['io_map_sha256'] == sha256(blob).hexdigest()
    actual = json.loads(blob)
    assert len(actual) == len(pins) == 9
    assert {f"{r['device']}.{r['channel']}" for r in actual} == {r['ide_channel'] for r in pins.values()}
    assert all('.Point_' in r['variable'] for r in actual)
    stop = mapping['points']['p-noria:01-3']
    permit = mapping['points']['p-noria:01-5']
    output = mapping['points']['p-noria:01-8']
    assert (stop['slot'], stop['model'], stop['source_address'], stop['polarity']) == (1, 'TM3DI16', '%IX43.0', 'low')
    assert (output['slot'], output['model'], output['direction'], output['polarity']) == (2, 'TM3DQ16TK', 'output', 'high')
    assert stop['variable'].startswith('ContractInputs.') and output['variable'].startswith('ContractOutputs.')
    program = files[f'{artifact}/Programs/DriveScan.st'].decode()
    if target['language'] == 'ST':
        assert f'NOT {stop["variable"]}' in program
        assert f'NOT {permit["variable"]}' not in program  # reviewed use asserts *inactive*, offsetting active-low
        assert f'{output["variable"]} := Mechanism_' in program and '.FaultLatched;' in program
    else:
        import meldtyped
        network, = meldtyped.loads(program.split('{LD}\n')[1].split('{/LD}')[0])
        spec = network['call'][1]
        assert spec['inputs'][spec['pins'].index('StopAsserted')][1][0] == ('not', stop['variable'])
        assert spec['inputs'][spec['pins'].index('Permitted')] == ('var', permit['variable'])
        assert spec['outputs'][spec['out_pins'].index('FaultLatched')] == output['variable']


@pytest.mark.parametrize('patch,error', [
    ({'unit': 'PLC2'}, 'same-PLC BOOL source channel proof'),
    ({'address': '%IX99.0'}, 'same-PLC BOOL source channel proof'),
    ({'plc_type': 'INT'}, 'same-PLC BOOL source channel proof'),
    ({'polarity': 'low'}, 'same-PLC BOOL source channel proof'),
    ({'ide_channel': 'dI.i1'}, 'duplicate native channel'),
    ({'ide_channel': '!DI.I0'}, 'not an exact input BOOL channel'),
    ({'ide_channel': 'DI.I00'}, 'not an exact input BOOL channel'),
    ({'ide_channel': 'Module_1.I16'}, 'not an exact input BOOL channel'),
    ({'ide_channel': 'Module_2.I0'}, 'not an exact input BOOL channel'),
    ({'ide_channel': 'Module_3.I0'}, 'not an exact input BOOL channel'),
    ({'ide_channel': 'DQ.Q0'}, 'not an exact input BOOL channel'),
    ({'ide_channel': 'Module_1.IW0'}, 'not an exact input BOOL channel'),
    ({'ide_channel': '%IX40.0'}, 'not an exact input BOOL channel'),
])
def test_ambiguous_or_conflicting_source_proof_rejects_without_output(reviewed_io, patch, error):
    files, evidence, handoff, target, pins, repin = reviewed_io
    pins['p-noria:01-0'].update(patch)
    repin()
    expected = deepcopy((files, evidence))
    with pytest.raises(plcreviewedgen.gen.DraftError, match=error):
        plcreviewedgen.attach_build_handoff(files, evidence, handoff, target)
    assert (files, evidence) == expected


def test_implicit_input_semantics_and_missing_generated_declarations_reject(reviewed_io):
    files, evidence, handoff, target, _, _ = reviewed_io
    unverified = deepcopy(evidence)
    signal = next(s for s in unverified['provenance']['PLC1']['signals'].values() if s.get('polarity') == 'low')
    signal.update(source_semantics={'kind': 'logical_asserted'}, semantics_explicit=False)
    with pytest.raises(plcreviewedgen.gen.DraftError, match='reviewed raw electrical input semantics'):
        plcreviewedgen.attach_build_handoff(files, unverified, handoff, target)
    path = f'{evidence["artifact_controller"]}/IO/ContractInputs.st'
    files[path] = files[path].replace(f'{signal["symbol"]} : BOOL;'.encode(), f'{signal["symbol"]} : INT;'.encode())
    with pytest.raises(plcreviewedgen.gen.DraftError, match='expected the generated BOOL declaration'):
        plcreviewedgen.attach_build_handoff(files, evidence, handoff, target)
