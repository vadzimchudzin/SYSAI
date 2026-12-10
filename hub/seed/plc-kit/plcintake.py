"""Local documents → PLC unit cards. Does not run a build, IDE, connection or approval.

Use start after uploads change, read for the stored projection, clarify with the
exact returned snapshot. Only supported PLC choices are written to pipeline facts.
"""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import re
import unicodedata

import hwcat
import plcstage
import plcownership
import plcbehavior
import plcbehavior_evidence
import plcunits

STATE = Path('_work/drawing/plc-intake.json')
VERSION = 6


class IntakeError(ValueError):
    pass


def _drawkit():
    path = Path(__file__).resolve().parent.parent / 'drawing-kit' / 'drawkit.py'
    spec = importlib.util.spec_from_file_location('drawkit_for_intake', path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _root(project_dir):
    root = Path(project_dir).resolve()
    if not root.is_dir():
        raise IntakeError(f'папка проекта не найдена: {root}')
    return root


def _manifest(root):
    """Hash uploads, not paths or mtime alone. No network and no symlink traversal."""
    files = {}
    if (root / 'materials').is_symlink():
        raise IntakeError('materials не может быть символической ссылкой')
    for base, dirs, names in os.walk(root / 'materials'):
        dirs[:] = sorted(d for d in dirs if not d.startswith(('.', '_')) and not (Path(base) / d).is_symlink())
        for name in sorted(names):
            if name.startswith(('.', '~$')):
                continue
            path = Path(base) / name
            key = path.relative_to(root).as_posix()
            if path.is_symlink() or not path.is_file():
                files[key] = None
                continue
            try:
                with path.open('rb') as f:
                    files[key] = hashlib.file_digest(f, 'sha256').hexdigest()
            except OSError:
                files[key] = None
    return files


def _load(root):
    try:
        data = json.loads((root / STATE).read_text(encoding='utf-8'))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        raise IntakeError('состояние PLC intake не читается') from exc
    if not isinstance(data, dict) or data.get('version') not in (1, 2, 3, 4, 5, VERSION):
        raise IntakeError('неподдерживаемая версия состояния PLC intake')
    return data


def _save(root, data):
    path = root / STATE
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix='.plc-intake-')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def _supplement(dk, root, f, cache):
    """Reuse the cached PDF words for mixed IQ/XY sheets and explicit analog labels.

    Geometry can locate candidates, not prove wiring. Scoped titles and labels
    are retained verbatim; unresolved analog bindings stay open.
    """
    doc = dk.load(str(root / f['file']), str(cache))
    by_page = {s['page']: s for s in f.get('sheets', [])}
    for page in doc['pages']:
        sheet = by_page[page['page']]
        phrases = [r['text'] for r in dk.lines_of(page)
                   if r['x'] > page['width'] * .55 and r['y'] > page['height'] * .82]
        labelled = [t for t in phrases if plcunits._CABINET.search(t) or plcunits._LINE.search(t)]
        if 'cabinets' in sheet:
            for text in labelled:
                match = plcunits._CABINET.match(text.strip())
                if match and match.group(1).upper() == 'CABINET':
                    name = 'CABINET-' + match.group(2)
                    if name not in sheet['cabinets']:
                        sheet['cabinets'].append(name)
        sheet['title'] = ' / '.join(dict.fromkeys([t for t in [sheet['title'], *labelled] if t]))
    cpus = plcunits._cpus(f)
    cabinet_styles = {}
    for model, pages in cpus.items():
        style = 'xy' if plcunits.program_of(model)['program'] == 'haiwell_happy' else 'iq'
        for p in pages:
            for c in plcunits._cabinets({'sheets': [by_page.get(p, {})]}):
                cabinet_styles.setdefault(c, set()).add(style)
    channels = []
    slots, anchors = [], []
    for page in doc['pages']:
        p = page['page']
        labels = plcunits._cabinets({'sheets': [by_page[p]]})
        local = cabinet_styles.get(labels[0], set()) if len(labels) == 1 else set()
        if not local and len(cpus) == 1:
            model, = cpus
            local = {'xy' if plcunits.program_of(model)['program'] == 'haiwell_happy' else 'iq'}
        style = next(iter(local)) if len(local) == 1 else f['channel_style']
        mapped = dk.channel_map(page, style=style)
        local_parts = {m: hwcat.find_controller(m) for m, hit in f.get('parts', {}).items() if p in hit['pages']}
        for line in dk.lines_of(page, gap=8):
            text = line['text']
            refs = set(re.findall(r'(?<![\w.])[AА](\d{1,3}(?:\.\d{1,3})?)(?![\w.])', text.upper()))
            matches = [r for m, r in local_parts.items()
                       if re.search(r'(?<![\w-])' + re.escape(m) + r'(?![\w-])', text, re.I)]
            slots_named = set(re.findall(r'\b(?:module|модуль|slot|слот)[ _№-]*(\d+)\b', text, re.I))
            if len(matches) != 1:
                continue
            hit, = matches
            locator = {'page': p, 'x': round(line['x']), 'y': round(line['y']), 'literal': text}
            if hit['cpu'] and len(refs) == 1 and '.' not in next(iter(refs)):
                anchors.append({'ref': 'A' + next(iter(refs)), 'model': hit['cpu']['model'], **locator})
            if hit['modules']:
                model = hit['modules'][0]['model']
                named = next(iter(refs)) if len(refs) == 1 else ''
                if '.' in named:
                    prefix, suffix = named.split('.')
                    slots.append({'owner': 'A' + prefix, 'slot': int(suffix), 'model': model, **locator})
                elif len(slots_named) == 1:
                    slots.append({'slot': int(next(iter(slots_named))), 'model': model, **locator})
        channels.extend({'page': p, **row} for row in mapped)
        for w in page['words']:
            for label in re.split(r'[\s,;()]+', w['t'].upper()):
                if re.fullmatch(r'%?(?:IW|QW|AI|AO)\d+(?:\.\d+)*', label):
                    channels.append({'page': p, 'channel': label.lstrip('%'), 'x': round(w['x']), 'y': round(w['y']),
                                     'zone': dk.zone(w['x'], page['width'])})
    f['channels'] = channels
    exact_slots = f.get('module_slots', [])
    occupied = {(r.get('owner'), r['slot'], r['page']) for r in exact_slots}
    f['module_slots'] = [*exact_slots, *(r for r in slots if (r.get('owner'), r['slot'], r['page']) not in occupied)]
    explicit = {r['ref'] for r in f.get('controller_anchors', [])}
    f['controller_anchors'] = [*f.get('controller_anchors', []), *(r for r in anchors if r['ref'] not in explicit)]


