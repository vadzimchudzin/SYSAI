"""Run the public demo against the checkout and the actual extracted Hub bundles."""
import json
from pathlib import Path
import subprocess
import sys

import pytest

from app.net import hub, hub_bundles


ROOT = Path(__file__).resolve().parents[1]
DEMO = ROOT / 'qa/plc-stage3/executable-demo/run_demo.py'


@pytest.mark.parametrize('bundled', [False, True], ids=['source', 'hub-bundles'])
def test_synthetic_two_cabinet_demo(tmp_path, bundled):
    command = [sys.executable, str(DEMO), str(tmp_path / 'draft')]
    if bundled:
        for name in ('plc-kit', 'plc-mechanisms'):
            for rel, data in hub.read_zip(hub_bundles.package(name)['blob']).items():
                path = tmp_path / name / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
        command += ['--server', str(tmp_path / 'plc-kit/server.py')]
    ran = subprocess.run(command, cwd=tmp_path, capture_output=True, encoding='utf-8', timeout=20)
    assert ran.returncode == 0, ran.stderr
    report = json.loads(ran.stdout)
    assert report['qualification'] == 'blocked' and report['candidate'] == 'draft_candidate'
    assert not report['compiled'] and not report['deployment_approved']
    assert {key: value['period_ms'] for key, value in report['traces'].items()} == {'CabinetA': 10, 'CabinetB': 20}
    assert report['traces']['CabinetB']['fault_latched']
    assert len(report['files']) == 12
    before = {rel: (tmp_path / 'draft' / rel).read_bytes() for rel in report['files']}
    repeated = subprocess.run(command, cwd=tmp_path, capture_output=True, encoding='utf-8', timeout=20)
    assert repeated.returncode != 0 and 'nonexistent output directory' in repeated.stderr
    assert before == {rel: (tmp_path / 'draft' / rel).read_bytes() for rel in report['files']}
