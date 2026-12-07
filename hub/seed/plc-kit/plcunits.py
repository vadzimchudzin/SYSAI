"""The controllers of one object: a scheme may hold two lines, each with its own cabinet, controller and panel — one on
Machine Expert (ST or LD), the other on Haiwell Happy (only LD). Each such controller is a «unit» of the project:
`facts.units` in pipeline.json, and the stages «Программа ПЛК», «Компиляция», «Экраны» go once per unit
(«ПЛК 1», «ПЛК 2» …) — see plcstage.

    {"id": "PLC1", "title": "Шкаф 1 · приёмка", "controller": "TM241CE40R", "panel": "cMT3072XH",
     "language": "st", "link": "opcua", "cabinet": "ШУ-1", "src": "Э3 лист 2"}

`plan` is the first pass in code: from the models the agent found on the schemes it tells, for every unit, the program
the controller is made in, the languages that program accepts (Haiwell Happy — LD only, so ST is not offered), the
links the panel and the controller can both do with the one to recommend, the screen of the panel; and what is wrong
or missing — never a guess."""
import os
import re

import hwcat
import plclink

# The program a controller is made in and the languages of its program the agent can write.
PROGRAMS = {
    'machine_expert': {'title': 'Machine Expert', 'languages': ('st', 'ld'), 'recommend': 'st',
                       'why': 'генератор пишет ST; LD в Machine Expert читается и пишется, но программу по '
                              'спецификации на LD генератор пока не делает'},
    'haiwell_happy': {'title': 'Haiwell Happy', 'languages': ('ld',), 'recommend': 'ld',
                      'why': 'Haiwell Happy — только LD (лестница): ST у этой среды нет'},
}
LANGUAGE_TITLE = {'st': 'ST', 'ld': 'LD'}
ORDERS = ('parallel', 'sequential')   # all units stage by stage, or one unit to the end, then the next
FIELDS = ('id', 'title', 'controller', 'panel', 'language', 'link', 'style', 'cabinet', 'src')
ID = re.compile(r'[A-Za-z][A-Za-z0-9_]{0,15}$')
MAX_UNITS = 8


class UnitError(ValueError):
    pass


def program_of(model: str) -> dict:
    """{'program': 'machine_expert' | 'haiwell_happy' | '', 'vendor', 'cpu', 'note'} for a controller model."""
    model = str(model or '').strip()
    if not model:
        return {'program': '', 'vendor': '', 'cpu': None, 'note': 'модель контроллера не названа'}
    r = hwcat.find_controller(model)
    cpu = r['cpu']
    if cpu and cpu['vendor'] == 'Haiwell':
        return {'program': 'haiwell_happy', 'vendor': 'Haiwell', 'cpu': cpu, 'note': ''}
    if cpu and cpu['vendor'] == 'Schneider Electric':
        if str(cpu.get('family') or '').startswith('M221'):
            return {'program': '', 'vendor': cpu['vendor'], 'cpu': cpu,
                    'note': f'{cpu["model"]} (M221) делается в Machine Expert Basic — этот проект её не собирает'}
        return {'program': 'machine_expert', 'vendor': cpu['vendor'], 'cpu': cpu, 'note': ''}
    c = plclink.controller(model)
    if c.get('known') and c.get('tool') == 'Machine Expert':
        return {'program': 'machine_expert', 'vendor': 'Schneider Electric', 'cpu': None, 'note': ''}
    return {'program': '', 'vendor': '', 'cpu': None,
            'note': f'контроллера {model} нет в каталоге (hw_plc) — уточнить марку и серию у инженера'}


