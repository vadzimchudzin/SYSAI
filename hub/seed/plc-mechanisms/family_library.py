"""Evidence-pinned style descriptions, not engineering contracts."""
from copy import deepcopy
from pathlib import Path

from contracts import ID, TEXT, HASH, INSTANCE_ID, REV, LEVEL, PLC_TYPE, FEATURE, arr, obj, enum, validate, indexed
from deep_evidence import _read
from inventory import canonical_digest

PIN = dict(family=ID, revision=REV, variant=ID)
TARGET = obj(dict(environment=enum('Haiwell Happy', 'Machine Expert'), language=enum('LD', 'ST')))
SIGNAL = obj(dict(id=ID, direction=enum('input', 'output'), plc_type=PLC_TYPE, polarity=LEVEL))
CITATION = obj(dict(donor_id=ID, evidence_ids=arr(TEXT)))
DONOR = obj(dict(id=ID, project_id=ID, mechanism_id=INSTANCE_ID, artifact_sha256=HASH, source_locator_sha256=HASH))
CLAIM = obj(dict(id=ID, description=TEXT, citations=arr(CITATION)))
CLAUSE = obj(dict(id=ID, phase=enum('startup', 'stop', 'reset', 'interlock', 'restart', 'sequence', 'mode'),
                  guard=TEXT, effects=arr(TEXT), citations=arr(CITATION)))
VARIANT = obj(dict(id=ID, distinguishing_features=arr(obj(dict(**FEATURE['properties'], citations=arr(CITATION)))),
                   donors=arr(DONOR), clauses=arr(CLAUSE), dependencies=arr(CLAIM), differences=arr(CLAIM),
                   gaps=arr(TEXT), targets=arr(obj(dict(**TARGET['properties'], citations=arr(CITATION)))),
                   signals=arr(obj(dict(**SIGNAL['properties'], citations=arr(CITATION))))),
              ['id', 'distinguishing_features', 'donors', 'clauses', 'dependencies', 'differences', 'gaps'])
FAMILY = obj(dict(family=ID, revision=REV, status=enum('observed_unqualified'), variants=arr(VARIANT)))
SCHEMAS = {'family_list': obj({}), 'style_detail': obj(PIN),
           'style_review': obj(dict(**PIN, **TARGET['properties'], features=arr(FEATURE), signals=arr(SIGNAL)))}


class FamilyLibrary:
    def __init__(self, path, instances):
        self.rows = {}
        if path is None:
            return
        bundle = _read(Path(path).read_bytes())
        validate(bundle, obj(dict(schema_version=enum('1.0.0'), families=arr(FAMILY))))
        revisions = set()
        for family in bundle['families']:
            revision = family['family'], family['revision']
            if revision in revisions or not family['variants']:
                raise ValueError('Duplicate or empty PLC family revision')
            revisions.add(revision)
            for variant in indexed(family['variants'], 'id').values():
                donors = {}
                seen = set()
                for donor in indexed(variant['donors'], 'id').values():
                    ref = donor['project_id'], donor['mechanism_id']
                    observed = instances.get(ref)
                    if (ref in seen or observed is None or observed['artifact_sha256'] != donor['artifact_sha256']
                            or canonical_digest(observed['mechanism']['source_locator']) != donor['source_locator_sha256']):
                        raise ValueError('Unknown, duplicate or mismatched style donor')
                    seen.add(ref)
                    donors[donor['id']] = {e['id'] for e in observed['mechanism']['evidence']}
                if not donors or not variant['clauses']:
                    raise ValueError('A style needs donors and observed clauses')
                used = set()
                for section in ('distinguishing_features', 'clauses', 'dependencies', 'differences', 'signals', 'targets'):
                    claims = variant.get(section, [])
                    if section != 'targets':
                        indexed(claims, 'id')
                    for claim in claims:
                        cites = indexed(claim['citations'], 'donor_id')
                        if not cites:
                            raise ValueError('Missing style evidence citation')
                        for donor_id, cite in cites.items():
                            refs = cite['evidence_ids']
                            if not refs or len(set(refs)) != len(refs) or not set(refs) <= donors.get(donor_id, set()):
                                raise ValueError('Unknown or duplicate style evidence citation')
                            used.add(donor_id)
                if used != donors.keys():
                    raise ValueError('Uncited style donor')
                self.rows[(*revision, variant['id'])] = variant

    def call(self, op, args):
        if op == 'family_list':
            return {'status': 'observed_unqualified', 'generation_allowed': False,
                    'variants': [dict(family=f, revision=r, variant=v) for f, r, v in sorted(self.rows)]}
        row = self.rows.get(tuple(args[k] for k in PIN))
        result = {'status': 'observed_unqualified', 'generation_allowed': False, 'review_verified': False}
        if row is None:
            return {**result, 'status': 'needs_clarification', 'questions': ['Specify an exact known family, revision and variant.']}
        result['style'] = deepcopy(row)
        if op == 'style_detail':
            return result
        questions, blockers = [], []
        target = tuple(args[k] for k in TARGET['properties'])
        if target == ('Haiwell Happy', 'ST'):
            blockers.append('Haiwell Happy supports LD only.')
        if not any(tuple(t[k] for k in TARGET['properties']) == target for t in row.get('targets', [])):
            questions.append('Provide evidence for this exact target environment and language.')
        for field, observed, shape in [('features', 'distinguishing_features', FEATURE), ('signals', 'signals', SIGNAL)]:
            requested = indexed(args[field], 'id')
            expected = indexed(row.get(observed, []), 'id')
            if not expected:
                questions.append(f'No evidence-backed {field} constraints are recorded.')
            for item in sorted(expected.keys() | requested.keys()):
                if item not in expected or item not in requested:
                    questions.append(f'Clarify {field} constraint: {item}.')
                else:
                    for prop in shape['properties'].keys() - {'id'}:
                        a, b = expected[item][prop], requested[item][prop]
                        if 'unknown' in (a, b):
                            questions.append(f'Confirm {item} {prop}.')
                        elif a != b:
                            blockers.append(f'{item}: {prop} differs from the observed variant.')
        questions.extend(row['gaps'])
        questions.extend(f'Confirm project dependency {d["id"]}.' for d in row['dependencies'])
        questions.append('Confirm target-specific behavior and engineering applicability independently.')
        return {**result, 'status': 'blocked' if blockers else 'needs_clarification',
                'questions': questions, 'blockers': blockers}
