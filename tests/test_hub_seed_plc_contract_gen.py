from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'hub/seed/plc-kit'))
import plccontractgen


class DraftOutputTests(unittest.TestCase):
    def test_fresh_directory_only(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / 'draft'
            files = {'ControllerA/project.json': b'{}\n'}
            self.assertEqual(plccontractgen._write_new(files, root), tuple(files))
            with self.assertRaises(plccontractgen.DraftError):
                plccontractgen._write_new({'ControllerA/project.json': b'changed'}, root)
            self.assertEqual((root / 'ControllerA/project.json').read_bytes(), b'{}\n')

    def test_invalid_paths_are_rejected_before_writing(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / 'draft'
            for files in ({'../outside': b''}, {'A': b'', 'a': b''}, {'A': b'', 'A/B': b''}):
                with self.subTest(files=files), self.assertRaises(plccontractgen.DraftError):
                    plccontractgen._write_new(files, root)
                self.assertFalse(root.exists())


def _instance(name, feedback=False):
    family = 'bucket-elevator' if feedback else 'conveyor'
    profile = 'single_drive_feedback' if feedback else 'single_drive'
    contract = dict(schema_version='1.0.0', contract_id=name, revision=1, family=family, profile=profile,
                    origin=dict(kind='specified_policy', style=None, evidence=[], gaps=[]),
                    signals=dict(stops=['local', 'remote'], permits=['enable'], faults=['trip']),
                    policy=dict(authority='selected_start_all_stop', startup='fresh_edge_after_ready',
                                stop='immediate', fault='latch_until_reset', reset='clear_only_when_inactive',
                                permit_loss='drop_and_require_fresh_edge', mode_change='drop_and_require_fresh_edge',
                                warm_fault='retain', cold_fault='clear', run_retention='never', start_delay_ms=10,
                                feedback_timeout_ms=20 if feedback else None))
    inputs = dict(Mode='OperatingMode', Restart='RestartImage', ManualStart=name+'Manual', AutoStart=name+'Auto',
                  Reset=name+'Reset', stops=dict(local=name+'Local', remote=name+'Remote'),
                  permits=dict(enable=name+'Enable'), faults=dict(trip=name+'Trip'))
    if feedback:
        inputs['Feedback'] = name+'Feedback'
    return dict(name=name, fb_type='FB_Lift' if feedback else 'FB_Belt', contract=contract, inputs=inputs,
                results=dict(DriveCommand=name+'Drive', FaultLatched=name+'Alarm'))


def _controller(name, *instances):
    return dict(id=name, target='Machine Expert', language='ST',
                tasks=[dict(name='MAST', program='Main', period_ms=10, priority=15, instances=list(instances))])


class ContractRenderTests(unittest.TestCase):
    def test_independent_projects_order_reuse_and_builder_readback(self):
        import json
        import plcbuild
        project = dict(controllers=[_controller('CabinetB', _instance('Lift', True)),
                                    _controller('CabinetA', _instance('BeltB'), _instance('BeltA'))])
        files = plccontractgen.render(project)
        self.assertEqual(files, plccontractgen.render(project))
        self.assertEqual(files['CabinetA/Programs/Main.st'].count(b' : FB_Belt;'), 2)
        self.assertEqual(sum(p.endswith('/FB_Belt.st') for p in files), 1)
        self.assertLess(files['CabinetA/Programs/Main.st'].index(b'BeltB('),
                        files['CabinetA/Programs/Main.st'].index(b'BeltA('))
        self.assertIn(b'StopAsserted := (ContractInputs.BeltBLocal OR ContractInputs.BeltBRemote)',
                      files['CabinetA/Programs/Main.st'])
        self.assertIn(b'TimeoutMs := UDINT#20', files['CabinetB/Programs/Main.st'])
        self.assertFalse(json.loads(files['CabinetA/draft.json'])['compiled'])
        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp) / 'draft'
            plccontractgen.generate(project, out)
            for cid, fbn in [('CabinetA', 'FB_Belt'), ('CabinetB', 'FB_Lift')]:
                parsed = plcbuild.load_dir(out / cid)
                self.assertEqual({p['name'] for p in parsed.pous}, {fbn, 'Main'})
                self.assertEqual(parsed.tasks[0]['pous'], ['Main'])

    def test_reject_unsupported_targets_and_contracts_before_output(self):
        cases = [({'target': 'Haiwell Happy'}, {}, 'does not support ST'),
                 ({'language': 'LD'}, {}, 'LD draft serialization'),
                 ({}, {'stop': 'unknown'}, 'unknown_policy'),
                 ({}, {'start_delay_ms': 4294967296}, 'exceeds UDINT')]
        with tempfile.TemporaryDirectory() as temp:
            for target, policy, message in cases:
                with self.subTest(message=message):
                    inst = _instance('Belt')
                    inst['contract']['policy'].update(policy)
                    controller = _controller('CabinetA', inst) | target
                    out = Path(temp) / 'draft'
                    with self.assertRaisesRegex(plccontractgen.DraftError, message):
                        plccontractgen.generate(dict(controllers=[controller]), out)
                    self.assertFalse(out.exists())

    def test_missing_bindings_and_donor_are_rejected(self):
        inst = _instance('Belt')
        project = dict(controllers=[_controller('Cabinet', inst)])
        del inst['inputs']['stops']['remote']
        with self.assertRaisesRegex(plccontractgen.DraftError, 'remote'):
            plccontractgen.render(project)
        inst['inputs']['stops']['remote'] = 'BeltRemote'
        inst['contract']['origin']['kind'] = 'donor_candidate'
        with self.assertRaisesRegex(plccontractgen.DraftError, 'donor_unqualified'):
            plccontractgen.render(project)
