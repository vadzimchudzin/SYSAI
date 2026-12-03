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


def plan(units, order: str = 'parallel', library: str = '') -> dict:
    """The first pass over the controllers of the object.

    -> {'ok', 'order', 'units': [{id, title, controller, program, program_title, languages: [{language, title,
       recommended}], language, links: [{link, title, recommended}], link, panel, resolution, problems, ask}],
       'problems', 'facts': {'units': [...], 'order'}}"""
    units = _clean(units)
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