def _indexed_evidence(f):
    """Carry independent drawing observations, not geometry-inferred wiring."""
    cpus = plcunits._cpus(f)
    modules = {m: hit for m, hit in f.get('parts', {}).items() if plcunits._module_row(m, hit)}
    observed = [(sheet['page'], r) for sheet in f.get('sheets', []) for r in sheet.get('component_refs', [])]
    slot_refs = {}
    for page, r in observed:
        match = re.fullmatch(r'(A\d+)\.(\d+)', r['ref'])
        if not match:
            continue
        owner, slot = match.groups()
        candidates = [{'model': m, **loc} for m, h in modules.items()
                      for loc in h.get('locations', []) if loc['page'] == page]
        slot_refs.setdefault(owner, []).append({**r, 'page': page, 'slot': int(slot),
                                                'model_candidates': candidates})
    anchors = list(f.get('controller_anchors', []))
    explicit = {a['ref'] for a in anchors}
    clean = {}
    for page, r in observed:
        ref = r['ref']
        if ref in explicit or not any(slot['model_candidates'] for slot in slot_refs.get(ref, [])):
            continue
        candidates = [{'model': model, **loc} for model in cpus for key, hit in f.get('parts', {}).items()
                      if hwcat.norm(model) == hwcat.norm(key) for loc in hit.get('locations', []) if loc['page'] == page]
        models = {c['model'] for c in candidates}
        if len(models) == 1:
            standalone = not any(p == page and rr['ref'].split('.')[0] == ref and '.' in rr['ref']
                                 for p, rr in observed)
            clean.setdefault(ref, []).append((standalone and len(candidates) == 1,
                {**r, 'page': page, 'model': next(iter(models)), 'model_candidates': candidates,
                 'association': 'candidate'}))
    for records in clean.values():
        preferred = [r for direct, r in records if direct]
        anchors.extend(preferred or [r for _, r in records])
    return {**f, 'controller_anchors': anchors, 'module_references': slot_refs}


