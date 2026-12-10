"""Read and verify operator-provisioned source inventory v1.0.0."""
from collections import defaultdict
from hashlib import sha256
import json
from pathlib import Path
import re

from contracts import HASH, ID, TEXT, validate


def _object(pairs):
    mapping = {}
    for key, value in pairs:
        if key in mapping:
            raise ValueError(f'Duplicate inventory JSON key: {key}')
        mapping[key] = value
    return mapping


def _read(data):
    return json.loads(data, object_pairs_hook=_object)


def canonical_digest(bundle):
    return sha256(json.dumps(bundle, sort_keys=True, ensure_ascii=True, separators=(',', ':'),
                             allow_nan=False).encode('ascii')).hexdigest()


def _only(rows):
    matches = list(rows)
    if len(matches) != 1:
        raise ValueError('Locator missing or ambiguous in extract')
    return matches[0]


def _numbered(rows, number):
    index = int(number) - 1
    if index < 0 or index >= len(rows):
        raise ValueError('Locator out of bounds')
    return rows[index]


def _resolve(kind, extract, locator):
    if kind == 'project':
        match = re.fullmatch(r'POU (.+) (declaration|ST body line ([1-9][0-9]*))', locator)
        if match:
            name, field, line = match.groups()
            pou = _only(p for p in extract['pous'] if p['name'] == name)
            return pou[field] if line is None else _numbered(pou['body'].splitlines(), line)
    if kind == 'gpc':
        match = re.fullmatch(r'Block ([0-9]+) \((.*)\), network ([1-9][0-9]*)', locator)
        if match:
            index, name, network = match.groups()
            block = _only(b for b in extract['blocks'] if b['index'] == int(index))
            if block['name'] != name:
                raise ValueError('Block index and name disagree')
            return _numbered(block['networks'], network)
    if kind in ('docx', 'md'):
        return _only(text for label, text in extract if label == locator)
    raise ValueError(f'Unsupported {kind} locator: {locator}')


def load_inventory(path):
    """Validate all observations atomically. Missing native bytes are explicit, never promoted."""
    raw = Path(path).read_bytes()
    try:
        return _load(_read(raw), sha256(raw).hexdigest())
    except (KeyError, TypeError, AttributeError, IndexError) as exc:
        raise ValueError(f'Malformed source inventory: {exc}') from exc