def _clean(units) -> list:
    if not isinstance(units, list) or not units:
        raise UnitError('units — список контроллеров: [{"controller": "TM241CE40R", "panel": "cMT3072XH"}, …]')
    if len(units) > MAX_UNITS:
        raise UnitError(f'контроллеров больше {MAX_UNITS} — это несколько объектов, заведите отдельные проекты')
    out, seen = [], set()
    for n, u in enumerate(units, 1):
        if not isinstance(u, dict):
            raise UnitError(f'контроллер {n}: нужен объект {{"controller", "panel", …}}')
        extra = sorted(set(u) - set(FIELDS))
        if extra:
            raise UnitError(f'контроллер {n}: нет полей {", ".join(extra)}; поля: {", ".join(FIELDS)}')
        x = {k: str(u.get(k) or '').strip() for k in FIELDS}
        x['id'] = x['id'] or f'PLC{n}'
        if not ID.match(x['id']):
            raise UnitError(f'контроллер {n}: id «{x["id"]}» — латиница и цифры, например PLC{n}')
        if x['id'].lower() in seen:
            raise UnitError(f'id «{x["id"]}» повторяется')
        seen.add(x['id'].lower())
        x['language'] = x['language'].lower()
        x['link'] = x['link'].lower()
        out.append(x)
    return out


def _links(controller: str, panel: str, wish: str) -> dict:
    """The links both devices can do, the recommended one marked — for the menu with the badge «рекомендую»."""
    d = plclink.decide(controller, panel, wish)
    c, p = d['controller'], d['panel']
    opts = []
    if c.get('known') and p.get('known'):
        ok = {plclink.OPCUA: bool(c.get('opcua') and p.get('opcua')),
              plclink.MODBUS_TCP: bool(c.get('ethernet') and p.get('ethernet')),
              plclink.MODBUS_RTU: c.get('serial') is not False}
        for kind in (plclink.OPCUA, plclink.MODBUS_TCP, plclink.MODBUS_RTU):
            if ok[kind]:
                opts.append({'link': kind, 'title': plclink.LINK_RU[kind].split(' (')[0]})
    rec = d['link'] or (opts[0]['link'] if opts else '')
    for o in opts:
        o['recommended'] = o['link'] == rec and len(opts) > 1
    return {'options': opts, 'recommended': rec, 'why': d['why'], 'ask': d['ask']}


def _key(text) -> str:
    return re.sub(r'\s+', ' ', str(text or '')).strip().lower()


def keep_ids(units, before) -> list:
    """The ids of the controllers do not follow the order of the list. The agent writes the list again (plc_units once
    more, after a restart) and may name the cabinets in another order: before, the second of the list became PLC2
    whatever it was, and the specification, the progress and the program of one cabinet went to the other (owner
    04.12: «он раз 6 создал 2 программы, потом отменил»). A unit without an id takes the id of the unit of the last
    pass with the same src, cabinet or title — or the same controller and panel, when only one has them; a new one takes
    the first free PLC<n>."""
    if not isinstance(units, list):
        return units
    old = [u for u in before or [] if isinstance(u, dict) and str(u.get('id') or '').strip()]
    taken = {str(u.get('id')).strip().lower() for u in units if isinstance(u, dict) and str(u.get('id') or '').strip()}
    free = [u for u in old if str(u['id']).strip().lower() not in taken]
    out = []
    for u in units:
        if not isinstance(u, dict) or str(u.get('id') or '').strip():
            out.append(u)
            continue
        hit = None
        for field in ('src', 'cabinet', 'title'):
            if not _key(u.get(field)):
                continue
            same = [o for o in free if _key(o.get(field)) == _key(u.get(field))]
            if len(same) == 1:
                hit = same[0]
                break
        if hit is None and _key(u.get('controller')):
            same = [o for o in free if (_key(o.get('controller')), _key(o.get('panel'))) == (_key(u.get('controller')), _key(u.get('panel')))]
            if len(same) == 1:
                hit = same[0]
        if hit is not None:
            free.remove(hit)
            taken.add(str(hit['id']).strip().lower())
            out.append({**u, 'id': str(hit['id']).strip()})
        else:
            out.append(u)
    n = 0
    for i, u in enumerate(out):
        if isinstance(u, dict) and not str(u.get('id') or '').strip():
            n += 1
            while f'plc{n}' in taken or any(str(o['id']).strip().lower() == f'plc{n}' for o in free):
                n += 1
            taken.add(f'plc{n}')
            out[i] = {**u, 'id': f'PLC{n}'}
    return out


