"""Read-only browser adapter for the PLC mechanism MCP runtime."""
import json
import os
import subprocess
import sys
from urllib.parse import urlencode

from . import hub_bundles


class LibraryUnavailable(Exception):
    """Configured library could not be read; do not expose private diagnostics."""


def read(operation, **arguments):
    """Use the same validation and exact matching as the installed MCP tool."""
    path = os.environ.get('SYSAI_PLC_FAMILY_LIBRARY')
    if not path:
        return None
    registry = os.environ.get('SYSAI_PLC_DEEP_EVIDENCE_REGISTRY')
    if not registry:
        return None
    runtime = hub_bundles.ROOT / 'plc-mechanisms' / 'server.py'
    request = {'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call',
               'params': {'name': 'plc_mechanism_' + operation, 'arguments': arguments}}
    try:
        process = subprocess.run([sys.executable, str(runtime), '--family-library', path,
                                  '--deep-evidence-registry', registry],
                                 input=json.dumps(request) + '\n', text=True, cwd=runtime.parent,
                                 stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=30, check=True)
        result = json.loads(process.stdout)['result']
        if result.get('isError') or not isinstance(result.get('structuredContent'), dict):
            raise LibraryUnavailable
        return result['structuredContent']
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        raise LibraryUnavailable from exc


def detail_url(family, revision, variant):
    return '/hub/plc-library?' + urlencode(dict(family=family, revision=revision, variant=variant))
