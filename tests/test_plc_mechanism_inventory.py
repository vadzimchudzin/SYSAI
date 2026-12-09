"""Inventory-v1 local verification and failure cases for the mechanism MCP."""
from copy import deepcopy
from hashlib import sha256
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
from inventory import load_inventory  # noqa: E402
sys.path.remove(str(SEED))


class InventoryTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = Path(root.name)
        self.path = self.root / 'inventory.json'
        self.native = self.root / 'sample.gpc'
        self.native.write_bytes(b'Synthetic native source fixture')
        self.extract = self.root / 'extract.json'
        self.lines = ['LD M1', 'OUT M2']
        self.extract.write_text(json.dumps({'blocks': [{'index': 4, 'name': 'Route',
                                                       'networks': [self.lines]}]}))
        digest = sha256(self.native.read_bytes()).hexdigest()
        self.bundle = dict(schema_version='1.0.0', status='observed_unqualified', gaps=['Synthetic gap'],
                           sources=[dict(sha256=digest, name=self.native.name, kind='gpc',
                                         bytes=self.native.stat().st_size, paths=[str(self.native)], coverage={},
                                         extract=dict(path=str(self.extract),
                                                      sha256=sha256(self.extract.read_bytes()).hexdigest()))],
                           observations=[dict(source_sha256=digest, locator='Block 4 (Route), network 1',
                                              category='mnemonic_network', family='noria', literal=self.lines,
                                              status='observed_unqualified')],
                           haiwell_candidates=[dict(id='route', family='noria', status='observed_unqualified',
                                                    observation_indexes=[0])])

    def write(self):
        self.path.write_text(json.dumps(self.bundle))
        return self.path

    def test_stdio_import_reads_observation_and_preserves_qualification(self):
        self.write()
        req = dict(jsonrpc='2.0', id=1, method='tools/call', params=dict(name='plc_mechanism_detail',
                   arguments=dict(family='noria', variant='donor-route', revision=1)))
        proc = subprocess.run([sys.executable, str(SEED / 'server.py'), '--inventory', str(self.path)],
                              input=json.dumps(req) + '\n', text=True, capture_output=True, check=True)
        row = json.loads(proc.stdout)['result']['structuredContent']
        self.assertEqual(row['contract']['status'], 'observed')
        self.assertEqual(row['contract']['roles'], [])
        self.assertEqual(row['source_observations'][0]['literal'], self.lines)
        self.assertEqual(row['source_observations'][0]['verification'], 'native_and_extract_hashes_and_locator_match')
        self.assertFalse(row['generation_allowed'])

    def test_invalid_inventory_collisions(self):
        initial = deepcopy(self.bundle)
        for table, message in [('sources', 'Duplicate inventory source'),
                               ('observations', 'Conflicting inventory locator'),
                               ('haiwell_candidates', 'Duplicate candidate observation assignment')]:
            with self.subTest(table=table):
                self.bundle = deepcopy(initial)
                row = deepcopy(self.bundle[table][0])
                if table == 'observations':
                    row['literal'] = ['different']
                self.bundle[table].append(row)
                with self.assertRaisesRegex(ValueError, message):
                    load_inventory(self.write())

    def test_duplicate_variant_with_distinct_observation_indexes_is_rejected(self):
        second = dict(self.bundle['observations'][0])
        self.bundle['observations'].append(second)
        candidate = dict(self.bundle['haiwell_candidates'][0], observation_indexes=[1])
        self.bundle['haiwell_candidates'].append(candidate)
        with self.assertRaisesRegex(ValueError, 'Imported variant collision'):
            load_inventory(self.write())

    def test_native_hash_mismatch_is_not_classified_as_merely_unavailable(self):
        self.native.write_bytes(b'Modified fixture')
        with self.assertRaisesRegex(ValueError, 'Stale native source hash'):
            load_inventory(self.write())

    def test_missing_source_and_native_bytes_are_distinct(self):
        self.native.unlink()
        items = next(iter(load_inventory(self.write()).values()))['source_observations']
        self.assertEqual(items[0]['verification'], 'extract_hash_and_locator_match_native_unavailable')
        self.bundle['sources'] = []
        with self.assertRaisesRegex(ValueError, 'Missing inventory source'):
            load_inventory(self.write())

    def test_bad_locator_and_stale_extract(self):
        self.bundle['observations'][0]['locator'] = 'Block 4 (Route), network 2'
        with self.assertRaisesRegex(ValueError, 'Locator out of bounds'):
            load_inventory(self.write())
        self.extract.write_bytes(self.extract.read_bytes() + b'\n')
        with self.assertRaisesRegex(ValueError, 'Stale extract hash'):
            load_inventory(self.path)

    def test_real_inventory_roundtrip_checks_all_observations(self):
        inventory = os.environ.get('SYSAI_MECHANISM_INVENTORY_TEST')
        if not inventory:
            self.skipTest('Set SYSAI_MECHANISM_INVENTORY_TEST to a provisioned evidence snapshot')
        bundled = json.loads(Path(inventory).read_bytes())
        records = load_inventory(inventory)
        catalog = Catalog(inventory=inventory)
        observed = {}
        for (family, variant, revision), record in records.items():
            args = dict(family=family, variant=variant, revision=revision)
            self.assertEqual(catalog.call('detail', args)['contract']['status'], 'observed')
            review = catalog.call('review', args)
            self.assertFalse(review['generation_allowed'])
            self.assertTrue(review['human_review_required'])
            for observation in review['source_observations']:
                index = observation['index']
                self.assertNotIn(index, observed)
                expected = bundled['observations'][index]
                self.assertEqual({k: observation[k] for k in expected}, expected)
                self.assertIn('locator_match', observation['verification'])
                observed[index] = observation
        self.assertEqual(len(observed), len(bundled['observations']))
        self.assertTrue(any('Bugry.xml' in gap for gap in bundled['gaps']))
        self.assertTrue(any(o['source_name'] == 'Bugry.project' for o in observed.values()))
        self.assertFalse(any(o['source_name'] == 'Bugry.xml' for o in observed.values()))


if __name__ == '__main__':
    unittest.main()