# what the cabinet of a scheme is called on its sheets: «ШУ-1», «ШУ1», «Шкаф управления 2», «ЩУ-3»
_CABINET = re.compile(r'\b(Ш[УКС]|Щ[УС]|ШАУ|ШУН)[\s\-№]*\d{1,2}(?:\.\d)?\b')


def from_digest(dig: dict, known=None) -> dict:
    """The controllers of the object from the one pass over its schemes (drawing-kit project_digest): every processor
    the catalog knows, named on the sheets of a file, is a cabinet — with the modules and the panel named in the same
    file. A proposal for the first pass of plc_units, not a decision: what can be read two ways goes to `ask`.
    `known` — what is already settled (plcfind.facts): `cabinets:<file>` — the cabinets of one scheme, a number or
    their names, said by the engineer. One scheme often holds two cabinets on one model of processor (owner 04.12,
    «Золотой початок»): the sheet titles name them (ШУ-1, ШУ-2) — a unit each; nothing names them but the processor
    is drawn on several sheets — the question «сколько шкафов на этой схеме» goes to `questions`, asked once.
    -> {'units': [{title, controller, panel, cabinet, src}], 'modules': {src: [{model, count, pages}]}, 'ask': [...],
        'questions': [{key, question}]}"""
    known = known or {}
    units, modules, ask, questions = [], {}, [], []
    seen_cpu = {}
    for f in dig.get('files') or []:
        parts = f.get('parts') or {}
        cpus, mods, panels = [], [], []
        for model, where in parts.items():
            r = hwcat.find_controller(model)
            if r['cpu'] and not r['modules'] and not r['unknown']:
                cpus.append((r['cpu']['model'], where))
                continue
            if r['modules'] and not r['unknown'] and not r['cpu']:
                mods.append({'model': r['modules'][0]['model'], 'count': where['count'], 'pages': where['pages'][:12]})
                continue
            p = hwcat.find_panel(model)
            if p['found'] and not p.get('note'):
                panels.append((p['panel']['model'], where))
        if not cpus:
            continue
        modules[f['file']] = mods
        panel = ''
        if len(panels) == 1:
            panel = panels[0][0]
        elif panels:
            ask.append(f'{f["file"]}: на листах несколько панелей ({", ".join(p[0] for p in panels)}) — какая у какого шкафа?')
        cab = _cabinets(f)
        said = known.get(f'cabinets:{f["file"]}')
        if isinstance(said, str) and said.strip().isdigit():
            said = int(said.strip())
        if said == 1:
            said = None                    # the engineer said: one cabinet — the scheme stays one unit, its src the file
        elif isinstance(said, int) and said > 0:
            said = cab if len(cab) == said else [f'шкаф {n}' for n in range(1, said + 1)]
        elif isinstance(said, str) and said.strip():
            said = [x.strip() for x in said.replace(';', ',').split(',') if x.strip()]
        names = said if isinstance(said, list) and said else (cab if len(cab) > 1 and len(cpus) == 1 else [])
        if names and len(cpus) == 1:
            title = f.get('title') or os.path.splitext(os.path.basename(f['file']))[0]
            for name in names:
                units.append({'title': f'{title} · {name}', 'controller': cpus[0][0], 'src': f'{f["file"]} · {name}',
                              'cabinet': name})
            seen_cpu.setdefault(cpus[0][0], []).append(f['file'])
            if len(panels) == 1:
                ask.append(f'{f["file"]}: панель {panels[0][0]} на схеме одна, шкафов {len(names)} — она у какого?')
            if mods:
                ask.append(f'{f["file"]}: модули на листах — ' + ', '.join(m['model'] for m in mods)
                           + ' — сколько каждого у какого шкафа: допишите в controller шкафа')
            continue
        cpu_pages = cpus[0][1].get('pages') or [] if len(cpus) == 1 else []
        if len(cpus) == 1 and not cab and f'cabinets:{f["file"]}' not in known and cpus[0][1].get('count', 0) > 1 and len(cpu_pages) > 1:
            key = f'cabinets:{f["file"]}'
            questions.append({'key': key, 'question': f'{f["file"]}: процессор {cpus[0][0]} нарисован на листах '
                              f'{", ".join(map(str, cpu_pages[:8]))} — сколько шкафов (контроллеров) на этой схеме? '
                              'Ответ числом или именами шкафов через запятую.'})
        for n, (cpu, where) in enumerate(sorted(cpus, key=lambda c: min(c[1]['pages'] or [0])), 1):
            title = f.get('title') or os.path.splitext(os.path.basename(f['file']))[0]
            src = f['file'] if len(cpus) == 1 else f'{f["file"]} лист {min(where["pages"] or [0])}'
            unit = {'title': title if len(cpus) == 1 else f'{title} · {cpu}', 'controller': cpu, 'src': src}
            if panel and len(cpus) == 1:
                unit['panel'] = panel
            if len(cab) == 1 and len(cpus) == 1:
                unit['cabinet'] = cab[0]
            units.append(unit)
            seen_cpu.setdefault(cpu, []).append(f['file'])
        if len(cpus) > 1:
            ask.append(f'{f["file"]}: на одной схеме {len(cpus)} процессора ({", ".join(c[0] for c in cpus)}) — '
                       'это разные шкафы? чья панель какая?')
        if mods:
            ask.append(f'{f["file"]}: модули на листах — ' + ', '.join(f'{m["model"]} (листы {", ".join(map(str, m["pages"][:6]))})' for m in mods)
                       + ' — сколько каждого и в каком порядке на шине: допишите в controller («' + cpus[0][0]
                       + ' + 2×…»), иначе имена каналов модулей не подсказать')
    for cpu, files in seen_cpu.items():
        if len(files) > 1:
            ask.append(f'{cpu} назван в {len(files)} файлах ({", ".join(files)}) — один шкаф в двух документах или два шкафа?')
    if not units:
        ask.append('ни на одной схеме не найден процессор из каталога — назовите контроллеры по ТЗ (units)')
    ask += [q['question'] for q in questions]
    return {'units': units, 'modules': modules, 'ask': ask, 'questions': questions}


