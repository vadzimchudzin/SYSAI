"""Public synthetic fixture and local JSON-RPC acceptance walkthrough."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys


def fixture():
    project_id = 'SyntheticTwoCabinets'
    plan = dict(schema_version=1, project_id=project_id, controllers=[], points=[],
                instances=[], links=[], dependencies=[], resources=[])
    spec = dict(schema_version=1, project_id=project_id, controllers=[], instances=[],
                source_semantics={}, binding_semantics=[])
    for cabinet, mechanism, family, period in (
        ('CabinetA', 'DemoBelt', 'conveyor', 10), ('CabinetB', 'DemoLift', 'bucket-elevator', 20)
    ):
        feedback = family == 'bucket-elevator'
        plan['controllers'].append(dict(controller=cabinet, cabinet=cabinet, line='Line' + cabinet[-1]))
        spec['controllers'].append(dict(id=cabinet, target='Machine Expert', language='ST',
            tasks=[dict(name='CyclicTask', program='MainProgram', period_ms=period, priority=15)]))
        instance = dict(id=mechanism, controller=cabinet,
                        contract=dict(family=family, variant=mechanism, revision=1), bindings=[])
        plan['instances'].append(instance)

        def point(role, bit, *, output=False, contact=False):
            pid = f'{mechanism}_{role}'
            area = 'Q' if output else 'I'
            plan['points'].append(dict(id=pid, controller=cabinet, address=f'%{area}X0.{bit}',
                direction='output' if output else 'input', plc_type='BOOL', polarity='high'))
            instance['bindings'].append(dict(role=role, point=pid, access='write' if output else 'read'))
            if not output:
                spec['source_semantics'][pid] = (dict(kind='electrical_level', active_when='active_high')
                                                  if contact else dict(kind='logical_asserted'))
            return dict(role=role)

        permit = point('HealthyContact', 0, contact=True)
        instance['bindings'].append(dict(role='StopContact', point=f'{mechanism}_HealthyContact', access='read'))
        spec['binding_semantics'].append(dict(instance=mechanism, role='StopContact', assertion='inactive'))
        inputs = dict(Mode=dict(offline='ModeImage'), Restart=dict(offline='RestartImage'),
                      ManualStart=point('StartButton', 1), AutoStart=dict(offline='AutoStartImage'),
                      Reset=dict(offline='ResetImage'), stops=dict(contact=dict(role='StopContact')),
                      permits=dict(healthy=permit), faults=dict(trip=point('DriveTrip', 2)))
        if feedback:
            inputs['Feedback'] = point('RunningFeedback', 3)
        contract = dict(schema_version='1.0.0', contract_id=mechanism, revision=1, family=family,
            profile='single_drive_feedback' if feedback else 'single_drive',
            origin=dict(kind='specified_policy', style=None, evidence=[], gaps=[]),
            signals=dict(stops=['contact'], permits=['healthy'], faults=['trip']),
            policy=dict(authority='selected_start_all_stop', startup='fresh_edge_after_ready',
                stop='immediate', fault='latch_until_reset', reset='clear_only_when_inactive',
                permit_loss='drop_and_require_fresh_edge', mode_change='drop_and_require_fresh_edge',
                warm_fault='retain', cold_fault='clear', run_retention='never', start_delay_ms=period,
                feedback_timeout_ms=2 * period if feedback else None))
        spec['instances'].append(dict(id=mechanism, task='CyclicTask', fb_type='FB_' + mechanism,
            contract=contract, inputs=inputs, results=dict(DriveCommand=point('DriveCommand', 0, output=True),
                                                          FaultLatched=dict(offline='FaultAlarm'))))
    return plan, spec


class MCP:
    def __init__(self, server):
        self.server = server
        self.number = 0

    def exchange(self, method, **params):
        self.number += 1
        self.process.stdin.write(json.dumps(dict(jsonrpc='2.0', id=self.number, method=method, params=params)) + '\n')
        self.process.stdin.flush()
        reply = json.loads(self.process.stdout.readline())
        check(reply.get('id') == self.number and 'result' in reply, f'Invalid MCP reply: {reply}')
        result = reply['result']
        check(not result.get('isError'), f'{method}: {result}')
        return result

    def call(self, name, **arguments):
        return self.exchange('tools/call', name=name, arguments=arguments)['structuredContent']


def check(condition, message):
    if not condition:
        raise RuntimeError(message)


def scans(period, feedback):
    # Rows: restart, NC level, start button, running feedback. Contract receives assertions only.
    rows = [('cold', True, False, False), ('none', True, False, False), ('none', True, True, False),
            ('none', True, True, False), ('none', True, True, True), ('none', False, True, True),
            ('none', True, True, False), ('none', True, False, False), ('none', True, True, False),
            ('none', True, True, False)]
    if feedback:
        rows += [('none', True, True, False)] * 2
    return [dict(duration_ms=period, restart=restart, mode='manual', manual_start=start,
                 auto_start=False, reset=False, feedback=running if feedback else None,
                 stops=dict(contact=not level), permits=dict(healthy=level), faults=dict(trip=False))
            for restart, level, start, running in rows]


def run(server, out_dir):
    plan, executable = fixture()
    check(not os.path.lexists(out_dir), 'Choose a new, nonexistent output directory.')
    client = MCP(server)
    with subprocess.Popen([sys.executable, '-B', str(server)], stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, encoding='utf-8') as process:
        client.process = process
        try:
            client.exchange('initialize', protocolVersion='2025-06-18', capabilities={},
                            clientInfo=dict(name='synthetic-two-cabinet-demo', version='1'))
            process.stdin.write('{"jsonrpc":"2.0","method":"notifications/initialized"}\n')
            review = client.call('plc_contract_plan_review', plan=plan, executable=executable)
            check(review['review']['status'] == 'draft_candidate', str(review['review']))
            qualification = review['qualification_review']
            check(qualification['status'] == 'blocked' and not qualification['generation_allowed']
                  and any(i['code'] == 'project_evidence_unverified' for i in qualification['issues']),
                  'Synthetic inputs must not qualify source evidence.')
            candidate = review['candidate']
            check(candidate['draft_generation_only'] and not candidate['deployment_approved'], 'Unexpected approval.')
            traces = {}
            for controller in candidate['project']['controllers']:
                task, = controller['tasks']
                instance, = task['instances']
                contract = instance['contract']
                feedback = contract['profile'] == 'single_drive_feedback'
                result = client.call('plc_contract_trace', contract=contract, scans=scans(task['period_ms'], feedback))
                frames = result['frames']
                drive = [frame['outputs']['drive_command'] for frame in frames]
                expected = [False, False, False, True, True, False, False, False, False, True]
                if feedback:
                    expected += [True, False]
                check(drive == expected and not result['scan_errors'], f'Unexpected drive trace: {result}')
                check(frames[-1]['outputs']['fault_latched'] == feedback, 'Unexpected feedback timeout result.')
                traces[controller['id']] = dict(period_ms=task['period_ms'], drive=drive, fault_latched=feedback)
            check(not os.path.lexists(out_dir), 'Read-only steps must not create output.')
            draft = client.call('plc_contract_generate_draft', project=candidate['project'], out_dir=str(out_dir))
        finally:
            process.stdin.close()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
    files = {p.relative_to(out_dir).as_posix() for p in out_dir.rglob('*') if p.is_file()}
    check(files == set(draft['files']) and not draft['compiled'] and not draft['deployment_approved'],
          'Unexpected artifact list or qualification.')
    for cabinet, trace in traces.items():
        folder = out_dir / cabinet
        manifest = json.loads((folder / 'draft.json').read_text(encoding='utf-8'))
        task, = json.loads((folder / 'project.json').read_text(encoding='utf-8'))['tasks']
        check(task['interval'] == f"{trace['period_ms']}ms", 'Task period mismatch.')
        check(not manifest['compiled'] and not manifest['deployment_approved'], 'Manifest claims approval.')
        st = (folder / 'Programs/MainProgram.st').read_text(encoding='utf-8')
        stop = re.search(r'StopAsserted := \(NOT (ContractInputs\.Point_[A-Za-z0-9]+)\)', st)
        check(stop and f'Permitted := ({stop[1]})' in st, 'NC contact must assert stop and healthy permit oppositely.')
        check((folder / 'IO/ContractInputs.st').is_file() and len(list((folder / 'FB').glob('*.st'))) == 1,
              'Missing ST declarations or function block.')
    return dict(qualification='blocked', candidate='draft_candidate', compiled=False, deployment_approved=False,
                out_dir=str(out_dir), traces=traces, files=sorted(files))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('out_dir', type=Path, help='New output folder; its parent must exist.')
    parser.add_argument('--server', type=Path,
                        default=Path(__file__).resolve().parents[3] / 'hub/seed/plc-kit/server.py')
    args = parser.parse_args()
    print(json.dumps(run(args.server.absolute(), args.out_dir.absolute()), indent=2))