def _digest(root, manifest):
    dk = _drawkit()
    cache = root / '_work/drawing/cache'
    kinds = {'.pdf', '.docx'} if dk.DIGEST_VERSION >= 2 else {'.pdf'}
    supported = [p for p, sha in manifest.items() if sha and Path(p).suffix.lower() in kinds]
    if supported:
        try:
            if dk.DIGEST_VERSION >= 2 and len(supported) == len(manifest):
                dig = dk.project_digest(str(root), cache_dir=str(cache))
            else:
                dig = dk.project_digest(str(root), files=supported, cache_dir=str(cache))
            for f in dig['files']:
                if dk.DIGEST_VERSION < 2 and f.get('kind', 'pdf') == 'pdf':
                    _supplement(dk, root, f, cache)
        except (ImportError, OSError, dk.DrawError) as exc:
            raise IntakeError(f'не удалось прочитать документы локально: {exc}') from exc
    else:
        dig = {'files': [], 'errors': []}
    dig['errors'] += [{'file': p, 'error': 'нет поддерживаемого локального разбора для этого файла' if sha else
                       'файл не читается или является ссылкой'} for p, sha in manifest.items() if p not in supported]
    return {**dig, 'files': [_indexed_evidence(f) for f in dig['files']]}


def _prepared_digest(root, manifest):
    """The managed drawing-kit MCP owns extraction in the installed application."""
    path = root / '_work/drawing/scheme.json'
    try:
        dig = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError) as exc:
        raise IntakeError('сначала вызовите draw_project для этой папки') from exc
    if not isinstance(dig, dict) or dig.get('scope') != 'materials' or dig.get('version', 0) < 2:
        raise IntakeError('нужен актуальный полный индекс draw_project (версия 2 или новее)')
    known = {r['file']: r['sha256'] for r in dig.get('sources', [])}
    omitted = {p: sha for p, sha in manifest.items() if p not in known}
    if any(manifest.get(p) != sha or p not in manifest for p, sha in known.items()) or any(
            not sha or Path(p).suffix.lower() in ('.pdf', '.docx') for p, sha in omitted.items()):
        raise IntakeError('индекс документов устарел или неполон — вызовите draw_project снова')
    files, errors = dig.get('files', []), dig.get('errors', [])
    if {r['file'] for r in files + errors} != set(known):
        raise IntakeError('индекс не покрывает все загруженные документы')
    errors = [*errors, *({'file': p, 'sha256': sha, 'error': 'формат не поддержан в draw_project'}
                         for p, sha in omitted.items())]
    return {**dig, 'files': [_indexed_evidence(f) for f in files], 'errors': errors}


