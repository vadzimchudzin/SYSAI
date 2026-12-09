"""Validate an operator-provisioned visual trace without resolving wiring conflicts."""
from hashlib import sha256
from pathlib import Path
import re
import struct

from contracts import HASH, TEXT, validate
from inventory import _read, _resolve, _only, canonical_digest


def artifact(paths, digest):
    validate(digest, HASH)
    for label in paths:
        validate(label, TEXT)
        path = Path(label)
        if path.is_absolute() and path.is_file():
            data = path.read_bytes()
            if sha256(data).hexdigest() != digest:
                raise ValueError(f'Stale scheme artifact: {path.name}')
            return data
    raise ValueError('Missing scheme artifact')


def points(values, size, count):
    if (not isinstance(values, list) or len(values) != count or
            any(type(v) is not int or not 0 <= v < size[i % 2] for i, v in enumerate(values)) or
            (count == 4 and (values[0] >= values[2] or values[1] >= values[3]))):
        raise ValueError('Invalid scheme raster coordinates')


def coverage(inventory_digest=None):
    """Independent, checked-in operator inventory pin; never derived from a submitted trace."""
    manifest = _read(Path(__file__).with_name('scheme-coverage.json').read_bytes())
    if manifest['schema_version'] != 1:
        raise ValueError('Unsupported scheme coverage manifest')
    if inventory_digest is None:
        return manifest['snapshots']
    return next((entry for entry in manifest['snapshots'] if entry['inventory_content_sha256'] == inventory_digest), None)


def load_scheme(path, inventory):
    raw = Path(path).read_bytes()
    try:
        inventory_raw = Path(inventory).read_bytes()
        pin = coverage(canonical_digest(_read(inventory_raw)))
        if not pin:
            raise ValueError('No independent coverage pin for scheme inventory snapshot')
        result = _load(_read(raw), inventory_raw, sha256(raw).hexdigest(), pin['inventory_sha256'])
        if (sorted(t['page'] for t in result['traces']) != pin['pages'] or
                result['drawing']['sha256'] != pin['drawing_sha256'] or
                result['native']['sha256'] != pin['native_sha256'] or
                result['inventory_refs'] != pin['inventory_refs']):
            raise ValueError('Scheme coverage does not match required pages, sources and observations')
        if result['scheme_trace_sha256'] != pin['trace_sha256']:
            raise ValueError('Scheme trace differs from pinned evidence snapshot')
        return result
    except (KeyError, TypeError, IndexError, AttributeError, struct.error) as exc:
        raise ValueError(f'Malformed visual trace: {exc}') from exc


def _load(trace, inventory_raw, trace_digest, original_inventory_digest):
    if (trace['schema_version'] != '1.0.0' or trace['status'] != 'observed_unqualified' or
            trace['inventory_sha256'] != original_inventory_digest):
        raise ValueError('Unsupported visual trace or inventory digest mismatch')
    inventory = _read(inventory_raw)
    for field, kind in [('drawing', 'pdf'), ('native', 'project')]:
        record = trace[field]
        source = _only(s for s in inventory['sources'] if s['sha256'] == record['sha256'])
        if source['kind'] != kind or any(source[k] != record[k] for k in ('name', 'paths')):
            raise ValueError('Visual trace source differs from inventory')
        artifact(source['paths'], source['sha256'])
        if field == 'native':
            extract = source['extract']
            code = _read(artifact([extract['path']], extract['sha256']))
    native_digest = trace['native']['sha256']
    refs = trace['inventory_refs']
    if (not isinstance(refs, list) or not refs or any(type(i) is not int or
            not 0 <= i < len(inventory['observations']) for i in refs) or len(set(refs)) != len(refs)):
        raise ValueError('Invalid trace inventory references')
    if any(inventory['observations'][i]['source_sha256'] != native_digest or
           inventory['observations'][i]['family'] != 'noria' for i in refs):
        raise ValueError('Trace inventory reference scope mismatch')
    manifest = trace['bindings_extract']
    bindings = _read(artifact([manifest['path']], manifest['sha256']))['io']
    pages, mismatch_pages, claims = set(), set(), []
    for row in trace['traces']:
        page = row['page']
        if type(page) is not int or page < 1 or page in pages or type(row['printed_sheet']) is not int or row['printed_sheet'] < 1:
            raise ValueError('Invalid or duplicate drawing page')
        pages.add(page)
        for field in ('mechanism', 'drawing_model'):
            validate(row[field], TEXT)
        raster = row['raster']
        data = artifact([raster['path']], raster['sha256'])
        if data[:16] != b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR' or list(struct.unpack('>II', data[16:24])) != raster['size']:
            raise ValueError('Invalid trace raster size')
        size = raster['size']
        validate(raster['coordinate_origin'], TEXT)
        channels = set()
        if not isinstance(row['inputs'], list) or not row['inputs']:
            raise ValueError('Missing trace inputs')
        for direction, signal in [('input', s) for s in row['inputs']] + [('output', row['command'])]:
            fields = ('native_device_path', 'native_variable', 'channel', 'st_literal')
            for field in fields:
                validate(signal[field], TEXT)
            addr = (signal['native_device_path'], signal['channel'])
            if addr in channels:
                raise ValueError('Duplicate trace channel')
            channels.add(addr)
            _only(b for b in bindings if b['direction'] == direction and b['type'] == 'BOOL' and
                  (b['path'], b['variable'], b['channel']) == (addr[0], signal['native_variable'], addr[1]))
            line = signal['st_line']
            if type(line) is not int or line < 1 or _resolve('project', code, f'POU BIND ST body line {line}').strip() != signal['st_literal']:
                raise ValueError('BIND literal mismatch')
            if direction == 'input':
                points(signal['channel_px'], size, 2)
                for field in ('device', 'drawing_role', 'terminal'):
                    if field == "terminal" and signal[field] is None:
                        continue
                    validate(signal[field], TEXT)
                role = signal['drawing_role']
                side = re.fullmatch(r'(top|bottom) local stop', role)
                lhs = signal['st_literal'].partition(':=')[0].strip()
                mismatch = bool(side and not lhs.endswith('_stop_at_' + side[1]))
                expected = 'signal_name_mismatch' if mismatch else 'matched_as_documented'
                if signal['status'] != expected:
                    raise ValueError('Trace stop-name status contradicts drawing role and native code')
                if mismatch:
                    mismatch_pages.add(page)
                    claims.append({'page': page, 'channel': signal['channel'], 'drawing_role': role,
                                   'native_variable_name': lhs, 'st_line': line})
        for field in ('command', 'power', 'local_stop'):
            validate(row[field]['path'], TEXT)
            points(row[field]['bbox_px'], size, 4)
        if not isinstance(row['gaps'], list) or not row['gaps']:
            raise ValueError('Missing visual trace gaps')
        for gap in row['gaps']:
            validate(gap, TEXT)
    if not pages:
        raise ValueError('Missing traced drawing pages')
    declared = set()
    for item in trace['contradictions']:
        if type(item['page']) is not int or item['page'] in declared:
            raise ValueError('Invalid or duplicate contradiction record')
        declared.add(item['page'])
        for field in ('native_locator', 'finding'):
            validate(item[field], TEXT)
    if declared != mismatch_pages:
        raise ValueError('Trace contradictions do not cover all observed stop-name mismatches')
    validate(trace['scope'], TEXT)
    return {**trace, 'scheme_trace_sha256': trace_digest, 'validated_stop_name_conflicts': claims}
