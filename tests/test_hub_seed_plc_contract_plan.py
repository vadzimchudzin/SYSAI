from copy import deepcopy
import unittest
from unittest.mock import patch

from test_hub_seed_plc_contract_gen import _instance
import plccontractgen
import plccontractplan
import plcmechanisms


class Catalog:
    def __init__(self, plan):
        self.roles = {}
        for instance in plan['instances']:
            self.roles[instance['contract']['variant']] = [
                dict(id=b['role'], direction='input' if b['access'] == 'read' else 'output',
                     plc_type='BOOL', polarity='high', required=True)
                for b in instance['bindings']]

    def call(self, operation, pin):
        if operation == 'detail':
            return {'contract': dict(unique=False, features=[], dependencies=[], roles=self.roles[pin['variant']])}
        if operation == 'style_review':
            return dict(status='blocked', blockers=['Original source gap'])
        return dict(status='blocked', blockers=['Source drawings not provisioned'])


def fixture():
    plan = dict(schema_version=1, project_id='Demo', controllers=[], points=[], instances=[],
                resources=[], links=[], dependencies=[])
    executable = dict(schema_version=1, project_id='Demo', controllers=[], instances=[])
    for n, (cid, iid) in enumerate((('CtrlA', 'Belt'), ('CtrlB', 'Lift'))):
        inst = _instance(iid, bool(n))
        plan['controllers'].append(dict(controller=cid, cabinet=f'Cab{n}', line=f'Line{n}'))
        executable['controllers'].append(dict(id=cid, target='Machine Expert', language='ST',
            tasks=[dict(name=f'Task{n}', program=f'Main{n}', priority=1, period_ms=10)]))
        pin = dict(family=inst['contract']['family'], variant=iid, revision=1)
        row = dict(id=iid, controller=cid.lower(), contract=pin, bindings=[],
                   style=dict(**pin, environment='Machine Expert', language='ST', features=[]))
        plan['instances'].append(row)

        def bound(role, bit, access='read'):
            pid = iid + '_' + role
            area = 'I' if access == 'read' else 'Q'
            plan['points'].append(dict(id=pid, controller=cid, address=f'%{area}X0.{bit}',
                direction='input' if access == 'read' else 'output', plc_type='BOOL', polarity='high'))
            row['bindings'].append(dict(role=role, point=pid, access=access))
            return dict(role=role)

        inputs = dict(Mode=dict(offline='OperatingMode'), Restart=dict(offline='RestartImage'),
                      ManualStart=bound('Start', 0), AutoStart=dict(offline='AutoCommand'),
                      Reset=dict(offline='ResetCommand'), stops=dict(local=bound('Stop', 1),
                      remote=dict(offline='SecondaryStop')), permits=dict(enable=bound('Permit', 2)),
                      faults=dict(trip=bound('Trip', 3)))
        if n:
            inputs['Feedback'] = bound('Feedback', 4)
        executable['instances'].append(dict(id=iid, task=f'Task{n}', fb_type=inst['fb_type'],
            contract=inst['contract'], inputs=inputs,
            results=dict(DriveCommand=bound('Drive', 0, 'write'), FaultLatched=dict(offline='FaultAlarm'))))
    return plan, executable


