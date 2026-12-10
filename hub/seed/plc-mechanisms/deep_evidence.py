"""Read operator-pinned, unqualified observations without interpreting PLC execution."""
from hashlib import file_digest, sha256
import json
from pathlib import Path
import re

from contracts import HASH, ID, INSTANCE_ID, KEY, TEXT, obj, validate, key
from inventory import _object, canonical_digest


def _invalid_constant(_):
    raise ValueError('Non-finite number in deep evidence')


def _read(raw):
    try:
        value = json.loads(raw, object_pairs_hook=_object, parse_constant=_invalid_constant)
    except (UnicodeError, ValueError, RecursionError):
        raise ValueError('Invalid deep evidence JSON') from None
    # JSON overflow, for example 1e400, is not handled by parse_constant.
    try:
        json.dumps(value, allow_nan=False)
    except (ValueError, RecursionError):
        raise ValueError('Unsupported deep evidence JSON value') from None
    return value


SCHEMA = _read(Path(__file__).with_name('deep-evidence.schema.json').read_bytes())


def _matches(value, schema):
    """Subset used by the distributed schema, without external runtime dependencies."""
    if 'anyOf' in schema:
        return any(_matches(value, branch) for branch in schema['anyOf'])
    if 'const' in schema:
        return value == schema['const']
    if 'enum' in schema:
        return value in schema['enum']
    kind = schema['type']
    if kind == 'string':
        return isinstance(value, str) and re.search(schema['pattern'], value) is not None
    if kind == 'array':
        return (isinstance(value, list) and len(value) >= schema['minItems'] and
                all(_matches(item, schema['items']) for item in value))
    if kind == 'object':
        return (isinstance(value, dict) and len(value) >= schema.get('minProperties', 0) and
                all(field in value and _matches(value[field], schema['properties'][field])
                    for field in schema.get('required', [])))
    raise ValueError('Unsupported deep evidence schema')


def _index(rows, field):
    result = {}
    for row in rows:
        if row[field] in result:
            raise ValueError(f'Duplicate deep evidence {field}')
        result[row[field]] = row
    return result


def _path(name):
    if not isinstance(name, str) or not Path(name).is_absolute():
        raise ValueError('Deep evidence registry requires absolute operator paths')
    return Path(name)


def _digest(path):
    try:
        with _path(path).open('rb') as stream:
            return file_digest(stream, 'sha256').hexdigest()
    except OSError:
        raise ValueError('Unavailable deep evidence source') from None


def _load_project(pin):
    if not isinstance(pin, dict) or set(pin) != {'project_id', 'path', 'sha256', 'source_paths'}:
        raise ValueError('Invalid deep evidence project pin')
    validate(pin['project_id'], ID)
    validate(pin['sha256'], HASH)
    try:
        raw = _path(pin['path']).read_bytes()
    except OSError:
        raise ValueError('Unavailable deep evidence artifact') from None
    if sha256(raw).hexdigest() != pin['sha256']:
        raise ValueError('Deep evidence artifact hash mismatch')
    data = _read(raw)
    if not _matches(data, SCHEMA):
        raise ValueError('Invalid deep evidence artifact schema')
    if data['project_id'] != pin['project_id']:
        raise ValueError('Deep evidence project mismatch')
    sources = _index(data['sources'], 'source_id')
    if not isinstance(pin['source_paths'], dict) or pin['source_paths'].keys() != sources.keys():
        raise ValueError('Deep evidence source set mismatch')
    digests = {}
    for source_id, path in pin['source_paths'].items():
        digest = _digest(path)
        if digest != sources[source_id]['sha256']:
            raise ValueError('Deep evidence source hash mismatch')
        if digest in digests.values():
            raise ValueError('Duplicate deep evidence source bytes under multiple IDs')
        digests[source_id] = digest
    seen = set()
    for mechanism in _index(data['mechanisms'], 'id').values():
        locator = mechanism['source_locator']
        if locator['source_id'] not in digests:
            raise ValueError('Unknown deep mechanism source')
        signature = canonical_digest({k: locator[k] for k in ('source_id', 'source_instance', 'location')})
        if signature in seen:
            raise ValueError('Duplicate deep evidence source instance')
        seen.add(signature)
        evidence = _index(mechanism['evidence'], 'id')
        for entry in evidence.values():
            if entry['locator']['source_id'] not in digests:
                raise ValueError('Unknown deep evidence locator source')
        for section in ('roles', 'rules', 'dependencies'):
            for claim in mechanism[section]:
                refs = claim['evidence_ids']
                if len(set(refs)) != len(refs) or not set(refs) <= evidence.keys():
                    raise ValueError('Unknown or duplicate deep evidence reference')
        yield (data['project_id'], mechanism['id']), {
            'status': 'observed_unqualified', 'complete_behavior_contract': False,
            'generation_allowed': False, 'artifact_sha256': pin['sha256'],
            'project_id': data['project_id'], 'sources': digests,
            'mechanism': mechanism,
            'verification': 'artifact_and_source_hashes_match_producer_observations_not_replayed',
        }


