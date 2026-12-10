"""Read-only PLC mechanism catalog over MCP stdio."""
import argparse
import json
from pathlib import Path
import sys

from contracts import Catalog, SCHEMAS as CONTRACT_SCHEMAS
from family_library import SCHEMAS as FAMILY_SCHEMAS

from implementation_plan import CHOICE_REQUEST, REQUEST as IMPLEMENTATION_REQUEST

SCHEMAS = {**CONTRACT_SCHEMAS, **FAMILY_SCHEMAS, 'implementation_plan': IMPLEMENTATION_REQUEST,
           'implementation_choices': CHOICE_REQUEST}

PREFIX = 'plc_mechanism_'
DESCRIPTIONS = {
    'implementation_choices': 'List exact reviewed style choices for a specific project, mechanism and PLC.',
    'implementation_plan': 'Resolve an exact reviewed style as a local draft candidate, without authorization to deploy.',
    'family_list': 'List observed family style variants without selecting one.',
    'style_detail': 'Read an exact source-observed style revision.',
    'style_review': 'Compare exact style constraints without engineering approval.',
    'search': 'Compare documented features without selecting a substitute variant.',
    'observation': 'Read an exact project and mechanism source instance. Evidence is unqualified.',
    'detail': 'Read an exact family, variant and revision.',
    'review': 'Inspect evidence and review readiness without approving a contract.',
    'applicability': 'Check scoped signal bindings, dependencies and contract readiness without generating code.',
}


def handle(catalog, msg):
    response = {'jsonrpc': '2.0', 'id': msg.get('id') if isinstance(msg, dict) else None}

    def error(code, message):
        return {**response, 'error': {'code': code, 'message': message}}

    if not isinstance(msg, dict) or msg.get('jsonrpc') != '2.0' or not isinstance(msg.get('method'), str):
        return error(-32600, 'Invalid Request')
    if 'id' not in msg:
        return None
    method, params = msg['method'], msg.get('params', {})
    if not isinstance(params, dict):
        return error(-32602, 'Expected object params')
    if method == 'initialize':
        version = params.get('protocolVersion')
        result = {'protocolVersion': version if version in ('2024-11-05', '2025-03-26', '2025-06-18') else '2025-03-26',
                  'capabilities': {'tools': {}}, 'serverInfo': {'name': 'plc-mechanisms', 'version': '1.1.0'}}
    elif method == 'ping':
        result = {}
    elif method == 'tools/list':
        result = {'tools': [{'name': PREFIX + op, 'description': DESCRIPTIONS[op], 'inputSchema': schema,
                             'annotations': {'readOnlyHint': True}} for op, schema in SCHEMAS.items()]}
    elif method == 'tools/call':
        name = params.get('name')
        op = name[len(PREFIX):] if isinstance(name, str) and name.startswith(PREFIX) else None
        try:
            if op not in SCHEMAS:
                raise ValueError('Unknown tool')
            data = catalog.call(op, params.get('arguments', {}))
        except ValueError as exc:
            result = {'isError': True, 'content': [{'type': 'text', 'text': str(exc)}]}
        else:
            result = {'content': [{'type': 'text', 'text': json.dumps(data, ensure_ascii=False)}],
                      'structuredContent': data}
    else:
        return error(-32601, 'Method not found')
    return {**response, 'result': result}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source-map', type=Path, help='Trusted local JSON mapping source IDs to absolute artifact paths')
    parser.add_argument('--inventory', type=Path, help='Trusted operator source inventory v1.0.0')
    parser.add_argument('--scheme-trace', type=Path, help='Operator visual trace pinned to --inventory')
    parser.add_argument('--behavior-evidence', type=Path, help='Operator-provisioned pinned behavior observation')
    parser.add_argument('--deep-evidence-registry', type=Path, help='Operator registry pinning private project evidence')
    parser.add_argument('--family-library', type=Path, help='Operator-provisioned family synthesis')
    parser.add_argument('--implementation-registry', type=Path, help='Trusted local implementation registry')
    parser.add_argument('--implementation-registry-sha256', help='Expected raw-byte SHA-256 of the trusted registry')
    options = parser.parse_args()
    try:
        sources = json.loads(options.source_map.read_text(encoding='utf-8')) if options.source_map else {}
        if not isinstance(sources, dict) or any(not isinstance(p, str) or not Path(p).is_absolute()
                                                for p in sources.values()):
            raise ValueError('Expected a source ID to absolute artifact path mapping')
        catalog = Catalog(source_files=sources, inventory=options.inventory, scheme_trace=options.scheme_trace,
                          behavior_evidence=options.behavior_evidence,
                          deep_evidence_registry=options.deep_evidence_registry, family_library=options.family_library,
                          implementation_registry=options.implementation_registry,
                          implementation_registry_sha256=options.implementation_registry_sha256)
    except (OSError, ValueError) as exc:
        parser.exit(2, f'Cannot load mechanism catalog: {exc}\n')
    for line in sys.stdin:
        try:
            msg = json.loads(line)
        except ValueError:
            reply = {'jsonrpc': '2.0', 'id': None, 'error': {'code': -32700, 'message': 'Parse error'}}
        else:
            reply = handle(catalog, msg)
        if reply is not None:
            print(json.dumps(reply, ensure_ascii=True), flush=True)


if __name__ == '__main__':
    main()