def _token(obj):
    return hashlib.sha256(json.dumps(obj, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def _identity(row):
    # A source locator, not serial number or display order. Two identical CPU models are distinct.
    return '\n'.join((row['evidence']['controller']['file'], (row.get('controller_ref') or row.get('cabinet_id', '')).casefold()))


def _assign_ids(rows, previous, stage):
    ids = dict((previous or {}).get('ids', {}))
    reserved = set(ids.values()) | {u['id'] for u in stage}
    borrowed = set(ids.values())
    for row in rows:
        k = _identity(row)
        if k not in ids:
            matches = [u for u in stage if u.get('src') == row['src'] and u['id'] not in borrowed]
            if not previous and not matches and len(stage) == len(rows) == 1 and not stage[0].get('src'):
                if plcstage._cpu(stage[0].get('controller')) == plcstage._cpu(row.get('controller')):
                    matches = stage
            if len(matches) == 1:
                ids[k] = matches[0]['id']
            else:
                n = 1
                while f'plc{n}' in {x.lower() for x in reserved}:
                    n += 1
                ids[k] = f'PLC{n}'
            reserved.add(ids[k])
            borrowed.add(ids[k])
        row['id'] = ids[k]
    return ids


def _project(data, stale=False):
    if data is None:
        return {'snapshot': '', 'status': 'not_started', 'units': [], 'questions': [], 'problems': [], 'sources': {}, 'references': [], 'mechanism_ownership': {}}
    return {**{k: data[k] for k in ('snapshot', 'status', 'units', 'questions', 'problems')},
            'mechanism_ownership': {} if stale else data.get('mechanism_ownership', {}), 'sources': data['manifest'], 'references': data.get('references', []), **({'status': 'stale', **({'units': [], 'snapshot': ''} if data['version'] != VERSION else {})} if stale else {})}


def read(project_dir):
    """Read the persisted card projection; compare source bytes without re-running PDF extraction."""
    root = _root(project_dir)
    with plcstage.locked(str(root)):
        data = _load(root)
        return _project(data, bool(data and (data['version'] != VERSION or _manifest(root) != data['manifest'])))


def _checked_ownership(project_dir, unit):
    root = _root(project_dir)
    data = _load(root)
    if data is None:
        return [], {}
    uid = str(unit or '').strip().upper()
    owned = [row for row in data.get('units', []) if not uid or row['id'].upper() == uid]
    if uid and not owned:
        return [], {}
    if data['version'] != VERSION or _manifest(root) != data['manifest']:
        raise IntakeError('источники принадлежности механизмов устарели; повторите разбор документов')
    ownership = data['mechanism_ownership']
    unowned = {s['id'] for s in ownership['signals'] if not s['unit']}
    if any(not uid or q['unit'].upper() in ('', uid) or q['subject'] in unowned
           for q in ownership['questions']):
        raise IntakeError('есть неподтверждённые привязки механизмов или сигналов к PLC')
    return owned, ownership


def require_ownership_ready(project_dir, unit=None):
    """Guard intake-owned projects; legacy projects keep their existing stage rules."""
    _checked_ownership(project_dir, unit)


def behavior_request(project_dir, unit, *, expected_binding=None):
    """Rebuild a unit's canonical resolver request from saved choices and fresh evidence."""
    root = _root(project_dir)
    data = _load(root)
    if data is None:
        return None
    uid = str(unit or '').strip().upper()
    if not uid:
        raise IntakeError('укажите PLC для подготовки поведения')
    row = next((u for u in data['units'] if u['id'].upper() == uid), None)
    if not row:
        raise IntakeError('неизвестный PLC для подготовки поведения')
    if data['version'] != VERSION or data['manifest'] != _manifest(root):
        raise IntakeError('источники принадлежности механизмов устарели; повторите разбор документов')
    binding = {'unit': row['id'], 'revision': row.get('evidence', {}).get('mechanism_ownership', {}).get('revision')}
    if expected_binding is not None and expected_binding != binding:
        raise IntakeError('ревизия поведения изменилась; повторно проверьте спецификацию')
    ownership = data['mechanism_ownership']
    if any(q['unit'].upper() in ('', uid) for q in ownership['questions']):
        raise IntakeError('есть неподтверждённые привязки механизмов или сигналов к PLC')
    projection = ownership.get('behaviors', {})
    if not any(m['unit'].upper() == uid for m in ownership['mechanisms']):
        return None
    if any(q['unit'].upper() == uid for q in projection.get('questions', [])):
        raise IntakeError('поведение механизмов PLC не квалифицировано для генерации: открыты вопросы')
    try:
        operator = plcbehavior_evidence.context(data['manifest'])
        if not operator or projection.get('project_evidence') != {k: operator[k] for k in ('project_id', 'sha256', 'implementation_map_sha256')}:
            raise plcbehavior_evidence.EvidenceError('Operator project or registry evidence changed; rerun intake')
        return plcbehavior_evidence.request(operator, row, data['picks'].get(row['id'], {}), projection)
    except plcbehavior_evidence.EvidenceError as exc:
        raise IntakeError(str(exc)) from exc


def reviewed_build_handoff(project_dir, unit, *, expected_binding):
    """Read reviewed hardware separately from the implementation protocol."""
    data = _load(_root(project_dir))
    if data is None:
        return None
    row = next((u for u in data['units'] if u['id'].casefold() == unit.strip().casefold()), None)
    if row is None:
        raise IntakeError('неизвестный PLC для подготовки сборки')
    binding = {'unit': row['id'], 'revision': row.get('evidence', {}).get('mechanism_ownership', {}).get('revision')}
    if binding != expected_binding:
        raise IntakeError('ревизия поведения изменилась; повторно проверьте спецификацию')
    return dict(**binding, hardware=row['controller'] if row.get('status') == 'ready' else '')


def ownership_revision(project_dir, unit=None):
    """Return the current source-owner binding for one ready unit, or None for legacy."""
    context = ownership_context(project_dir, unit)
    return context[0] if context else None


def ownership_context(project_dir, unit=None):
    """Read the binding and confirmed rows atomically from one intake-state snapshot."""
    owned, ownership = _checked_ownership(project_dir, unit)
    if not owned:
        return None
    if len(owned) != 1:
        raise IntakeError('укажите PLC для привязки спецификации к источникам')
    row = owned[0]
    revision = row.get('evidence', {}).get('mechanism_ownership', {}).get('revision')
    if not revision:
        raise IntakeError('нет актуальной ревизии принадлежности; повторите разбор документов')
    uid = row['id']
    behavior_by_id = {b['source_mechanism_id']: b for b in ownership.get('behaviors', {}).get('rows', [])}
    return ({'unit': uid, 'revision': revision},
            [{**m, 'behavior': behavior_by_id[m['id']]} if m['id'] in behavior_by_id else m
             for m in ownership['mechanisms'] if m['unit'] == uid],
            [s for s in ownership['signals'] if s['unit'] == uid and not s['explicit_reserve']])


def _plan(dig, manifest, base, pipeline, answers=None, picks=None, ownership_answers=None):
    answers = answers or {}
    picks = picks or {}
    ownership_answers = ownership_answers or {}
    found = plcunits.from_digest(dig, answers, source_bound=True)
    rows = found['units']
    ids = _assign_ids(rows, base, pipeline.get('units', []))
    revision = _token({'sources': manifest, 'evidence': dig['files'], 'answers': answers})
    questions = list(found['questions'])
    ownership = plcownership.project(dig['files'], rows, ownership_answers)
    questions.extend(ownership['questions'])
    prior_behaviors = {b['source_mechanism_id']: b for b in
                       (base or {}).get('mechanism_ownership', {}).get('behaviors', {}).get('rows', [])}
    try:
        operator = plcbehavior_evidence.context(manifest)
        behavior_evidence_error = ''
    except plcbehavior_evidence.EvidenceError as exc:
        operator = None
        behavior_evidence_error = str(exc)
    behavior = plcbehavior.project(ownership, rows, ownership_answers, prior_behaviors, picks=picks, operator=operator)
    behavior['project_evidence'] = ({k: operator[k] for k in ('project_id', 'sha256', 'implementation_map_sha256')} if operator else None)
    if behavior_evidence_error:
        behavior['evidence_problem'] = behavior_evidence_error
    ownership['behaviors'] = behavior
    # Discard invalidated selections so they cannot silently reappear on a later edit.
    reviewed = {q['key'] for q in behavior['reviews']}
    ownership_answers = {k: v for k, v in ownership_answers.items()
                         if not k.startswith('behavior-') or k in reviewed}
    previous = {r['id']: r for r in (base or {}).get('units', [])}
    for row in rows:
        uid = row['id']
        local = [q for q in ownership['questions'] if q['unit'] == uid]
        row['intake_questions'].extend({k: q[k] for k in ('key', 'unit', 'question')} for q in local)
        inputs = [s for s in ownership['signals'] if s['unit'] == uid]
        mechanisms = [m for m in ownership['mechanisms'] if m['unit'] == uid]
        pick = picks.get(uid, {})
        fingerprint = _token([manifest, row['evidence']['controller'], row['controller'], pick.get('ownership'),
                              inputs, mechanisms, [b for b in behavior['rows'] if b['unit'] == uid], [q['key'] for q in local]])
        prior = previous.get(uid, {}).get('evidence', {}).get('mechanism_ownership', {})
        # Chain real changes so an old specification cannot become current again after reverting an edit.
        ownership_revision = (prior['revision'] if prior.get('fingerprint') == fingerprint else
                              _token([prior.get('revision', ''), fingerprint]))
        row['evidence']['mechanism_ownership'] = {
            'signal_ids': [s['id'] for s in inputs], 'mechanism_ids': [m['id'] for m in mechanisms],
            'revision': ownership_revision, 'fingerprint': fingerprint,
        }
        row['revision'] = _token([revision, pick.get('ide', ''), ownership_revision])
        if mapping := pick.get('ownership'):
            row.update(cabinet_id=mapping['cabinet_id'], cabinet=mapping['cabinet_id'], line_id=mapping['line_id'])
            row['evidence']['ownership'] = mapping
            removed = [q for q in row['intake_questions'] if q.get('accepts_ownership')]
            row['intake_questions'] = [q for q in row['intake_questions'] if q not in removed]
            questions = [q for q in questions if q not in removed]
        row.update({k: v for k, v in picks.get(row['id'], {}).items() if k == 'language'})
    if len(rows) <= plcunits.MAX_UNITS and rows:
        plan = plcunits.plan(rows, pipeline.get('order') or 'parallel')
        cards, facts, problems = plan['units'], plan['facts']['units'], plan['problems']
    else:
        cards, facts, problems = rows, [], ['нет поддерживаемого списка PLC (1–8 шкафов)']
    for card in cards:
        program = card.get('program', '')
        config = hwcat.find_controller(card.get('controller', ''))
        options = [{'ide': program, 'title': card['program_title']}] if config['ok'] and program else []
        card['ide_options'] = options
        picked = picks.get(card['id'], {}).get('ide', '')
        card['ide'] = picked if picked in {o['ide'] for o in options} else ''
        if options and not card['ide']:
            questions.append({'key': 'ide', 'unit': card['id'], 'question': 'подтвердите среду разработки PLC'})
        if card.get('languages') and not card.get('language'):
            questions.append({'key': 'language', 'unit': card['id'], 'question': 'выберите язык PLC'})
        behaviors = [b for b in behavior['rows'] if b['unit'] == card['id']]
        card['behavior_status'] = ('not_applicable' if not behaviors else
                                   'blocked' if any(b['status'] == 'blocked' for b in behaviors) else
                                   'needs_clarification' if any(q['unit'] == card['id'] for q in behavior['questions']) else
                                   'unverified')
        card['status'] = 'needs_clarification' if (card.get('intake_questions') or card.get('problems') or
                                                    not card.get('language') or not card['ide']) else 'ready'
    snapshot = _token({'revision': revision, 'picks': picks, 'units': cards, 'questions': questions, 'behavior': behavior})
    return {'version': VERSION, 'snapshot': snapshot, 'manifest': manifest, 'digest': dig,
            'status': 'ready' if cards and not questions and not problems else 'needs_clarification',
            'questions': questions, 'problems': problems, 'units': cards, 'ids': ids,
            'answers': answers, 'picks': picks, 'ownership_answers': ownership_answers, 'mechanism_ownership': ownership, 'facts_units': facts, 'references': found['references']}


def _publish(root, pipe, state):
    """Replace only the intake-owned roster, never import legacy picks into a changed revision.

    Uses the existing pipeline serializer/lock. Do not save unresolved cabinet
    configuration as generation-ready; revision invalidations still reach facts.
    """
    if pipe.get('unit_roster_error'):
        raise IntakeError('исправьте некорректный список шкафов в pipeline.json')
    facts = pipe['facts']
    before = {u['id']: u for u in facts.get('units', [])}
    owned = set(state['ids'].values())
    retain = [u for u in before.values() if u['id'] not in owned]
    rows = plcstage._units(state['facts_units'])
    current = {u['id']: u for u in rows}
    for uid, row in current.items():
        old = before.get(uid, {})
        if old.get('revision') == row.get('revision'):
            for k in ('panel_program', 'link'):
                if k in old:
                    row[k] = old[k]
    invalid = {uid for uid in set(current) | set(before) if uid in owned and any(
        current.get(uid, {}).get(k) != before.get(uid, {}).get(k) for k in
        ('revision', 'controller', 'language', 'style', 'cabinet_id', 'line_id'))}
    for k in ('language', 'style'):
        if invalid:
            facts.pop(k, None)
    if rows or retain:
        facts['units'] = rows + retain
    else:
        facts.pop('units', None)
    for uid in invalid:
        pipe.get('units', {}).pop(uid, None)
    if invalid and not pipe.get('units'):
        for k in ('plc', 'build'):
            pipe['stages'][k] = {'state': 'todo', 'note': '', 'updated': ''}
    plcstage._save(str(root), plcstage._rebuild(pipe))
    _save(root, state)


def start(project_dir, *, prepared=False):
    root = _root(project_dir)
    with plcstage.locked(str(root)):
        before = _load(root)
        manifest = _manifest(root)
        dig = _prepared_digest(root, manifest) if prepared else _digest(root, manifest)
        if manifest != _manifest(root) or any(manifest.get(f['file']) != f['sha256'] for f in dig['files']):
            raise IntakeError('документы меняются во время чтения; запустите снова')
        pipe = plcstage.checked(str(root))
        same = before and before['version'] in (3, 4, 5, VERSION) and before['manifest'] == manifest
        same_evidence = same and before.get('digest') == dig
        state = _plan(dig, manifest, before, pipe['facts'], before['answers'] if same else {}, before['picks'] if same else {}, before.get('ownership_answers', {}) if same_evidence else {})
        _publish(root, pipe, state)
        return _project(state)


def _review_items(ownership):
    behavior = ownership.get('behaviors', {})
    return (*ownership['questions'], *ownership['reviews'],
            *behavior.get('questions', []), *behavior.get('reviews', []))


def clarify(project_dir, unit, snapshot, answers):
    """Apply one displayed PLC choice or one source-bound cabinet/bus answer.

    Choose `{"language": "st"}`, `{"ide": "machine_expert"}`, or submit `{"question": key, "answer": ...}`
    for the exact current card. Unsupported questions need corrected documents.
    """
    if not isinstance(answers, dict) or set(answers) not in ({'language'}, {'ide'}, {'cabinet_id', 'line_id'}, {'question', 'answer'}):
        raise IntakeError('answers: {"language": "st"} или {"ide": "machine_expert"} или {"question": "ключ карточки", "answer": ...}')
    root = _root(project_dir)
    with plcstage.locked(str(root)):
        before = _load(root)
        if not before or before['version'] != VERSION or snapshot != before['snapshot'] or _manifest(root) != before['manifest']:
            raise IntakeError('снимок устарел — перечитайте карточки или запустите разбор снова')
        card = next((c for c in before['units'] if c['id'].lower() == str(unit).lower()), None)
        if card is None:
            raise IntakeError('неизвестный unit')
        picks, clarifications = dict(before['picks']), dict(before['answers'])
        ownership_answers = dict(before.get('ownership_answers', {}))
        if 'language' in answers:
            if not isinstance(answers['language'], str):
                raise IntakeError('язык должен быть строкой')
            language = answers['language'].strip().lower()
            if language not in {x['language'] for x in card.get('languages', [])}:
                raise IntakeError(f'{card["id"]}: язык {language!r} недоступен')
            picks[card['id']] = {**picks.get(card['id'], {}), 'language': language}
        elif 'ide' in answers:
            ide = answers['ide']
            if not isinstance(ide, str) or ide not in {o['ide'] for o in card.get('ide_options', [])}:
                raise IntakeError(f'{card["id"]}: среда разработки недоступна для этой конфигурации')
            picks[card['id']] = {**picks.get(card['id'], {}), 'ide': ide}
        elif 'cabinet_id' in answers:
            if not (card.get('evidence', {}).get('ownership') or
                    any(q.get('accepts_ownership') for q in card.get('intake_questions', []))):
                raise IntakeError('нет открытого вопроса о принадлежности PLC; уточните документы')
            mapping = {}
            for field in ('cabinet_id', 'line_id'):
                value = answers[field]
                if not isinstance(value, str) or any(unicodedata.category(c).startswith('C') for c in value):
                    raise IntakeError('шкаф и линия должны быть непустыми строками без управляющих символов')
                value = ' '.join(unicodedata.normalize('NFKC', value).split())
                if not 0 < len(value) <= 120:
                    raise IntakeError('шкаф и линия: от 1 до 120 символов')
                mapping[field] = value
            pipe = plcstage.checked(str(root))
            others = [*before['units'], *pipe['facts'].get('units', [])]
            if any(r['id'] != card['id'] and unicodedata.normalize('NFKC', r.get('cabinet_id', '')).casefold() ==
                   mapping['cabinet_id'].casefold() for r in others):
                raise IntakeError('имя шкафа уже используется другим PLC')
            for field, evidence in (('cabinet_id', 'cabinet'), ('line_id', 'line')):
                if card.get('evidence', {}).get(evidence, {}).get('pages') and mapping[field] != card.get(field):
                    raise IntakeError('подтверждение противоречит явной подписи; уточните документы')
            provenance = {'kind': 'engineer_confirmation', 'unit': card['id'],
                          'basis': card['evidence']['controller'], **mapping}
            picks[card['id']] = {**picks.get(card['id'], {}), 'ownership': provenance}
        elif any(q['key'] == answers['question'] for q in _review_items(before['mechanism_ownership'])):
            current = before['mechanism_ownership']
            q = next(q for q in _review_items(current) if q['key'] == answers['question'])
            if q['unit'] != card['id']:
                raise IntakeError('этот вопрос относится к другому PLC')
            answer = answers['answer']
            if answer is None and q['key'] in ownership_answers:
                ownership_answers.pop(q['key'])
            elif isinstance(answer, str) and answer in {c['id'] for c in q['choices']}:
                ownership_answers[q['key']] = answer
            else:
                raise IntakeError('выберите допустимый вариант из текущих данных источника')
            if ownership_answers.get(q['key']) != before['ownership_answers'].get(q['key']):
                for prefix, dependent in (('signal-unit:', ('signal-mechanism:', 'signal-role:', 'signal-channel:')),
                                          ('signal-mechanism:', ('signal-role:',))):
                    if q['key'].startswith(prefix):
                        for part in dependent:
                            ownership_answers.pop(part + q['subject'], None)
        else:
            q = next((q for q in card.get('intake_questions', []) if q['key'] == answers['question']), None)
            if q is None:
                raise IntakeError('этот вопрос не открыт для данного шкафа')
            answer = answers['answer']
            if 'expected_cpu' in q:
                if not isinstance(answer, str) or answer != q['expected_cpu']:
                    raise IntakeError('модель PLC не совпадает с кандидатом на листе схемы')
            elif 'expected_models' in q:
                if answer != q['expected_models']:
                    raise IntakeError('порядок моделей противоречит точным позициям на схеме')
            elif 'allowed_models' in q:
                if not isinstance(answer, list) or not all(isinstance(m, str) for m in answer):
                    raise IntakeError('укажите список артикулов в порядке шины ([] — без модулей)')
                allowed_slots = q.get('allowed_slots')
                if allowed_slots is not None and (len(answer) != len(allowed_slots) or
                        any(m not in slot['models'] for m, slot in zip(answer, allowed_slots))):
                    raise IntakeError('укажите по одному подтверждённому кандидату для каждой позиции')
                if any(m not in q['allowed_models'] for m in answer):
                    raise IntakeError('артикул отсутствует среди кандидатов из этого шкафа')
                cpu = hwcat.find_controller(card['controller'])['cpu']['model']
                check = hwcat.find_controller(plcunits.config_of(cpu, answer))
                if not check['ok']:
                    raise IntakeError('; '.join(check['problems']))
                answer = answer if answer else 'нет'
            elif 'allowed_answers' in q:
                if type(answer) is not int or answer not in q['allowed_answers']:
                    raise IntakeError('подтвердите один шкаф (1) или добавьте однозначные подписи на листах')
            else:
                raise IntakeError('ответ не подтверждается текущими материалами — уточните документы и начните снова')
            if answer != clarifications.get(q['key']) and any(
                field in q for field in ('allowed_models', 'expected_models', 'expected_cpu')
            ):
                for signal in before['mechanism_ownership']['signals']:
                    if signal['unit'] == card['id']:
                        ownership_answers.pop('signal-channel:' + signal['id'], None)
            clarifications[q['key']] = answer
            # A bus or cabinet answer changes engineering inputs for this unit.
            if 'expected_cpu' not in q and 'expected_models' not in q:
                prior = picks.pop(card['id'], {})
                if 'ownership' in prior:
                    picks[card['id']] = {'ownership': prior['ownership']}
        pipe = plcstage.checked(str(root))
        state = _plan(before['digest'], before['manifest'], before, pipe['facts'], clarifications, picks, ownership_answers)
        changed_question = answers.get('question', '')
        if changed_question.startswith('behavior-') and answers.get('answer') is not None:
            reviews = {q['key']: q['answer'] for q in state['mechanism_ownership']['behaviors']['reviews']}
            previous_reviews = {q['key']: q['answer'] for q in before['mechanism_ownership']['behaviors']['reviews']}
            if changed_question.startswith('behavior-contract:'):
                mid = changed_question.removeprefix('behavior-contract:')
                actual = next((b['selection'] for b in state['mechanism_ownership']['behaviors']['rows']
                               if b['source_mechanism_id'] == mid), None)
                if not actual or not any(c['id'] == actual['choice'] and
                                         c.get('contract_sha256') == actual['contract_sha256'] for c in q['choices']):
                    raise IntakeError('контракт изменился; повторите разбор и выбор поведения')
            if reviews.get(changed_question) != answers['answer'] or (changed_question.startswith('behavior-role:') and any(
                k != changed_question and k.startswith('behavior-role:') and reviews.get(k) != v
                for k, v in previous_reviews.items()
            )):
                raise IntakeError('выбор поведения устарел или конфликтует с ранее выбранной ролью')
        old_conflicts = {q['key'] for q in _review_items(before['mechanism_ownership']) if 'conflict:' in q['key']}
        if ownership_answers != before.get('ownership_answers', {}) and any(
            'conflict:' in q['key'] and q['key'] not in old_conflicts for q in _review_items(state['mechanism_ownership'])
        ):
            raise IntakeError('привязка конфликтует с другим сигналом или PLC')
        _publish(root, pipe, state)
        return _project(state)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('start', 'read', 'clarify'))
    parser.add_argument('project_dir')
    parser.add_argument('--prepared', action='store_true', help='consume managed draw_project digest without PDF dependencies')
    parser.add_argument('--unit')
    parser.add_argument('--snapshot')
    parser.add_argument('--answers')
    args = parser.parse_args()
    try:
        if args.action == 'clarify':
            result = clarify(args.project_dir, args.unit, args.snapshot, json.loads(args.answers or '{}'))
        elif args.action == 'start':
            result = start(args.project_dir, prepared=args.prepared)
        else:
            result = read(args.project_dir)
    except (IntakeError, plcstage.StageError, plcunits.UnitError, OSError, json.JSONDecodeError) as exc:
        print(json.dumps({'status': 'error', 'error': str(exc)}, ensure_ascii=False))
        return 2
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