def _load(bundle, bundle_hash):
    if bundle['schema_version'] != '1.0.0' or bundle['status'] != 'observed_unqualified':
        raise ValueError('Unsupported inventory version or qualification')
    if any(not isinstance(bundle[field], list) for field in ('sources', 'observations', 'haiwell_candidates', 'gaps')):
        raise ValueError('Expected inventory arrays')
    for gap in bundle['gaps']:
        validate(gap, TEXT)
    sources = {}
    for src in bundle['sources']:
        digest = src['sha256']
        validate(digest, HASH)
        validate(src['name'], TEXT)
        validate(src['kind'], ID)
        if digest in sources:
            raise ValueError(f'Duplicate inventory source: {digest}')
        if not isinstance(src['paths'], list) or not isinstance(src['coverage'], dict):
            raise ValueError('Expected source paths and coverage')
        sources[digest] = src
    cache, seen = {}, {}
    observations = []
    for index, observation in enumerate(bundle['observations']):
        digest, locator = observation['source_sha256'], observation['locator']
        validate(digest, HASH)
        validate(locator, TEXT)
        validate(observation['family'], TEXT)
        validate(observation['category'], ID)
        if observation['status'] != 'observed_unqualified':
            raise ValueError('Inventory cannot supply reviewed observations')
        if digest not in sources:
            raise ValueError(f'Missing inventory source: {digest}')
        src = sources[digest]
        if digest not in cache:
            native = None
            for label in src['paths']:
                validate(label, TEXT)
                candidate = Path(label)
                if not candidate.is_absolute() or not candidate.is_file():
                    continue
                data = candidate.read_bytes()
                if sha256(data).hexdigest() != digest or len(data) != src['bytes']:
                    raise ValueError(f'Stale native source hash: {src["name"]}')
                native = str(candidate)
            manifest = src.get('extract')
            if not manifest:
                raise ValueError(f'Missing source extract: {src["name"]}')
            validate(manifest['sha256'], HASH)
            extract_path = Path(manifest['path'])
            if not extract_path.is_absolute() or not extract_path.is_file():
                raise ValueError('Missing local extract')
            raw = extract_path.read_bytes()
            if sha256(raw).hexdigest() != manifest['sha256']:
                raise ValueError(f'Stale extract hash: {src["name"]}')
            cache[digest] = (_read(raw), native)
        extract, native = cache[digest]
        literal = observation['literal']
        signature = (digest, locator)
        if signature in seen and literal != seen[signature]:
            raise ValueError(f'Conflicting inventory locator: {locator}')
        seen[signature] = literal
        if _resolve(src['kind'], extract, locator) != literal:
            raise ValueError(f'Inventory literal mismatch: {src["name"]}: {locator}')
        observations.append({**observation, 'index': index, 'source_name': src['name'], 'source_kind': src['kind'],
                             'extract_sha256': src['extract']['sha256'],
                             'verification': ('native_and_extract_hashes_and_locator_match' if native else
                                              'extract_hash_and_locator_match_native_unavailable')})

    content_hash = canonical_digest(bundle)
    records, assigned = {}, set()

    def add(family, variant, title, indexes):
        family = family.replace(' ', '_')
        validate(family, ID)
        validate(variant, ID)
        pin = (family, variant, 1)
        if pin in records:
            raise ValueError(f'Imported variant collision: {pin}')
        items = [observations[i] for i in indexes]
        behavior = {field: [] for field in ('start', 'stop', 'interlocks', 'fault_reset', 'sequence',
                                            'modes', 'override_authority', 'timing')}
        behavior['restart'] = dict(warm='unknown', cold='unknown', retains_run_request=None)
        contract = dict(family=family, variant=variant, revision=1, title=title, status='observed',
                        unique=family in {'cooler', 'pneumatic_discharge', 'dryer_burner', 'seed_treatment_route',
                                          'specialized_equipment'},
                        features=[], roles=[], behavior=behavior, dependencies=[], evidence=[])
        records[pin] = {'contract': contract, 'source_observations': items, 'inventory_sha256': bundle_hash,
                        'inventory_gaps': bundle['gaps'], 'inventory_content_sha256': content_hash}

    for candidate in bundle['haiwell_candidates']:
        if candidate['status'] != 'observed_unqualified':
            raise ValueError('Inventory cannot supply reviewed candidates')
        family, variant, indexes = candidate['family'], candidate['id'], candidate['observation_indexes']
        validate(variant, ID)
        validate(family, TEXT)
        if not isinstance(indexes, list) or not indexes or any(type(i) is not int or i < 0 or i >= len(observations)
                                                                for i in indexes):
            raise ValueError('Invalid candidate observation indexes')
        if len(set(indexes)) != len(indexes) or assigned.intersection(indexes):
            raise ValueError('Duplicate candidate observation assignment')
        if any(observations[i]['family'] != family or observations[i]['source_kind'] != 'gpc' for i in indexes):
            raise ValueError('Candidate evidence scope mismatch')
        assigned.update(indexes)
        add(family, f'donor-{variant}', f'{variant} — Haiwell source observations', indexes)
    groups = defaultdict(list)
    for obs in observations:
        if obs['index'] in assigned:
            continue
        pou = re.match(r'POU (.+) (?:declaration|ST body line [1-9][0-9]*)$', obs['locator'])
        label = pou[1] if pou and obs['source_kind'] == 'project' else obs['source_name']
        groups[obs['family'], obs['source_sha256'], label].append(obs['index'])
    for (family, digest, label), indexes in groups.items():
        slug = re.sub(r'[^a-zA-Z0-9]+', '-', label).strip('-').lower()[:40] or 'source'
        add(family, f'donor-{slug}-{digest[:12]}', f'{label} — source observations', indexes)
    return records
