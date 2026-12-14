"""Private pipe from the installed synchronizer to Electron main; never a renderer API."""
import hashlib
import json
import sys
from pathlib import Path

from . import fsutil, secret, signing


def registered_agent(home: Path) -> dict | None:
    cfg = fsutil.read_json(home / 'agent.json', {}) or {}
    keys = ('agent', 'server', 'public_key')
    if not isinstance(cfg, dict) or not all(isinstance(cfg.get(k), str) and cfg[k] for k in keys):
        return None
    token = secret.load_registered(home, cfg['agent'])
    return {**{k: cfg[k] for k in keys}, 'token': token} if token else None


def registered_supply(home: Path) -> dict | None:
    cfg = fsutil.read_json(home / 'agent.json', {}) or {}
    if not isinstance(cfg, dict) or not all(isinstance(cfg.get(k), str) and cfg[k]
                                            for k in ('agent', 'server', 'public_key')):
        return None
    try:
        raw = (home / 'access.json').read_bytes()
        state = fsutil.read_json(home / 'state.json', {}) or {}
        if state.get('access_sha') != hashlib.sha256(raw).hexdigest():
            return None
        signed = json.loads(raw)
    except (OSError, ValueError, AttributeError):
        return None
    if not signing.verify(signed, cfg['public_key'], cfg.get('key_id', '')):
        return None
    doc = signed['doc']
    department = doc.get('department_id')
    workspace = doc.get('workspace')
    if (doc.get('agent') != cfg['agent'] or type(department) is not int or department < 1
            or not isinstance(workspace, dict) or workspace.get('mode') != 'supply'
            or workspace.get('capabilities') != ['invoices']):
        return None
    token = secret.load_registered(home, cfg['agent'])
    return {**{k: cfg[k] for k in ('agent', 'server', 'public_key')},
            'department_id': department, 'token': token} if token else None


if __name__ == '__main__':
    # Stdout is the private capture pipe. No arguments or environment values carry credentials.
    resolver = registered_agent if sys.argv[2:] == ['registered'] else registered_supply
    print(json.dumps(resolver(Path(sys.argv[1]))))