def _cabinets(f: dict) -> list:
    found = []
    for r in f.get('sheets') or []:
        for m in _CABINET.finditer(r.get('title') or ''):
            name = re.sub(r'[\s№]+', '', m.group(0)).replace('--', '-')
            if name not in found:
                found.append(name)
    return found


def saved_styles(program: str, controller: str, taken=()) -> list:
    """Styles saved with plc_style_save (~/.sysai/styles or SYSAI_STYLES): a card each next to the reference projects.
    A saved style is the profile of a Machine Expert project, so only for Machine Expert; its language is the language
    of most of its programs. These are the styles plc_generate applies itself (plcstyle.apply_to_spec)."""
    if program != 'machine_expert':
        return []
    import collections
    import plcrefs
    import plcstyle
    fam = plcrefs._family(controller)
    out = []
    for r in plcstyle.listing():
        if r['name'] in taken:
            continue
        try:
            st = plcstyle.load(r['name'])
        except plcstyle.StyleError:
            continue
        langs = collections.Counter(str(p.get('language') or '').upper() for p in (st.get('programs') or [])
                                    + (st.get('classes') or []) if p.get('language'))
        out.append({'id': r['name'], 'name': r['name'], 'controller': r['controller'],
                    'language': langs.most_common(1)[0][0] if langs else '', 'examples': r['classes'],
                    'mechanisms': [], 'same_controller': bool(fam) and plcrefs._family(r['controller']) == fam,
                    'numbered': False, 'saved': True})
    return out


