"""Exercise provisioned visual evidence against the real inventory."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SEED = Path(__file__).resolve().parents[1] / 'hub' / 'seed' / 'plc-mechanisms'
sys.path.insert(0, str(SEED))
from contracts import Catalog  # noqa: E402
from scheme import load_scheme  # noqa: E402
sys.path.remove(str(SEED))


class SchemeTests(unittest.TestCase):
    def setUp(self):
        self.inventory = os.environ.get('SYSAI_MECHANISM_INVENTORY_TEST')
        self.trace = os.environ.get('SYSAI_MECHANISM_SCHEME_TEST')
        if not self.inventory or not self.trace:
            self.skipTest('Provision the source inventory and scheme trace')

    def test_stdio_keeps_conflicts_and_both_sheets_visible(self):
        catalog = Catalog(inventory=self.inventory, scheme_trace=self.trace)
        candidates = catalog.call('search', dict(family='noria', features=[]))['candidates']
        pin = next({k: c[k] for k in ('family', 'variant', 'revision')} for c in candidates
                   if c['title'].startswith('Noria_class '))
        args = dict(pin, line_id='L1', cabinet_id='C1', controller_id='CPU1', instance_id='N2',
                    environment='Machine Expert', language='ST', features=[], bindings=[], dependencies=[])
        requests = [dict(jsonrpc='2.0', id=i, method='tools/call',
                         params=dict(name='plc_mechanism_' + op, arguments=payload))
                    for i, (op, payload) in enumerate((('detail', pin), ('review', pin), ('applicability', args)))]
        proc = subprocess.run([sys.executable, str(SEED / 'server.py'), '--inventory', self.inventory,
                               '--scheme-trace', self.trace], input='\n'.join(map(json.dumps, requests)) + '\n',
                              text=True, capture_output=True, check=True)
        detail, review, applicability = (json.loads(line)['result']['structuredContent']
                                         for line in proc.stdout.splitlines())
        self.assertEqual(detail['contract']['status'], 'observed')
        trace = detail['scheme_trace']
        self.assertEqual({s['page'] for s in trace['traces']}, {4, 9})
        self.assertEqual({(c['page'], c['channel']) for c in trace['validated_stop_name_conflicts']},
                         {(4, 'I16'), (4, 'I17')})
        for result in (review, applicability):
            self.assertEqual(result['status'], 'blocked')
            self.assertFalse(result['generation_allowed'])
            self.assertEqual(result['scheme_trace'], trace)
            self.assertTrue(any('I16' in msg for msg in result['blockers']))

    def test_rejects_tampered_snapshot_locator_coordinates_and_conflict_removal(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / 'trace.json'
            edits = [('digest mismatch', lambda d: d.update(inventory_sha256='0' * 64)),
                     ('BIND literal mismatch', lambda d: d['traces'][0]['inputs'][0].update(st_literal='false')),
                     ('coordinates', lambda d: d['traces'][0]['inputs'][0].update(channel_px=[-1, 0])),
                     ('do not cover', lambda d: d.update(contradictions=[])),
                     ('coverage does not match', lambda d: d.update(traces=[d['traces'][1]], contradictions=[])),
                     ('differs from pinned', lambda d: d.update(scope='Altered narrative'))]
            for message, edit in edits:
                with self.subTest(message=message):
                    data = json.loads(Path(self.trace).read_bytes())
                    edit(data)
                    path.write_text(json.dumps(data))
                    with self.assertRaisesRegex(ValueError, message):
                        load_scheme(path, self.inventory)

    def test_omitting_entire_trace_blocks_linked_donor_record(self):
        catalog = Catalog(inventory=self.inventory)
        pin = next({k: c[k] for k in ('family', 'variant', 'revision')}
                   for c in catalog.call('search', dict(family='noria', features=[]))['candidates']
                   if c['title'].startswith('Noria_class '))
        review = catalog.call('review', pin)
        self.assertEqual(review['status'], 'blocked')
        self.assertEqual(review['scheme_coverage']['status'], 'required_trace_missing')
        self.assertIn('conflicts cannot be excluded', ' '.join(review['blockers']))

    def test_reserialized_inventory_retains_coverage_but_changed_claims_do_not_match(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / 'inventory.json'
            inventory = json.loads(Path(self.inventory).read_bytes())
            path.write_text(json.dumps(inventory, sort_keys=True, separators=(',', ':')))
            for trace, expected in ((None, 'required_trace_missing'), (self.trace, 'snapshot_matches')):
                catalog = Catalog(inventory=path, scheme_trace=trace)
                pin = next({k: c[k] for k in ('family', 'variant', 'revision')}
                           for c in catalog.call('search', dict(family='noria', features=[]))['candidates']
                           if c['title'].startswith('Noria_class '))
                result = catalog.call('review', pin)
                self.assertEqual(result['status'], 'blocked')
                self.assertEqual(result['scheme_coverage']['status'], expected)
            inventory['observations'][0]['note'] = 'Changed evidence interpretation'
            path.write_text(json.dumps(inventory))
            with self.assertRaisesRegex(ValueError, 'No independent coverage pin'):
                Catalog(inventory=path, scheme_trace=self.trace)
            result = Catalog(inventory=path).call('review', pin)
            self.assertEqual(result['status'], 'blocked')
            self.assertEqual(result['scheme_coverage']['status'], 'inventory_revision_unverified')