class BridgeTests(unittest.TestCase):
    def setUp(self):
        self.plan, self.spec = fixture()
        module, _ = plcmechanisms._api()
        self.api = module, Catalog(self.plan)

    def build(self):
        return plccontractplan.build_draft(self.plan, self.spec, api=self.api)

    def blocked(self, expected):
        report = self.build()
        self.assertEqual(report['review']['status'], 'blocked')
        self.assertIsNone(report['candidate'])
        self.assertIn(expected, str(report['review']['issues']))
        self.assertFalse(report['qualification_review']['generation_allowed'])

    def explicit_semantics(self):
        declarations = {p['id']: dict(kind='logical_asserted') for p in self.plan['points']
                        if p['direction'] == 'input'}
        self.spec['source_semantics'] = declarations
        return declarations

    def test_electrical_polarity_is_explicit_and_must_be_known(self):
        declarations = self.explicit_semantics()
        declarations['Belt_Stop'] = dict(kind='electrical_level', active_when='active_low')
        self.blocked('must agree with documented point polarity')
        point = next(p for p in self.plan['points'] if p['id'] == 'Belt_Stop')
        point['polarity'] = 'unknown'
        self.blocked('requires known point polarity')
        del declarations['Belt_Stop']
        self.blocked('must cover exactly')

    def test_nc_no_normalize_to_same_assertions(self):
        declarations = self.explicit_semantics()
        for pid, polarity in [('Belt_Stop', 'low'), ('Belt_Permit', 'high'), ('Belt_Trip', 'low')]:
            point = next(p for p in self.plan['points'] if p['id'] == pid)
            point['polarity'] = polarity
            role = pid.split('_')[1]
            next(r for r in self.api[1].roles['Belt'] if r['id'] == role)['polarity'] = polarity
            declarations[pid] = dict(kind='electrical_level', active_when='active_' + polarity)
        report = self.build()
        self.assertEqual(report['review']['status'], 'draft_candidate', report['review']['issues'])
        candidate = report['candidate']
        inputs = candidate['project']['controllers'][0]['tasks'][0]['instances'][0]['inputs']
        rendered = plccontractgen.render(candidate['project'])['CtrlA/Programs/Main0.st'].decode()
        for binding, expected in [(inputs['stops']['local'], True), (inputs['permits']['enable'], False),
                                  (inputs['faults']['trip'], True)]:
            self.assertIs(binding['invert'], expected)
            for asserted in (False, True):
                electrical = asserted ^ expected
                self.assertEqual(electrical ^ binding['invert'], asserted)
            signal = candidate['provenance']['CtrlA']['signals'][binding['symbol'].lower()]
            self.assertEqual(signal['physical_mapping'], 'unresolved')
            self.assertEqual(signal['effective_polarity'], 'active_low' if expected else 'active_high')
            self.assertIn(('NOT ' if expected else '') + 'ContractInputs.' + binding['symbol'], rendered)

    def test_contradictory_alias_still_blocked_after_normalization(self):
        declarations = self.explicit_semantics()
        point = next(p for p in self.plan['points'] if p['id'] == 'Belt_Permit')
        point['polarity'] = 'low'
        self.plan['instances'][0]['bindings'][1]['point'] = 'Belt_Permit'
        for role in self.api[1].roles['Belt']:
            if role['id'] in ('Stop', 'Permit'):
                role['polarity'] = 'low'
        del declarations['Belt_Stop']
        declarations['Belt_Permit'] = dict(kind='electrical_level', active_when='active_low')
        self.blocked('contradictory logical bindings')

    def test_shared_nc_contact_stop_and_healthy_permit(self):
        declarations = self.explicit_semantics()
        row = self.plan['instances'][0]
        row['bindings'][1]['point'] = 'Belt_Permit'
        point = next(p for p in self.plan['points'] if p['id'] == 'Belt_Permit')
        point['polarity'] = 'low'
        for role in self.api[1].roles['Belt']:
            if role['id'] in ('Stop', 'Permit'):
                role['polarity'] = 'low'
        del declarations['Belt_Stop']
        declarations['Belt_Permit'] = dict(kind='electrical_level', active_when='active_low')
        override = dict(instance='Belt', role='Permit', assertion='inactive')
        self.spec['binding_semantics'] = [override]
        report = self.build()
        self.assertEqual('draft_candidate', report['review']['status'], report['review']['issues'])
        candidate = report['candidate']
        project = candidate['project']
        inputs = project['controllers'][0]['tasks'][0]['instances'][0]['inputs']
        stop, permit = inputs['stops']['local'], inputs['permits']['enable']
        self.assertEqual(stop['symbol'], permit['symbol'])
        self.assertTrue(stop['invert'])
        self.assertFalse(permit['invert'])
        for level in (False, True):
            self.assertEqual((not level, level), (level ^ stop['invert'], level ^ permit['invert']))
        text = plccontractgen.render(project)['CtrlA/Programs/Main0.st'].decode()
        self.assertIn('StopAsserted := (NOT ContractInputs.' + stop['symbol'], text)
        self.assertIn('Permitted := (ContractInputs.' + permit['symbol'], text)
        provenance = candidate['provenance']['CtrlA']['signals'][stop['symbol'].lower()]
        self.assertEqual('unresolved', provenance['physical_mapping'])
        self.assertEqual([('active_low', False), ('active_high', True)],
                         [(u['effective_polarity'], u['assertion_explicit']) for u in provenance['uses']])
        override['assertion'] = 'active'
        self.blocked('contradictory logical bindings')

    def test_binding_semantics_rejects_invalid_or_ambiguous_overrides(self):
        declarations = self.explicit_semantics()
        override = dict(instance='Belt', role='Stop', assertion='inactive')
        cases = [([override], 'requires an electrical BOOL input'),
                 ([override | {'instance': 'belt'}], 'unknown exact plan binding'),
                 ([override | {'role': 'Missing'}], 'unknown exact plan binding'),
                 ([override | {'role': 'Drive'}], 'requires an electrical BOOL input'),
                 ([override | {'assertion': 'NC'}], 'active or inactive assertion'),
                 ([override | {'point': 'Belt_Stop'}], 'Expected exactly these fields'),
                 ({}, 'must be a list')]
        for entries, error in cases:
            with self.subTest(entries=entries):
                self.spec['binding_semantics'] = entries
                self.blocked(error)
        declarations['Belt_Stop'] = dict(kind='electrical_level', active_when='active_high')
        self.spec['binding_semantics'] = [override, override]
        self.blocked('duplicate binding_semantics override')

    def test_legacy_review_unchanged(self):
        expected = plcmechanisms.review(self.plan, api=self.api)
        report = plccontractplan.build_draft(self.plan, api=self.api)
        self.assertEqual(expected, report['qualification_review'])
        self.assertEqual('not_requested', report['review']['status'])
        self.assertIsNone(report['candidate'])

    def test_two_independent_controllers_preserve_gap_and_source_identity(self):
        original = deepcopy((self.plan, self.spec))
        with patch.object(plccontractgen, '_write_new', side_effect=AssertionError('write forbidden')):
            report = self.build()
        self.assertEqual(original, (self.plan, self.spec))
        self.assertEqual(report, self.build())
        self.assertEqual('draft_candidate', report['review']['status'])
        self.assertEqual('blocked', report['qualification_review']['status'])
        self.assertIn('Original source gap', str(report['qualification_review']))
        self.assertFalse(report['review']['generation_allowed'])
        candidate = report['candidate']
        self.assertTrue(candidate['draft_generation_only'])
        files = plccontractgen.render(candidate['project'])
        self.assertIn('CtrlA/Programs/Main0.st', files)
        self.assertIn('CtrlB/Programs/Main1.st', files)
        self.assertFalse(any(b'%IX' in v or b'%QX' in v for v in files.values()))
        for cid, iid, cabinet in [('CtrlA', 'Belt', 'Cab0'), ('CtrlB', 'Lift', 'Cab1')]:
            provenance = candidate['provenance'][cid]
            self.assertEqual(cabinet, provenance['scope']['cabinet'])
            drive = next(p for p in provenance['signals'].values() if p.get('point_id') == iid+'_Drive')
            self.assertEqual('%QX0.0', drive['source_address'])
            self.assertEqual(cid.lower(), drive['identity']['controller'])
            self.assertEqual([dict(instance=iid, pin='DriveCommand', role='Drive')], drive['uses'])

    def test_aliases_group_by_point_identity_not_by_role(self):
        row = self.plan['instances'][0]
        row['bindings'].append(dict(role='Secondary', point='BELT_STOP', access='read'))
        self.api = self.api[0], Catalog(self.plan)
        self.spec['instances'][0]['inputs']['stops']['remote'] = dict(role='Secondary')
        report = self.build()
        self.assertEqual('draft_candidate', report['review']['status'])
        candidate = report['candidate']
        instance = candidate['project']['controllers'][0]['tasks'][0]['instances'][0]
        signals = instance['inputs']['stops']
        self.assertEqual(signals['local'], signals['remote'])
        uses = candidate['provenance']['CtrlA']['signals'][signals['local'].lower()]['uses']
        self.assertEqual(['Stop', 'Secondary'], [use['role'] for use in uses])

    def test_unavailable_pinned_catalog_does_not_qualify_explicit_draft(self):
        report = plccontractplan.build_draft(self.plan, self.spec)
        self.assertEqual('blocked', report['qualification_review']['status'])
        self.assertIn('undeclared_role', str(report['qualification_review']['issues']))
        self.assertEqual('draft_candidate', report['review']['status'])
        self.assertFalse(report['candidate']['deployment_approved'])

    def test_remote_io_despite_same_address(self):
        self.plan['instances'][0]['bindings'][0]['point'] = 'Lift_Start'
        self.blocked('remote_io_binding')

    def test_duplicate_writer_and_overlapping_address(self):
        self.plan['instances'][0]['bindings'].append(dict(role='Writer', point='BELT_Drive', access='write'))
        self.blocked('multiple_writers')
        self.plan['points'].append(self.plan['points'][-1] | {'id': 'Duplicate'})
        self.blocked('duplicate_address')

    def test_one_plan_writer_cannot_become_two_executable_writers(self):
        self.spec['instances'][0]['results']['FaultLatched'] = dict(role='Drive')
        self.blocked('duplicate output writer')

    def test_missing_or_unmapped_bindings(self):
        self.spec['instances'][1]['inputs']['Feedback'] = dict(offline='SyntheticFeedback')
        self.blocked('critical pin requires an actual plan binding')
        self.spec['instances'][1]['inputs']['Feedback'] = dict(role='Feedback')
        self.spec['instances'][0]['inputs']['ManualStart'] = dict(offline='MissingStart')
        self.blocked('unmapped plan roles: Start')

    def test_source_type_direction_and_contradiction(self):
        self.spec['instances'][0]['inputs']['ManualStart'] = dict(role='Drive')
        self.blocked('type, direction or access mismatch')
        inputs = self.spec['instances'][0]['inputs']
        inputs['ManualStart'] = dict(role='Start')
        self.plan['instances'][0]['bindings'][1]['point'] = 'Belt_Permit'
        self.blocked('contradictory logical bindings')

    def test_target_language_and_scope(self):
        c = self.spec['controllers'][0]
        c['target'] = 'Haiwell Happy'
        self.blocked('target/language disagrees')
        del self.plan['instances'][0]['style']
        self.blocked('does not support ST')
        c['language'] = 'LD'
        self.blocked('LD draft serialization is unavailable')
        c.update(target='Machine Expert', language='ST')
        self.spec['instances'][0]['task'] = 'Task1'
        self.blocked('owning controller CtrlA')

    def test_transport_not_inferred_from_documentary_link(self):
        self.plan['links'].append(dict(id='NetworkLink', source='CtrlA', target='CtrlB', reference='Drawing'))
        self.blocked('unsupported_transport_or_coordination')

    def test_requires_explicit_complete_policy(self):
        self.spec['instances'][0]['contract']['policy']['stop'] = 'unknown'
        self.blocked('unknown_policy')
        self.spec['instances'].pop()
        self.blocked('cover every plan instance exactly')

    def test_project_pin_and_missing_mandatory_roles(self):
        self.spec['project_id'] = 'AnotherProject'
        self.blocked('must pin this project')
        self.spec['project_id'] = 'Demo'
        self.plan['instances'][0]['bindings'].pop(0)
        self.blocked('missing_role')


if __name__ == '__main__':
    unittest.main()