def plan(units, order: str = 'parallel', library: str = '', before=None) -> dict:
    """The first pass over the controllers of the object.

    -> {'ok', 'order', 'units': [{id, title, controller, program, program_title, languages: [{language, title,
       recommended}], language, links: [{link, title, recommended}], link, panel, resolution, problems, ask}],
       'problems', 'facts': {'units': [...], 'order'}}"""
    units = _clean(keep_ids(units, before))
    order = str(order or 'parallel').strip().lower()
    if order not in ORDERS:
        raise UnitError('order: parallel (все контроллеры сразу, этап за этапом) или sequential (по очереди)')
    rows, problems = [], []
    for u in units:
        bad, ask = [], []
        prog = program_of(u['controller'])
        pr = PROGRAMS.get(prog['program'])
        if not pr:
            ask.append(prog['note'])
        langs = []
        if pr:
            for lang in pr['languages']:
                langs.append({'language': lang, 'title': LANGUAGE_TITLE[lang],
                              'recommended': lang == pr['recommend'] and len(pr['languages']) > 1})
            if u['language'] and u['language'] not in pr['languages']:
                bad.append(f'язык {u["language"].upper()} недоступен: {pr["why"]}')
            if not u['language'] and len(pr['languages']) == 1:
                u['language'] = pr['languages'][0]
        elif u['language'] and u['language'] not in LANGUAGE_TITLE:
            bad.append('language: st или ld')
        panel = {'model': u['panel'], 'resolution': None}
        if u['panel']:
            fp = hwcat.find_panel(u['panel'])
            if fp['found']:
                pn = fp['panel']
                panel = {'model': pn['model'], 'vendor': pn['vendor'], 'program': pn.get('program'),
                         'resolution': pn.get('resolution'), 'resolutions': pn.get('resolutions')}
            else:
                ask.append(f'панели {u["panel"]} нет в каталоге (hw_panel) — какая на самом деле?')
        lk = _links(u['controller'], u['panel'], u['link']) if u['controller'] and u['panel'] else \
            {'options': [], 'recommended': '', 'why': [], 'ask': []}
        if u['link'] and u['link'] not in {o['link'] for o in lk['options']} and lk['options']:
            bad.append(f'связь {u["link"]} не умеют оба устройства; можно: '
                       + ', '.join(o['title'] for o in lk['options']))
        if not u['link'] and len(lk['options']) == 1:
            u['link'] = lk['options'][0]['link']
        ask += [a for a in lk['ask'] if a not in ask]
        if not u['panel']:
            ask.append('панель этого шкафа не названа — есть ли у него своя панель?')
        if prog['cpu'] is None and prog['program']:
            ask.append(f'{u["controller"]}: модулей и каналов в каталоге нет — проверить по hw_plc')
        # the style: a reference project of the company the new program is written like (plcrefs, a card each)
        import plcrefs
        # a style is the manner of one language: an LD style is not for an ST program and the other way round
        want = u['language']
        sty = plcrefs.styles(prog['program'], u['controller'], want, library) if pr else []
        sty += saved_styles(prog['program'], u['controller'], [x['id'] for x in sty])
        if want:
            for x in sty:
                x['available'] = x['language'].lower() == want
                x['recommended'] = False
            sty.sort(key=lambda x: not x['available'])       # what can be picked first, the rest greyed after it
            rec = next((x for x in sty if x['available'] and x['same_controller']), None) or \
                next((x for x in sty if x['available']), None)
            if rec:
                rec['recommended'] = True
        if u.get('style') and sty:
            got = next((x for x in sty if x['id'] == u['style']), None)
            if not got:
                bad.append(f'стиля {u["style"]} нет среди образцов {pr["title"]}: можно ' + ', '.join(x['id'] for x in sty))
            elif not got['available']:
                bad.append(f'стиль {u["style"]} на {got["language"]} — для {u["language"].upper()} недоступен')
        rows.append({**u, 'styles': sty, 'program': prog['program'], 'program_title': pr['title'] if pr else '', 'vendor': prog['vendor'],
                     'languages': langs, 'links': lk['options'], 'link_recommended': lk['recommended'],
                     'link_why': lk['why'], 'panel_info': panel, 'problems': bad, 'ask': ask})
        problems += [f'{u["id"]}: {b}' for b in bad]
    panels = [r['panel'] for r in rows if r['panel']]
    facts_units = [{k: r[k] for k in FIELDS if r.get(k)} | ({'program': r['program']} if r['program'] else {})
                   | ({'choices': choices_of(r)} if choices_of(r) else {})
                   for r in rows]
    return {'ok': not problems, 'order': order, 'units': rows, 'problems': problems,
            'shared_panel': len(panels) != len(set(p.lower() for p in panels)) if panels else False,
            'facts': {'units': facts_units, 'order': order}}


