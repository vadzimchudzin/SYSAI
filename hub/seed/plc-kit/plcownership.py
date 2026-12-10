"""Source-bound field signal ownership. Drawing names/addresses are not PLC addresses."""
import hashlib
import json
import re
from collections import defaultdict

import plcchan

# A system-wide caption must name the system, not merely omit a mechanism position.
_SYSTEM = re.compile(r'(?<!\w)(?:систем[аыуы]|system)(?!\w)', re.I)
_MATCH = ('owner', 'device', 'pin', 'channel', 'wire', 'group', 'connected_element', 'caption', 'page', 'x', 'y')


def _row_key(row):
    return tuple(row.get(k) for k in _MATCH)


def _id(kind, *values):
    return kind + ':' + hashlib.sha256(json.dumps(values, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:24]


def _source(f, row):
    return {**{k: row[k] for k in ('page', 'x', 'y', 'cells', 'literal') if k in row},
            'file': f['file'], 'sha256': f['sha256']}


def _electrical_key(row):
    return (row.get('owner') or row.get('controller_ref') or '', row.get('controller_ref') or '',
            *(row.get(k) or '' for k in ('device', 'pin', 'channel', 'wire', 'drawing_wire',
                                         'group', 'connected_element', 'caption')),
            bool(row.get('explicit_reserve')))


def channel_identity(program, value):
    text = str(value or '').strip().upper().removeprefix('!')
    if program == 'haiwell_happy':
        match = re.fullmatch(r'(?:PLC\.)?([XY])([0-9]{1,4})', text)
        return (match[1] + str(int(match[2]))) if match else ''
    return text if program == 'machine_expert' else ''


def _digital_candidates(catalog, signal):
    group = signal['group']
    if not catalog or group not in ('di', 'do'):
        return [], False
    hh = catalog['program'] == 'haiwell_happy'
    letter = ('X' if hh else 'I') if group == 'di' else ('Y' if hh else 'Q')
    owner, device = signal['owner_ref'], signal['device']
    slot = re.fullmatch(re.escape(owner) + r'\.([1-9][0-9]*)', device) if owner else None
    scope = None
    if owner and device == owner:
        scope = 'PLC' if hh else ('DI' if group == 'di' else 'DQ')
    elif slot:
        scope = ('M' if hh else 'Module_') + slot[1]
    return ([row for row in catalog['rows']
             if (scope is None or row['device'] == scope)
             and re.fullmatch(letter + r'[0-9]+', row['channel'])], scope is not None)


def project(files, units, answers):
    """Expose observation IDs, exact wiring identities, and reviewable associations."""
    mechanisms, signals, questions, reviews = {}, {}, [], []
    addressed = defaultdict(list)
    options = defaultdict(list)
    ids = [u['id'] for u in units]

    def question(key, unit, text, choices, *, subject):
        uid = next((c['id'] for c in choices if c['id'] == answers.get(key)), '')
        item = {'key': key, 'unit': unit, 'kind': 'mechanism_ownership',
                'subject': subject, 'question': text, 'choices': choices}
        if uid:
            reviews.append({**item, 'answer': uid})
        else:
            questions.append(item)
        return uid

    def mechanism(path, position, kind):
        mid = _id('mechanism', path, kind, position)
        if mid not in mechanisms:
            mechanisms[mid] = {'id': mid, 'position': position, 'kind': kind, 'family': '', 'variant': '',
                               'unit': '', 'sources': [], 'signal_ids': []}
        return mechanisms[mid]

    def choice(mid):
        m = mechanisms[mid]
        return {'id': mid, 'label': m['position'], 'kind': m['kind']}

    for f in files:
        if not f.get('sha256'):
            continue
        observations = defaultdict(list)
        for obs in f.get('mechanism_observations', []):
            if obs.get('sha256') == f['sha256']:
                observations[_row_key(obs)].append(obs)
        uid_by_ref = defaultdict(set)
        file_ids = []
        for u in units:
            ev = u.get('evidence', {})
            if ev.get('controller', {}).get('file') != f['file']:
                continue
            file_ids.append(u['id'])
            refs = {u.get('controller_ref')} | {x.get('ref') for x in ev['controller'].get('locations', [])}
            for ref in refs - {'', None}:
                uid_by_ref[ref].add(u['id'])
        for m in f.get('mechanisms', []):
            if m.get('mechanism') and m.get('sheets'):
                entry = mechanism(f['file'], str(m['mechanism']), 'device_group_observation')
                entry['sources'].append({'file': f['file'], 'sha256': f['sha256'],
                                         'pages': m['sheets'], 'devices': m.get('devices', [])})
        by_electrical = defaultdict(list)
        for row in f.get('wiring_rows', []):
            if not (row.get('page') and row.get('x') is not None and row.get('y') is not None
                    and row.get('device') and row.get('pin') and row.get('channel')):
                question(_id('invalid-signal', f['file'], row), '',
                         'Не установлены источник, устройство, контакт или канал сигнала', [], subject='')
                continue
            by_electrical[_electrical_key(row)].append(row)
        for key, records in by_electrical.items():
            row = records[0]
            owner_ref = row.get('owner') or row.get('controller_ref') or ''
            owner_conflict = bool(row.get('owner') and row.get('controller_ref') and row['owner'] != row['controller_ref'])
            device, pin = row.get('device', ''), row.get('pin', '')
            wire, group = row.get('wire', ''), row.get('group', '')
            caption = row.get('caption') or ''
            sid = _id('signal', f['file'], *key)
            signal = signals[sid] = {'id': sid, 'unit': '', 'owner_ref': owner_ref,
                'device': device, 'pin': pin, 'wire': wire, 'drawing_wire': row.get('drawing_wire', ''),
                'channel': row.get('channel', ''), 'group': group, 'caption': caption,
                'connected_element': row.get('connected_element', ''), 'role': '', 'mechanism_id': '',
                'explicit_reserve': bool(row.get('explicit_reserve')), 'sources': [_source(f, r) for r in records]}
            owners = uid_by_ref[owner_ref]
            scope = next(iter(owners)) if len(owners) == 1 and not owner_conflict else ''
            signal['unit'] = scope
            signal['unit_basis'] = 'printed_owner' if scope else ''
            if not scope:
                signal['unit'] = question('signal-unit:' + sid, next(iter(file_ids or ids), ''), 'Подтвердите PLC для указанного сигнала',
                    [{'id': uid, 'label': uid} for uid in file_ids] if not owners and not owner_conflict else [], subject=sid)
                if signal['unit']:
                    signal['unit_basis'] = 'engineer_confirmation'
            if device and pin:
                # Identical addresses on independent PLCs are intentional.
                addressed[(signal['unit'] or (f['file'], owner_ref), device, pin)].append(sid)
            if signal['explicit_reserve']:
                signal['role'], signal['role_basis'] = 'reserve', 'printed_caption'
                continue
            exact = [o for record in records for o in observations[_row_key(record)]]
            if exact:
                states = {o.get('status') for o in exact}
                positions = {o.get('position') for o in exact} - {None, ''}
                if len(positions) == 1 and states == {'explicit_position'}:
                    entry = mechanism(f['file'], next(iter(positions)), 'printed_position')
                    entry['sources'].extend(_source(f, o) for o in exact)
                    options[sid].append(entry['id'])
                signal['position_status'] = next(iter(states)) if len(states) == 1 and len(positions) <= 1 else 'ambiguous_position'
                signal['position_literals'] = sorted({lit for o in exact for lit in o.get('position_literals', [])})
                fields = ('role', 'role_literal', 'family', 'family_literal', 'variant', 'sheet_reference')
                for field in fields:
                    vals = {o.get(field) for o in exact} - {'', None}
                    if field in ('role', 'family', 'variant') and len(vals) > 1:
                        signal['label_conflict'] = True
                    signal[field] = next(iter(vals)) if len(vals) == 1 else ''
            signal['role_basis'] = 'printed_caption' if signal['role'] else ''

    conflicted = {sid for sid, signal in signals.items() if signal.get('label_conflict')}
    for sid in sorted(conflicted):
        question('signal-label-conflict:' + sid, signals[sid]['unit'],
                 'Противоречивые роли или варианты одного сигнала', [], subject=sid)
    for key, sids in addressed.items():
        if len(sids) > 1:
            conflicted.update(sids)
            uid = signals[sids[0]]['unit'] or (ids[0] if ids else '')
            question(_id('signal-conflict', *key), uid, 'Противоречивые записи одного контакта: исправьте документы', [], subject=sids[0])

    # Exact position + exact printed owner is proof only when no other PLC claims that position.
    position_units = defaultdict(set)
    for sid, mids in options.items():
        if sid not in conflicted and len(mids) == 1 and signals[sid]['unit']:
            position_units[mids[0]].add(signals[sid]['unit'])
    for sid, s in signals.items():
        uid = s['unit']
        if not uid or s['explicit_reserve'] or sid in conflicted:
            continue
        mids = options[sid]
        if len(mids) == 1 and position_units[mids[0]] == {uid}:
            s['mechanism_id'] = mids[0]
            s['mechanism_basis'] = 'printed_position' if s['unit_basis'] == 'printed_owner' else 'engineer_confirmation'
        elif len(mids) == 1 and len(position_units[mids[0]]) > 1:
            mechanisms[mids[0]]['position_conflict'] = True
            question('signal-position-conflict:' + sid, uid, 'Одна позиция связана с несколькими PLC: уточните обозначения', [], subject=sid)
        else:
            # Review can choose only a documented observation, never invent a position or address.
            candidates = mids or [m['id'] for m in mechanisms.values()
                                  if m['kind'] == 'device_group_observation'
                                  and m['sources'][0]['file'] == s['sources'][0]['file']
                                  and s['connected_element']
                                  and s['connected_element'] in m['sources'][0].get('devices', [])]
            if s.get('position_status') in ('ambiguous_position', 'conflicting_signal'):
                candidates = []
            choices = [choice(mid) for mid in sorted(candidates)]
            if not mids and _SYSTEM.search(s['caption']) and s.get('position_status') not in ('ambiguous_position', 'conflicting_signal'):
                choices = [{'id': 'not_mechanism', 'label': 'Документированный системный сигнал'}]
            pick = question('signal-mechanism:' + sid, uid, 'Укажите механизм для сигнала', choices, subject=sid)
            if pick:
                s['mechanism_basis'] = 'engineer_confirmation'
                if pick == 'not_mechanism':
                    s['role'], s['role_basis'] = pick, 'engineer_confirmation'
                else:
                    s['mechanism_id'] = pick
        if s['mechanism_id'] and not s['role']:
            pick = question('signal-role:' + sid, uid, 'Уточните назначение сигнала по его подписи',
                            [{'id': 'other_documented', 'label': s['caption']}] if s['caption'] else [], subject=sid)
            if pick:
                s['role'], s['role_basis'] = pick, 'engineer_confirmation'
        if s['mechanism_id']:
            mechanisms[s['mechanism_id']]['signal_ids'].append(sid)
    # Wire text is not a PLC address. Only an identical catalog terminal on the
    # identified device is automatic; translations need a specific review.
    catalog = {u['id']: plcchan.known(u.get('controller', '')) for u in units}
    claims = defaultdict(list)
    for sid, signal in signals.items():
        uid = signal['unit']
        if not uid or sid in conflicted or signal['explicit_reserve']:
            continue
        if not signal['mechanism_id'] and signal['role'] != 'not_mechanism':
            continue
        hw = catalog[uid]
        rows, scoped = _digital_candidates(hw, signal)
        program = hw['program'] if hw else ''
        exact = [r for r in rows if scoped and r['channel'] == signal['channel'] == signal['pin']]
        if len(exact) == 1:
            address, basis = exact[0]['spec'], 'printed_channel'
        else:
            address = question('signal-channel:' + sid, uid,
                               'Подтвердите адрес IDE для контакта по схеме',
                               [{'id': r['spec'], 'label': r['spec']} for r in rows], subject=sid)
            basis = 'engineer_confirmation' if address else ''
        signal.update(ide_channel=address, channel_basis=basis, channel_program=program)
        if address:
            claims[(uid, channel_identity(program, address))].append(sid)
    for (uid, address), sids in claims.items():
        if len(sids) > 1:
            question('signal-channel-conflict:' + _id('address', uid, address), uid,
                     f'{address}: несколько сигналов претендуют на один адрес IDE', [], subject=sids[0])
    for m in mechanisms.values():
        owners = {signals[sid]['unit'] for sid in m['signal_ids']}
        if len(owners) == 1:
            m['unit'] = next(iter(owners))
        elif len(owners) > 1:
            for uid in sorted(owners):
                question('mechanism-conflict:' + m['id'] + ':' + uid, uid,
                         'Механизм связан с несколькими PLC: исправьте привязки', [], subject=m['id'])
        for field in ('family', 'variant'):
            values = sorted({signals[sid].get(field) for sid in m['signal_ids']} - {'', None})
            m[field] = values[0] if len(values) == 1 else ''
            if len(values) > 1 and m['unit']:
                question('mechanism-label-conflict:' + m['id'] + ':' + field, m['unit'],
                         'Противоречивые названия семейства или варианта', [], subject=m['id'])
        m['signal_ids'].sort()
        m['status'] = ('owned' if m['unit'] else 'conflict' if owners or m.get('position_conflict') else 'observation')
    return {'mechanisms': sorted(mechanisms.values(), key=lambda m: m['id']),
            'signals': sorted(signals.values(), key=lambda s: s['id']),
            'questions': sorted(questions, key=lambda q: q['key']),
            'reviews': sorted(reviews, key=lambda q: q['key'])}
