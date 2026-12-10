"""Lossless source form for the reviewed Machine Expert typed LD subset.

Within `{LD}`, the version marker introduces ordered JSON networks, not ST.
Only unconditional standalone FB boxes and normal BOOL feedback-sample coils
are expressible here. Both formal pin arrays and bound output slots are
ordered (null is an unconnected output); optional EN/ENO flags are explicit.
This is a plc-kit source form for the native .project writer, not vendor import
syntax. Unsupported network types are never reduced to an empty rung.
"""

import json
import re


MARKER = '@ME-TYPED-LD 1'
_NAME = r'[A-Za-z][A-Za-z0-9_]{0,62}'
_REF = re.compile(rf'{_NAME}(?:\.{_NAME})?')
_ID = re.compile(_NAME)
_UINT = re.compile(r'UDINT#(0|[1-9][0-9]{0,9})')
_TYPES = {'BOOL', 'USINT', 'UDINT'}
_BOX_KEYS = {'type', 'instance', 'instance_type', 'call', 'inputs', 'pins', 'pin_types',
             'outputs', 'output_types', 'out_pins', 'out_pin_types', 'bits', 'en', 'eno'}


class TypedLDError(ValueError):
    pass


def is_typed(text):
    return isinstance(text, str) and text.lstrip().startswith('@ME-TYPED-LD')


def _is(pattern, value):
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def _expr(node, datatype, depth=0):
    if not isinstance(node, (tuple, list)) or not 2 <= len(node) <= 3 or depth > 16:
        raise TypedLDError('Invalid typed LD operand tree')
    kind, arg = node[:2]
    if datatype == 'BOOL' and len(node) == 2:
        if kind == 'const' and type(arg) is bool:
            return kind, arg
        if kind in ('var', 'not') and _is(_REF, arg) and arg.upper() not in ('TRUE', 'FALSE'):
            return kind, arg
        if kind in ('and', 'or') and isinstance(arg, (list, tuple)) and arg:
            children = [_expr(child, datatype, depth + 1) for child in arg]
            return children[0] if len(children) == 1 else (kind, children)
    if kind == 'value' and len(node) == 3 and datatype != 'BOOL' and node[2] == datatype:
        literal = _UINT.fullmatch(arg) if isinstance(arg, str) else None
        if _is(_REF, arg) or (datatype == 'UDINT' and literal and int(literal[1]) <= 4294967295):
            return kind, arg, datatype
    raise TypedLDError(f'Invalid {datatype} typed LD operand')


def _formal(pins, types):
    if (not isinstance(pins, list) or not isinstance(types, list) or len(pins) != len(types)
            or any(not _is(_ID, pin) for pin in pins)
            or len({pin.lower() for pin in pins}) != len(pins)
            or any(not isinstance(typ, str) or typ not in _TYPES for typ in types)):
        raise TypedLDError('Invalid typed LD formal pins')


def _call(call):
    if (not isinstance(call, (tuple, list)) or len(call) != 2 or call[0] != 'box'
            or not isinstance(call[1], dict) or call[1].keys() != _BOX_KEYS):
        raise TypedLDError('Expected an exact typed LD FB box')
    s = dict(call[1])
    if (s['call'] != 'FunctionBlock' or not _is(_ID, s['type']) or not _is(_ID, s['instance'])
            or s['instance_type'] != s['type'] or s['en'] is not False or s['eno'] is not False
            or type(s['bits']) is not int or s['bits'] != 0):
        raise TypedLDError('Typed LD requires a standalone FB with EN/ENO absent and normal flags')
    _formal(s['pins'], s['pin_types'])
    _formal(s['out_pins'], s['out_pin_types'])
    if not isinstance(s['inputs'], list) or len(s['inputs']) != len(s['pins']):
        raise TypedLDError('Missing or extra typed LD input connection')
    s['inputs'] = [_expr(expr, typ) for expr, typ in zip(s['inputs'], s['pin_types'])]
    if (not isinstance(s['outputs'], list) or not isinstance(s['output_types'], list)
            or not len(s['outputs']) == len(s['output_types']) == len(s['out_pins'])):
        raise TypedLDError('Missing or extra typed LD output slot')
    for destination, actual, formal in zip(s['outputs'], s['output_types'], s['out_pin_types']):
        if destination is None and actual == '':
            continue
        if actual != formal or not _is(_REF, destination):
            raise TypedLDError('Invalid typed LD output connection')
    return 'box', s