LINK = obj(dict(**KEY, project_id=ID, mechanism_id=INSTANCE_ID, source_sha256=HASH,
                source_locator_sha256=HASH, inventory_locator={'type': 'string'},
                inventory_content_sha256=HASH))


DONOR = obj(dict(**KEY, project_id=ID, mechanism_id=INSTANCE_ID, source_sha256=HASH,
                 artifact_sha256=HASH, source_locator_sha256=HASH, source_family=TEXT))


def load_deep_registry(path, inventory):
    try:
        registry = _read(Path(path).read_bytes())
    except OSError:
        raise ValueError('Unavailable deep evidence registry') from None
    if (not isinstance(registry, dict) or not {'projects', 'links'} <= registry.keys() or
            set(registry) - {'projects', 'links', 'donors'} or
            not isinstance(registry['projects'], list) or not isinstance(registry['links'], list) or not isinstance(registry.get('donors', []), list)):
        raise ValueError('Invalid deep evidence registry')
    instances, links, source_projects = {}, {}, {}
    if any(not isinstance(pin, dict) or not isinstance(pin.get('project_id'), str) for pin in registry['projects']):
        raise ValueError('Invalid deep evidence project pin')
    for project in _index(registry['projects'], 'project_id').values():
        for ref, evidence in _load_project(project):
            for digest in evidence['sources'].values():
                if source_projects.setdefault(digest, ref[0]) != ref[0]:
                    raise ValueError('Deep evidence source bytes assigned to multiple projects')
            instances[ref] = evidence
    attached = set()
    for link in registry['links']:
        validate(link, LINK)
        ref = (link['project_id'], link['mechanism_id'])
        revision = key(link)
        evidence = instances.get(ref)
        record = inventory.get(revision)
        if evidence is None or record is None:
            raise ValueError('Unknown deep evidence instance or catalog revision')
        if ref in attached:
            raise ValueError('Duplicate deep evidence attachment')
        instance = evidence['mechanism']
        locator = instance['source_locator']
        digest = evidence['sources'][locator['source_id']]
        if (instance['family'] != link['family'] or canonical_digest(locator) != link['source_locator_sha256'] or
                digest != link['source_sha256'] or
                record['inventory_content_sha256'] != link['inventory_content_sha256'] or
                sum(o['source_sha256'] == digest and o['locator'] == link['inventory_locator']
                    and o['family'] == link['family'] for o in record['source_observations']) != 1):
            raise ValueError('Deep evidence attachment does not match exact pinned inventory observation')
        attached.add(ref)
        links.setdefault(revision, []).append({**evidence, 'catalog_link': link})
    donors = []
    for pin in registry.get('donors', []):
        validate(pin, DONOR)
        ref = (pin['project_id'], pin['mechanism_id'])
        evidence = instances.get(ref)
        revision = key(pin)
        if evidence is None or ref in attached or revision in links:
            raise ValueError('Unknown or duplicate deep donor instance or revision')
        mechanism = evidence['mechanism']
        locator = mechanism['source_locator']
        if (mechanism['family'] != pin['source_family'] or evidence['artifact_sha256'] != pin['artifact_sha256'] or
                evidence['sources'][locator['source_id']] != pin['source_sha256'] or
                canonical_digest(locator) != pin['source_locator_sha256']):
            raise ValueError('Deep donor pin does not match exact instance')
        attached.add(ref)
        links[revision] = [{**evidence, 'catalog_link': pin}]
        behavior = {field: [] for field in ('start', 'stop', 'interlocks', 'fault_reset', 'sequence',
                                            'modes', 'override_authority', 'timing')}
        behavior['restart'] = dict(warm='unknown', cold='unknown', retains_run_request=None)
        donors.append(dict(**{k: pin[k] for k in KEY}, title=f'{ref[0]}: {ref[1]}', status='observed',
                           unique=True, features=[], roles=[], behavior=behavior, dependencies=[], evidence=[]))
    return instances, links, donors