def choices_of(row: dict) -> dict:
    """What the window offers in its menu for one controller: the languages its program accepts and the links both
    devices can do, the recommended one of each marked. Only what the catalog knows — an unknown controller or panel
    gives no list, and the window does not make one up (the agent asks)."""
    out = {}
    if row.get('languages'):
        out['languages'] = [l['language'] for l in row['languages']]
        rec = next((l['language'] for l in row['languages'] if l['recommended']), '')
        if rec:
            out['language_recommended'] = rec
    if row.get('links'):
        out['links'] = [o['link'] for o in row['links']]
        if row.get('link_recommended') and len(row['links']) > 1:
            out['link_recommended'] = row['link_recommended']
    if row.get('styles'):
        out['styles'] = [{k: x[k] for k in ('id', 'language', 'examples')} for x in row['styles']]   # no object names
        rec = next((x['id'] for x in row['styles'] if x.get('recommended')), '')
        if rec:
            out['style_recommended'] = rec
    return out


def text(p: dict) -> str:
    """The first pass as the agent tells it (one block per controller)."""
    lines = [f'Контроллеров: {len(p["units"])}'
             + ('' if len(p['units']) < 2 else
                f', делаем {"по очереди" if p["order"] == "sequential" else "все сразу, этап за этапом"}')]
    for n, u in enumerate(p['units'], 1):
        head = f'{n}. {u["id"]}' + (f' «{u["title"]}»' if u['title'] else '') + f': {u["controller"] or "?"}'
        head += f' → {u["program_title"]}' if u['program_title'] else ''
        lines.append(head)
        if u['languages']:
            lines.append('   язык: ' + ', '.join(l['title'] + (' (рекомендую)' if l['recommended'] else '')
                                              for l in u['languages'])
                         + (f'; выбран {u["language"].upper()}' if u['language'] else ''))
        pi = u['panel_info']
        if u['panel']:
            lines.append(f'   панель: {pi.get("model") or u["panel"]}'
                         + (f', {pi["resolution"]}' if pi.get('resolution') else ''))
        if u['links']:
            lines.append('   связь: ' + ', '.join(o['title'] + (' (рекомендую)' if o['recommended'] else '')
                                              for o in u['links'])
                         + (f'; выбрана {plclink.LINK_RU.get(u["link"], u["link"]).split(" (")[0]}' if u['link'] else ''))
        if u.get('styles'):
            lines.append('   стиль: ' + ', '.join(x['id'] + (' (рекомендую)' if x.get('recommended') else '')
                                              + ('' if x.get('available', True) else ' (не для этого языка)')
                                              for x in u['styles'][:8])
                         + (f'; выбран {u["style"]}' if u.get('style') else ''))
        lines += [f'   ✗ {b}' for b in u['problems']] + [f'   ? {a}' for a in u['ask']]
    if p.get('shared_panel'):
        lines.append('Одна модель панели у нескольких шкафов — это разные панели или одна на два контроллера? Уточнить.')
    return '\n'.join(lines)
