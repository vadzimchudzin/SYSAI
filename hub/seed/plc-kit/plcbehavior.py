"""Source-bound intake selections. A selection is not approval to generate."""
from collections import defaultdict

import plcmechanisms
import plcbehavior_evidence

# Drawing's normalized family labels, not behavioral equivalence aliases.
_FAMILIES = {'elevator': 'noria', 'noria': 'noria', 'conveyor': 'conveyor',
             'bin': 'bin', 'diverter': 'diverter'}


def _catalog():
    return plcmechanisms._api()[1]


def validate_selections(selections):
    """Reject a persisted hash when the installed exact contract has drifted."""
    if not selections:
        return
    catalog = _catalog()
    checked = set()
    for selection in selections:
        checksum = selection['contract_sha256']
        if checksum not in checked:
            contract = catalog.call('detail', selection['contract']).get('contract')
            if not contract or plcmechanisms._hash(contract) != checksum:
                raise plcmechanisms.BindingError('Ревизия контракта изменилась; повторите разбор и выбор поведения')
            checked.add(checksum)


def project(ownership, units, answers, previous=None, *, picks=None, operator=None):
    rows, questions, reviews = [], [], []
    groups = defaultdict(list)
    for signal in ownership['signals']:
        if signal['mechanism_id']:
            groups[signal['mechanism_id']].append(signal)
    cards = {unit['id']: unit for unit in units}
    local = defaultdict(list)
    for mechanism in ownership['mechanisms']:
        if mechanism['unit']:
            local[mechanism['unit']].append(mechanism)
    catalog = None
    catalog_available = True
    for m in ownership['mechanisms']:
        if not m['unit']:
            continue
        uid, mid = m['unit'], m['id']
        if catalog is None and catalog_available:
            try:
                catalog = _catalog()
            except plcmechanisms.BindingError:
                catalog_available = False
        key = 'behavior-contract:' + mid
        inputs = groups[mid]
        # Include current electrical/role decisions in the selection's scope.
        pick = (picks or {}).get(uid, {})
        basis = plcmechanisms._hash([m, inputs, cards[uid].get('controller'), pick,
                                    (operator or {}).get('sha256'), (operator or {}).get('implementation_map_sha256')])
        old = (previous or {}).get(mid, {})
        family = _FAMILIES.get(m['family'])
        search = {'family': family, 'features': []}
        if m['variant']:
            search['variant'] = m['variant']
        options = [] if not family or not catalog else catalog.call('search', search)['candidates']
        candidates = {}
        for option in options:
            pin = {k: option[k] for k in ('family', 'variant', 'revision')}
            choice = ':'.join(str(value) for value in pin.values())
            contract = catalog.call('detail', pin).get('contract')
            if contract:
                candidates[choice] = (pin, contract, plcmechanisms._hash(contract))
        q = {'key': key, 'kind': 'mechanism_behavior', 'unit': uid, 'subject': mid,
             'question': 'Подтвердите точное семейство, вариант и ревизию поведения',
             'choices': [{'id': choice, 'label': choice, 'contract_sha256': values[2]}
                         for choice, values in candidates.items()]}
        picked = answers.get(key)
        selection = candidates.get(picked)
        if old and (old['basis'] != basis or (old.get('selection') and
                    (selection is None or old['selection']['contract_sha256'] != selection[2]) and
                    picked == old['selection']['choice'])):
            selection = None
        same_selection = bool(selection and old.get('selection') and old['basis'] == basis and
                              old['selection']['choice'] == picked)

        def ask(suffix, label, choices):
            child = {'key': f'behavior-{suffix}:{mid}', 'kind': 'mechanism_behavior',
                     'unit': uid, 'subject': mid, 'question': label, 'choices': choices}
            value = answers.get(child['key']) if same_selection else None
            if value in {c['id'] for c in choices}:
                reviews.append({**child, 'answer': value})
                return value
            questions.append(child)
            return None

        row = {'unit': uid, 'source_mechanism_id': mid, 'basis': basis, 'sources': m['sources'],
               'selection': None, 'bindings': [], 'dependencies': None, 'style': None, 'issues': [], 'status': 'needs_clarification',
               'generation_allowed': False}
        rows.append(row)
        if selection is None:
            questions.append(q)
            continue
        pin, contract, checksum = selection
        row['selection'] = {'choice': picked, 'contract': pin, 'contract_sha256': checksum,
                            'provenance': 'engineer_confirmation'}
        reviews.append({**q, 'answer': picked})
        review = catalog.call('review', pin)
        row['issues'].extend(review.get('blockers', []) + review.get('questions', []))
        style_options = plcbehavior_evidence.styles(operator, cards[uid], pick, mid, pin)
        style_by_choice = {}
        for option in style_options:
            style = option['style']
            style_by_choice[plcmechanisms._hash(option)] = option
        selected_style = ask('style', 'Подтвердите точный стиль для этой среды и языка',
                             [{'id': k, 'label': f'{v["style"]["family"]}:{v["style"]["variant"]}:{v["style"]["revision"]}'}
                              for k, v in style_by_choice.items()])
        option = style_by_choice.get(selected_style)
        style = option['style'] if option else None
        if option:
            row['style'] = {'record': style, 'sha256': selected_style, 'provenance': 'engineer_confirmation',
                            'implementation_sha256': option['implementation_sha256'], 'dependencies': option['dependencies'],
                            'implementation_map_sha256': operator['implementation_map_sha256']}
        offered = set()
        role_defs = {role['id']: role for role in contract['roles']}
        if style:
            for typed in style['signals']:
                if typed['id'] in role_defs and any(typed[field] != role_defs[typed['id']][field]
                                                    for field in ('direction', 'plc_type', 'polarity')):
                    row['issues'].append('Контракт и стиль расходятся: ' + typed['id'])
                    continue
                role_defs[typed['id']] = {**typed, 'required': True}
        for role in role_defs.values():
            matches = [s for s in inputs if s['role'] in (role['id'], 'other_documented') and s['id'] not in offered
                       and s.get('ide_channel') and s['group'] in
                       (('di',) if role['direction'] == 'input' else ('do',)) and role['plc_type'] == 'BOOL']
            if not role['required'] and not matches:
                continue
            picked_signal = ask('role:' + role['id'], f'Подтвердите сигнал роли {role["id"]}',
                                [{'id': s['id'], 'label': f'{s["ide_channel"]}: {s["caption"]}',
                                  'sources': s['sources']} for s in matches])
            if picked_signal:
                signal = next(s for s in matches if s['id'] == picked_signal)
                offered.add(picked_signal)
                binding = {'role': role['id'], 'signal': picked_signal, 'channel': signal['ide_channel'],
                           'direction': role['direction'], 'provenance': 'engineer_confirmation'}
                row['bindings'].append(binding)
                try:
                    if not operator or not operator.get('sha256') or not style:
                        raise plcbehavior_evidence.EvidenceError('No pinned point evidence for the selected style')
                    proof, _ = plcbehavior_evidence.verified_point(operator, uid, binding, role)
                    if proof['polarity'] not in ('high', 'low', 'not_applicable'):
                        raise plcbehavior_evidence.EvidenceError('Unknown polarity is not verification')
                except plcbehavior_evidence.EvidenceError:
                    row['issues'].append('Подтвердите электрическую полярность: ' + role['id'])
                else:
                    binding.update(polarity=proof['polarity'], polarity_provenance={
                        'kind': 'pinned_operator_evidence', 'project_evidence_sha256': operator['sha256']})
            else:
                row['issues'].append('Не установлена однозначная привязка роли: ' + role['id'])
        required_dependencies = option['dependencies'] if option else contract['dependencies']
        if required_dependencies:
            local_targets = {target['id']: target for target in local[uid] if target['id'] != mid}
            edges = []
            for dep in required_dependencies:
                # An endpoint is engineer-declared, not evidence of the route or its semantics.
                choices = [{'id': target['id'], 'label': target['position'], 'sources': target['sources']}
                           for target in local_targets.values()
                           if not option or target['id'] == dep['target_instance']]
                target = ask('dependency:' + dep['id'], 'Подтвердите зависимость: ' + dep['relationship'], choices)
                if target:
                    previous_edge = next((e for e in (old.get('dependencies') or {}).get('edges', [])
                                          if e['requirement'] == dep['id'] and e['target'] == target), None)
                    target_basis = plcmechanisms._hash([local_targets[target], groups[target]])
                    if previous_edge and previous_edge['target_basis'] != target_basis:
                        changed = reviews.pop()
                        questions.append({k: v for k, v in changed.items() if k != 'answer'})
                        continue
                    edges.append({'requirement': dep['id'], 'relationship': dep['relationship'], 'target': target,
                                  'target_basis': target_basis, 'provenance': 'engineer_confirmation'})
            row['dependencies'] = {'status': 'declared_unverified' if len(edges) == len(required_dependencies)
                                   else 'needs_clarification', 'edges': edges}
            row['issues'].append('Требуется проверка связей по проектной документации для этого PLC')
        elif ask('dependencies', 'Подтвердите отсутствие зависимостей для этого PLC',
                 [{'id': 'none', 'label': 'Нет зависимостей'}]) == 'none':
            row['dependencies'] = {'status': 'none_declared', 'provenance': 'engineer_confirmation'}
        row['issues'] = sorted(set(row['issues']))
        row['status'] = 'blocked' if review.get('blockers') else 'selected_unverified'
    graph = {r['source_mechanism_id']: {e['target'] for e in (r['dependencies'] or {}).get('edges', [])}
             for r in rows}
    for row in rows:
        sid = row['source_mechanism_id']
        seen, todo = set(), list(graph[sid])
        while todo:
            node = todo.pop()
            if node in seen:
                continue
            seen.add(node)
            todo.extend(graph.get(node, ()))
        if sid in seen:
            row['status'] = 'blocked'
            row['issues'].append('Цикл подтверждённых зависимостей')
            questions.append({'key': 'behavior-dependency-conflict:' + sid, 'kind': 'mechanism_behavior',
                              'unit': row['unit'], 'subject': sid, 'choices': [],
                              'question': 'Цикл подтверждённых зависимостей'})
    return {'rows': rows, 'questions': questions, 'reviews': reviews}
