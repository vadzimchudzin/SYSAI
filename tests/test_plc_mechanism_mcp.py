"""Exercise versioned mechanism gates and the read-only stdio API."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SEED = Path(__file__).resolve().parents[1] / 'hub' / 'seed' / 'plc-mechanisms'
sys.path.insert(0, str(SEED))
from contracts import Catalog  # noqa: E402
sys.path.remove(str(SEED))


class MechanismContractTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.source = Path(tmp.name) / 'fixture.txt'
        self.source.write_bytes(b'Synthetic fixture, not a donor project\n')
        self.pin = dict(family='diverter', variant='fixture', revision=1)
        self.scope = dict(line_id='L1', cabinet_id='C1', controller_id='CPU1')
        role = dict(direction='input', plc_type='BOOL', polarity='high', required=True,
                    fail_state='false', meaning='Synthetic position reached')
        self.contract = dict(**self.pin, title='Synthetic gate', status='reviewed', unique=True,
                             reviewer='Fixture reviewer', review_reference='fixture-only',
                             features=[dict(id='fixture_shape', value='gate')],
                             roles=[dict(id=i, **role) for i in ('left', 'right')],
                             dependencies=[dict(id='downstream', relationship='requires_ready')],
                             behavior={k: ['Synthetic fixture clause'] for k in
                                       ('start', 'stop', 'interlocks', 'fault_reset', 'sequence', 'modes',
                                        'override_authority', 'timing')},
                             evidence=[dict(source_id='fixture', sha256=sha256(self.source.read_bytes()).hexdigest(),
                                            locator='line:1', fact='fixture_shape', value='gate',
                                            literal='Synthetic fixture, not a donor project')])
        self.contract['behavior']['reset_semantics'] = dict(standing_fault='reject_reset', run_request='no_run_request',
                                                           rearm='fresh_start_required')
        self.contract['behavior']['restart'] = dict(warm='fresh_start_after_permissives',
                                                    cold='fresh_start_after_permissives', retains_run_request=False)
        self.request = dict(**self.pin, **self.scope, instance_id='Gate1', environment='Machine Expert', language='ST',
                            features=deepcopy(self.contract['features']),
                            bindings=[dict(**self.scope, role=r, device_id='IO1', slot=1, channel=f'I{i}',
                                           direction='input', plc_type='BOOL', polarity='high')
                                      for i, r in enumerate(('left', 'right'))],
                            dependencies=[dict(**self.scope, dependency='downstream', instance_id='Conveyor1',
                                               relationship='requires_ready')])

    def check(self, status, reason=None):
        result = Catalog([self.contract], source_files={'fixture': self.source}).call('applicability', self.request)
        self.assertEqual(result['status'], status, result)
        self.assertIs(result['generation_allowed'], False)
        if reason:
            self.assertIn(reason, ' '.join(result.get('blockers', []) + result['questions']))
        return result

    def test_clean_fixture_never_authorizes_generation_or_deployment(self):
        for check in ('human_review_required', 'vendor_compile_required', 'physical_verification_required'):
            self.assertIs(self.check('needs_clarification')[check], True)
        result = self.check('needs_clarification', 'trusted sign-off')
        self.assertEqual(result['structural_status'], 'structural_candidate')
        self.assertFalse(result['review_verified'])
        self.assertEqual(set(result['verification'].values()), {'unverified'})

    def test_unknown_variant_never_falls_back(self):
        self.request['variant'] = 'Z-noria'
        self.check('needs_clarification', 'No fallback')
        result = Catalog().call('search', dict(family='noria', variant='nonexistent', features=[]))
        self.assertEqual(result['candidates'], [])
        candidates = Catalog().call('search', dict(family='noria', features=[]))['candidates']
        self.assertTrue({'ordinary', 'z'}.issubset({r['variant'] for r in candidates}))

    def test_binding_alias(self):
        self.request['bindings'][1]['channel'] = 'i0'
        self.check('blocked', 'Binding alias')

    def test_cross_cabinet_even_with_identical_controller_and_module(self):
        self.request['bindings'][0]['cabinet_id'] = 'C2'
        self.check('blocked', 'Cross-scope binding')

    def test_stale_hash_after_edit(self):
        catalog = Catalog([self.contract], source_files={'fixture': self.source})
        self.assertEqual(catalog.call('review', self.pin)['structural_status'], 'structural_candidate')
        self.source.write_bytes(b'Source changed after catalog load\n')
        self.assertEqual(catalog.call('review', self.pin)['status'], 'blocked')
        self.check('blocked', 'Stale source hash')

    def test_conflicting_evidence_wins_over_missing_binding(self):
        self.contract['evidence'].append(dict(self.contract['evidence'][0], locator='line:1', value='not-a-gate'))
        self.request['bindings'].pop()
        self.check('blocked', 'Conflicting evidence')

    def test_unsafe_restart(self):
        for restart in ({'warm': 'automatic'}, {'cold': 'automatic'}, {'retains_run_request': True}):
            with self.subTest(restart=restart):
                initial = self.contract['behavior']['restart']
                self.contract['behavior']['restart'] = dict(initial, **restart)
                self.check('blocked', 'Unsafe restart')
                self.contract['behavior']['restart'] = initial

    def test_review_label_and_arbitrary_fact_do_not_verify_signoff(self):
        self.contract['evidence'][0]['fact'] = 'unrelated_fact'
        result = self.check('needs_clarification', 'trusted sign-off')
        self.assertFalse(result['review_verified'])
        self.assertEqual(result['verification']['claim_to_source_coverage'], 'unverified')

    def test_shared_target_is_not_graph_verification_or_automatically_invalid(self):
        dep = dict(self.contract['dependencies'][0], id='other')
        self.contract['dependencies'].append(dep)
        self.request['dependencies'].append(dict(self.request['dependencies'][0], dependency='other'))
        result = self.check('needs_clarification', 'authoritative project dependency graph')
        self.assertEqual(result['structural_status'], 'structural_candidate')
        self.assertEqual(result['verification']['authoritative_dependency_graph'], 'unverified')

    def test_reset_prose_does_not_establish_safety_and_explicit_unsafe_reset_blocks(self):
        self.contract['behavior']['fault_reset'] = ['Reset issues a run request without separate start.']
        semantics = self.contract['behavior'].pop('reset_semantics')
        self.check('needs_clarification', 'Specify reset behavior')
        self.contract['behavior']['reset_semantics'] = dict(semantics, run_request='issue_run_request')
        self.check('blocked', 'Unsafe reset')

    def test_missing_signal_and_edge_requires_clarification(self):
        self.request['dependencies'] = []
        self.request['bindings'].pop()
        self.check('needs_clarification', 'Bind required role right')
        self.check('needs_clarification', 'dependency instance and relationship: downstream')

    def test_documented_feature_conflict_and_invalid_vendor_language(self):
        self.request['features'][0]['value'] = 'other'
        self.request['environment'] = 'Haiwell Happy'
        self.check('blocked', 'Conflicting feature')
        self.check('blocked', 'LD only')

    def test_stdio_advertises_and_enforces_read_only_schemas(self):
        def rpc(i, method, **params):
            return dict(jsonrpc='2.0', id=i, method=method, params=params)
        messages = [rpc(1, 'tools/list'),
                    rpc(2, 'tools/call', name='plc_mechanism_detail', arguments=self.pin),
                    rpc(3, 'tools/call', name='plc_mechanism_detail', arguments=dict(self.pin, revision=True)),
                    rpc(4, 'tools/call', name='plc_mechanism_review', arguments=dict(self.pin, reviewer='caller')),
                    rpc(5, 'tools/call', name='plc_mechanism_approve', arguments=self.pin)]
        result = subprocess.run([sys.executable, str(SEED / 'server.py')],
                                input='\n'.join(map(json.dumps, messages)), text=True,
                                capture_output=True, check=True)
        tools, unknown, wrong_type, extra_field, approve = [json.loads(x)['result'] for x in result.stdout.splitlines()]
        self.assertEqual(len(tools['tools']), 10)
        self.assertIn('plc_mechanism_implementation_plan', {t['name'] for t in tools['tools']})
        self.assertTrue(all(t['annotations']['readOnlyHint'] for t in tools['tools']))
        self.assertFalse(unknown['structuredContent']['generation_allowed'])
        self.assertEqual(unknown['structuredContent']['status'], 'needs_clarification')
        self.assertTrue(all(row['isError'] for row in (wrong_type, extra_field, approve)))


if __name__ == '__main__':
    unittest.main()