def _networks(rows):
    if not isinstance(rows, list) or not rows:
        raise TypedLDError('Expected nonempty typed LD network list')
    result = []
    for row in rows:
        if not isinstance(row, dict):
            raise TypedLDError('Invalid typed LD network')
        if row.keys() == {'call', 'coils'} and row['coils'] == []:
            result.append({'call': _call(row['call']), 'coils': []})
        elif (row.keys() == {'coils'} and isinstance(row['coils'], list) and len(row['coils']) == 1
              and isinstance(coil := row['coils'][0], dict) and coil.keys() == {'var', 'expr'}
              and _is(_ID, coil['var'])):
            expr = _expr(coil['expr'], 'BOOL')
            if expr[0] not in ('var', 'not'):
                raise TypedLDError('Expected one BOOL contact for the sample coil')
            result.append({'coils': [{'var': coil['var'], 'expr': expr}]})
        else:
            raise TypedLDError('Expected one standalone FB or one BOOL sample coil per LD network')
    return result


def dumps(rows):
    return MARKER + '\n' + json.dumps(_networks(rows), indent=2, sort_keys=True, ensure_ascii=True)


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise TypedLDError('Duplicate typed LD JSON field')
    return obj


def loads(text):
    marker, _, payload = text.strip().partition('\n')
    if marker.strip() != MARKER:
        raise TypedLDError('Unsupported typed LD source version')
    try:
        return _networks(json.loads(payload, object_pairs_hook=_unique))
    except (json.JSONDecodeError, RecursionError) as exc:
        raise TypedLDError('Invalid typed LD source') from exc


def from_readback(rows):
    """Project the `meld.read()` subset to source, refusing lossy conversions."""
    if not any('id' in row for row in rows):
        return _networks(rows)
    nets = []
    plain_keys = {'id', 'comment', 'title', 'label', 'out_commented', 'coils'}
    for row in rows:
        if (row.keys() - (plain_keys | {'call'}) or
                any(row.get(k) for k in ('title', 'comment', 'label', 'out_commented'))):
            raise TypedLDError('Typed LD cannot represent modified network metadata')
        if 'call' in row:
            box, spec = row['call']
            outputs = [dest or None for dest in spec['outputs']]
            nets.append({'call': (box, dict(spec, outputs=outputs)), 'coils': row['coils']})
        else:
            if any(c['type'] != 'BOOL' or c['flags'] or c['negated'] or c['comment'] or c['symbol_comment']
                   for c in row['coils']):
                raise TypedLDError('Not a normal BOOL sample coil')
            nets.append({'coils': [{k: c[k] for k in ('var', 'expr')} for c in row['coils']]})
    return _networks(nets)


def native_signature(body):
    """Ordered native fields, ignoring only relocation of object/rail numbers.

    Preserve rail aliasing (renumber by first encounter), collection order,
    flags, operands, and nested pin arrays. Unknown additional fields remain
    visible to readback verification rather than disappearing via the LD IR.
    """
    import mearchive as M

    ids = {}
    rails = {}

    def key(ctype):
        return (ctype or '').strip('{}').lower()

    def walk(value):
        if isinstance(value, M.Obj):
            fields = []
            for name, (fmt, ctype), content in zip(value.names, value.tags, value.values):
                if name in ('BranchCounter', 'Id', 'VarId'):
                    if name == 'BranchCounter':
                        continue
                    mapping = ids if name == 'Id' else rails
                    content = mapping.setdefault(content, len(mapping))
                fields.append((name, fmt, key(ctype), walk(content)))
            return value.type_guid, tuple(fields)
        if isinstance(value, M.Coll):
            # Element tags in an empty list are not used by the archive; the
            # list format and values still participate in the comparison.
            return value.fmt, key(value.ctype), tuple(walk(item) for item in value)
        if isinstance(value, M.Prim):
            return value.value
        return value

    return walk(body)
