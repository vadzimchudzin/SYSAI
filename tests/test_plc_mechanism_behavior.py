import os
from pathlib import Path
import sys
import tempfile
import unittest

SEED = Path(__file__).resolve().parents[1] / 'hub' / 'seed' / 'plc-mechanisms'
sys.path.insert(0, str(SEED))
from contracts import Catalog  # noqa: E402
from behavior import load_behavior as _load_behavior  # noqa: E402,F401
sys.path.remove(str(SEED))


class BehaviorEvidenceTests(unittest.TestCase):
    def test_pinned_observation_is_not_a_contract_or_an_approval(self):
        inventory = os.getenv('SYSAI_MECHANISM_INVENTORY_TEST')
        behavior = os.getenv('SYSAI_MECHANISM_BEHAVIOR_TEST')
        if not inventory or not behavior:
            self.skipTest('Provision inventory and behavior observations')
        catalog = Catalog(inventory=inventory, behavior_evidence=behavior)
        args = next({k: r[k] for k in ('family', 'variant', 'revision')}
                    for r in catalog.call('search', {'family': 'noria', 'features': []})['candidates']
                    if r['title'].startswith('Noria_class '))
        detail = catalog.call('detail', args)
        self.assertFalse(detail['generation_allowed'])
        self.assertFalse(detail['behavior_evidence']['complete_behavior_contract'])
        self.assertEqual(len(detail['behavior_evidence']['evidence']), 91)
        self.assertEqual(len(detail['behavior_evidence']['rules']), 9)
        self.assertEqual(catalog.call('review', args)['status'], 'blocked')
        with tempfile.TemporaryDirectory() as tmp:
            changed = Path(tmp) / 'changed.json'
            changed.write_bytes(Path(behavior).read_bytes() + b'\n')
            with self.assertRaisesRegex(ValueError, 'Unpinned behavior'):
                Catalog(inventory=inventory, behavior_evidence=changed)
