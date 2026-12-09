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
import plcchan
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
# The programs a panel is made in — the fourth group of «Выбор»: the id the window and pipeline.json keep (the same
# as PANEL_PROGRAMS of lib/projects.js and plcstage.py: tests compare) and the name the catalog of panels gives.
PANEL_PROGRAMS = {'easybuilder': 'EasyBuilder Pro', 'oni': 'ONI Visual Studio'}
LINK_KINDS = (plclink.OPCUA, plclink.MODBUS_TCP, plclink.MODBUS_RTU)
ORDERS = ('parallel', 'sequential')   # all units stage by stage, or one unit to the end, then the next
# `panel` is the model the materials or the engineer named; `panel_program` — the program picked in «Выбор»
FIELDS = ('id', 'title', 'controller', 'panel', 'language', 'link', 'style', 'cabinet', 'src', 'panel_program',
          'revision', 'line_id', 'cabinet_id', 'spec_revision')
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
        return {'program': '', 'vendor': '', 'cpu': None,
                'family_hint': {'family': c['family'], 'program': 'machine_expert'},
                'note': f'{model}: точной модели нет в каталоге; {c["family"]} — только подсказка'}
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
        x['panel_program'] = x['panel_program'].lower()
        if x['panel_program'] and x['panel_program'] not in PANEL_PROGRAMS:
            raise UnitError(f'контроллер {n}: panel_program (среда панели) — ' + ' или '.join(PANEL_PROGRAMS))
        out.append(x)
    return out


def _both(a, b):
    """Two devices and one ability: both have it (True), one does not (False), the catalog does not say (None)."""
    if a is False or b is False:
        return False
    return True if a and b else None


def _can(c: dict, p: dict) -> dict:
    """The links a controller and a panel can do together, one by one: True, False, or None — the catalog does not say
    (whether an ONI panel is an OPC UA client). Modbus RTU goes by the serial line of the controller."""
    return {plclink.OPCUA: _both(c.get('opcua'), p.get('opcua')),
            plclink.MODBUS_TCP: _both(c.get('ethernet'), p.get('ethernet')),
            plclink.MODBUS_RTU: c.get('serial') is not False}


def _links(controller: str, panel: str, wish: str) -> dict:
    """The links both devices can do, the recommended one marked — for the menu with the badge «рекомендую»."""
    if not hwcat.find_controller(controller)['cpu']:
        return {'options': [], 'recommended': '', 'why': [],
                'ask': [f'{controller}: подтвердите точный артикул перед выбором связи']}
    d = plclink.decide(controller, panel, wish)
    c, p = d['controller'], d['panel']
    opts = []
    if c.get('known') and p.get('known'):
        ok = _can(c, p)
        for kind in LINK_KINDS:
            if ok[kind] is True:
                opts.append({'link': kind, 'title': plclink.LINK_RU[kind].split(' (')[0]})
    rec = d['link'] or (opts[0]['link'] if opts else '')
    for o in opts:
        o['recommended'] = o['link'] == rec and len(opts) > 1
    return {'options': opts, 'recommended': rec, 'why': d['why'], 'ask': d['ask']}


def panel_programs(controller: str, panel: str = '') -> list:
    """The programs the panel of a cabinet can be made in — the fourth group of «Выбор» (spec OD-1, item 7).

    One row per program of PANEL_PROGRAMS: {'program', 'title', 'available', 'why', 'links', 'links_unknown',
    'recommended', 'materials', 'model'}. The program of the panel the materials name carries `materials` and the
    model, and its links are the links of that model. Any other program stands for all its panels of the catalog: a
    link is in `links` when some panel of the program can do it with the controller, in `links_unknown` when the
    catalog does not say for any of them — that is not «cannot». A program is unavailable only when every link is
    known to be impossible with every panel of it, and `why` says so. A controller that is not in the table of plclink
    gives no rows: nothing is made up, the agent asks."""
    c = plclink.controller(controller)
    if not hwcat.find_controller(controller)['cpu'] or not c.get('known'):
        return []
    named = hwcat.find_panel(panel) if panel else {'found': False}
    mine = named['panel'] if named['found'] else {}
    rows = []
    for pid, title in PANEL_PROGRAMS.items():
        materials = mine.get('program') == title
        models = [panel] if materials else [r['model'] for r in hwcat.panels() if r.get('program') == title]
        # a series plclink has no facts about says nothing either way
        facts = [p for p in (plclink.panel(m) for m in models) if p.get('known')]
        can = dict.fromkeys(LINK_KINDS, False if facts else None)
        for p in facts:
            for kind, yes in _can(c, p).items():
                if yes is True or (yes is None and can[kind] is False):
                    can[kind] = yes
        links = [k for k in LINK_KINDS if can[k] is True]
        unknown = [k for k in LINK_KINDS if can[k] is None]
        available = bool(links or unknown)
        rows.append({'program': pid, 'title': title, 'available': available,
                     'why': '' if available else f'ни одна панель {title} из каталога не умеет связь с {c["model"]}',
                     'links': links, 'links_unknown': unknown, 'recommended': links[0] if len(links) > 1 else '',
                     'materials': materials, 'model': mine['model'] if materials else ''})
    return rows


def _panel_choice(e: dict) -> dict:
    """A row of panel_programs as pipeline.json keeps it (plcstage._choices passes exactly these fields)."""
    out = {'id': e['program'], 'available': e['available'], 'links': list(e['links'])}
    if not e['available']:
        out['why'] = e['why']
    if e['links_unknown']:
        out['links_unknown'] = list(e['links_unknown'])
    if e['recommended']:
        out['link_recommended'] = e['recommended']
    if e['materials']:
        out['materials'] = True
        out['model'] = e['model']
    return out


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


# the findings key of the modules of one cabinet as the engineer said them: «modules:<src of the unit>»
MODULES_KEY = 'modules:'
_LABEL = re.compile(r'([IQ])(\d{1,2})$')            # a channel label of a discrete module as a sheet writes it
_NO_MODULES = ('0', 'нет', 'без модулей', 'no', 'none', '-', '—')


def config_of(cpu: str, modules) -> str:
    """«TM241CE40T + 2×TM3DI32K + TM3DQ32TK»: the processor and its modules in the order of the bus — the string
    project.controller, plc_channels and the build read. The same model in a row is written once with its count."""
    parts, n, last = [str(cpu)], 0, None
    for m in list(modules) + [None]:
        if m == last:
            n += 1
            continue
        if last is not None:
            parts.append(last if n == 1 else f'{n}×{last}')
        last, n = m, 1
    return ' + '.join(parts)


def fuller(have: str, said: str) -> str:
    """The controller string to keep of two: `said` when `have` is empty, or when `have` is the processor alone and
    `said` is the same processor with its modules. A string that names modules is never replaced."""
    have, said = str(have or '').strip(), str(said or '').strip()
    if not have or not said:
        return have or said
    a, b = hwcat.find_controller(have), hwcat.find_controller(said)
    if a['cpu'] and b['cpu'] and a['cpu']['model'] == b['cpu']['model'] and not a['modules'] and not a['unknown'] \
            and b['modules'] and not b['unknown']:
        return said
    return have


def _module_row(name: str, cache: dict):
    """The catalog row of a module named on a sheet, or None (a processor, a panel, a word the catalog does not know)."""
    key = hwcat.norm(name)
    if key not in cache:
        r = hwcat.find_controller(name) if key else {'modules': [], 'unknown': [], 'cpu': None}
        cache[key] = r['modules'][0] if r['modules'] and not r['unknown'] and not r['cpu'] else None
    return cache[key]


def bus_of(f: dict, cpu: dict, mods: list) -> dict:
    """The modules of one cabinet in the order of its bus, read from the sheets of its scheme — only where the sheets
    say it one way. A module is drawn with its channel labels on a sheet of its own or on a few in a row, and the
    sheets go in the order of the bus: a label that comes again (I0 after I0…I15) begins the next module of the same
    model, a sheet that goes on (I16… after I0…I15) is the same module, and a module counts only when all its
    channels are drawn (a half-read module could be one or two). What the sheets do not say is not guessed —
    it goes to `doubts`, and the engineer is asked (owner 07.12: the modules never reached project.controller, the
    build put 4 variables of 12 on the channels and the agent built the project again and again).
    -> {'modules': [{'model', 'pages'}], 'doubts': [str]}"""
    cache, pages = {}, {}
    for c in f.get('channels') or []:
        row = _module_row(c.get('module') or '', cache) if isinstance(c, dict) else None
        if row is not None:
            pages.setdefault(c.get('page') or 0, {}).setdefault(row['model'], (row, set()))[1].add(
                str(c.get('channel') or '').upper())
    found, doubts = [], []
    for page in sorted(pages):
        if len(pages[page]) > 1:
            doubts.append(f'на листе {page} каналы двух модулей ({", ".join(sorted(pages[page]))}) — какой на шине раньше')
            continue
        (model, (row, labels)), = pages[page].items()
        odd = sorted(x for x in labels if not _LABEL.match(x)
                     or int(_LABEL.match(x).group(2)) >= int(row.get('di' if x[0] == 'I' else 'do') or 0))
        if odd:
            doubts.append(f'на листе {page} у {model} подписаны каналы {", ".join(odd[:6])}, которых у этой модели нет')
            continue
        last = found[-1] if found and found[-1]['model'] == model else None
        if last and not last['labels'] & labels:
            last['labels'] |= labels
            last['pages'].append(page)
        else:
            found.append({'model': model, 'pages': [page], 'labels': set(labels)})
    for m in found:
        row = _module_row(m['model'], cache)
        total = int(row.get('di') or 0) + int(row.get('do') or 0)
        if len(m['labels']) != total:
            doubts.append(f'у {m["model"]} на листах {", ".join(map(str, m["pages"][:6]))} подписано каналов '
                          f'{len(m["labels"])} из {total} — один это модуль или несколько, по листам не видно')
    drawn = {m['model'] for m in found}
    for m in mods:
        if m['model'] not in drawn and not any(m['model'] in d for d in doubts):
            doubts.append(f'{m["model"]} назван (листы {", ".join(map(str, m["pages"][:6]))}), а его каналов на листах нет')
    limit = (cpu or {}).get('max_modules')
    if limit is not None and len(found) > limit:
        doubts.append(f'по листам модулей {len(found)}, а на {cpu["model"]} их не больше {limit} без модулей расширения шины')
    return {'modules': [{'model': m['model'], 'pages': m['pages']} for m in found], 'doubts': doubts}


def bus_names(cpu: str, modules: list, origin: str) -> list:
    """The modules of a cabinet under the names their channels are written with — Module_1 … in Machine Expert, M1 …
    in Haiwell Happy: the names are those of plcchan, the one place that knows them, so what plc_units says of the bus
    is what plc_channels and the check of the specification read. A module with no place of its own in the names
    (the ends of a bus expansion) is left out. -> [{device, model, from, pages?}]"""
    try:
        devices = plcchan.channels(config_of(cpu, [m['model'] for m in modules]))['devices']
    except plcchan.ChannelError:
        return []                           # a processor the channel catalog does not make (M221): no names to give
    rows = []
    for d in devices:
        slot = d.get('slot') or 0
        if slot < 1 or slot > len(modules):
            continue                        # the processor itself
        row = {'device': d['device'], 'model': d['model'], 'from': origin}
        if modules[slot - 1].get('pages'):
            row['pages'] = modules[slot - 1]['pages']
        rows.append(row)
    return rows


def _said_modules(cpu: str, said) -> tuple:
    """The modules of a cabinet as the engineer answered: «2×TM3DI32K + TM3DQ32TK», a list, «нет».
    -> (the models in the order of the bus | None when the answer does not read, what is wrong with it)"""
    text = ' + '.join(map(str, said)) if isinstance(said, list) else str(said if said is not None else '').strip()
    if text.lower() in _NO_MODULES or said == 0:
        return [], ''
    r = hwcat.find_controller(text)
    if r['unknown']:
        return None, f'моделей {", ".join(map(str, r["unknown"]))} в каталоге нет (hw_plc)'
    if r['cpu'] and hwcat.norm(r['cpu']['model']) != hwcat.norm(cpu):
        return None, f'назван другой процессор — {r["cpu"]["model"]}, а у шкафа {cpu}'
    if not r['modules']:
        return None, 'модули не названы'
    return [m['model'] for m in r['modules']], ''


def _modules_of(src: str, cpu: str, mods: list, known: dict, out: dict, drawn=None) -> str:
    """The controller of one cabinet with its modules: as the engineer said them (findings `modules:<src>`), else as
    the sheets say them one way (`drawn` — bus_of), else the processor alone and one question, asked once."""
    key = MODULES_KEY + src
    if key in known:
        said, wrong = _said_modules(cpu, known[key])
        if said is not None:
            if said:
                out['bus'][src] = bus_names(cpu, [{'model': m} for m in said], 'ответ инженера')
            return config_of(cpu, said)
        out['ask'].append(f'{src}: ответ о модулях «{known[key]}» не прочитан — {wrong}. Запишите его снова: plc_findings '
                          f'{{project_dir, answer: [{{key: "{key}", answer: "2×TM3DI32K + TM3DQ32TK"}}]}} — модели по '
                          'порядку на шине, или «нет»')
        return cpu
    if drawn and drawn['modules'] and not drawn['doubts']:
        out['bus'][src] = bus_names(cpu, drawn['modules'], 'листы схемы')
        out['read'].append(f'{src}: модули по листам схемы — ' + ', '.join(
            f'{m["device"]} — {m["model"]} (лист{"ы" if len(m["pages"]) > 1 else ""} {", ".join(map(str, m["pages"][:6]))})'
            for m in out['bus'][src])
            + f' — записаны в controller. Сверьте со схемой; не так — plc_findings {{project_dir, answer: [{{key: "{key}", '
              'answer: "модели по порядку на шине"}]} и plc_units снова')
        return config_of(cpu, [m['model'] for m in drawn['modules']])
    if mods:
        why = ('; '.join(drawn['doubts']) + ' — ') if drawn and drawn['doubts'] else ''
        out['questions'].append({'key': key, 'question': f'{src}: модули на листах — ' + ', '.join(
            f'{m["model"]} (листы {", ".join(map(str, m["pages"][:6]))})' for m in mods)
            + f' — {why}сколько каждого у этого шкафа и в каком порядке на шине? Ответ — модели по порядку: «'
            + ' + '.join(m['model'] for m in mods) + f'», одинаковые подряд — «2×{mods[0]["model"]}» (или «нет»). '
              f'Запишите его: plc_findings {{project_dir, answer: [{{key: "{key}", answer: "…"}}]}} — он сам встанет в '
              f'controller ({cpu} + …) при следующем plc_units; без него каналы модулей в проект не лягут'})
    return cpu


def from_digest(dig: dict, known=None) -> dict:
    """The controllers of the object from the one pass over its schemes (drawing-kit project_digest): every processor
    the catalog knows, named on the sheets of a file, is a cabinet — with the modules and the panel named in the same
    file. A proposal for the first pass of plc_units, not a decision: what can be read two ways goes to `ask`.
    `known` — what is already settled (plcfind.facts): `cabinets:<file>` — the cabinets of one scheme, a number or
    their names, said by the engineer. One scheme often holds two cabinets on one model of processor (owner 04.12,
    «Золотой початок»): the sheet titles name them (ШУ-1, ШУ-2) — a unit each; nothing names them but the processor
    is drawn on several sheets — the question «сколько шкафов на этой схеме» goes to `questions`, asked once.
    The modules of a cabinet go into its `controller` («TM241CE40T + 2×TM3DI32K + TM3DQ32TK») by themselves — from
    the sheets when they say the bus one way (bus_of), from the engineer's answer `modules:<src>` otherwise: the
    specification, plc_channels and the build all read that one string.
    -> {'units': [{title, controller, panel, cabinet, src}], 'modules': {src: [{model, count, pages}]}, 'ask': [...],
        'questions': [{key, question}], 'bus': {src: [{device, model, pages, from}]}, 'read': [what the sheets said]}"""
    known = known or {}
    units, modules, ask, questions = [], {}, [], []
    out = {'ask': ask, 'questions': questions, 'bus': {}, 'read': []}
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
                src = f'{f["file"]} · {name}'
                # which sheets are whose cabinet the pass does not say: the modules of each are asked, not guessed
                units.append({'title': f'{title} · {name}', 'controller': _modules_of(src, cpus[0][0], mods, known, out),
                              'src': src, 'cabinet': name})
            seen_cpu.setdefault(cpus[0][0], []).append(f['file'])
            if len(panels) == 1:
                ask.append(f'{f["file"]}: панель {panels[0][0]} на схеме одна, шкафов {len(names)} — она у какого?')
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
            drawn = bus_of(f, hwcat.find_controller(cpu)['cpu'], mods) if len(cpus) == 1 else None
            unit = {'title': title if len(cpus) == 1 else f'{title} · {cpu}', 'src': src,
                    'controller': _modules_of(src, cpu, mods, known, out, drawn)}
            if panel and len(cpus) == 1:
                unit['panel'] = panel
            if len(cab) == 1 and len(cpus) == 1:
                unit['cabinet'] = cab[0]
            units.append(unit)
            seen_cpu.setdefault(cpu, []).append(f['file'])
        if len(cpus) > 1:
            ask.append(f'{f["file"]}: на одной схеме {len(cpus)} процессора ({", ".join(c[0] for c in cpus)}) — '
                       'это разные шкафы? чья панель какая?')
    for cpu, files in seen_cpu.items():
        if len(files) > 1:
            ask.append(f'{cpu} назван в {len(files)} файлах ({", ".join(files)}) — один шкаф в двух документах или два шкафа?')
    if not units:
        ask.append('ни на одной схеме не найден процессор из каталога — назовите контроллеры по ТЗ (units)')
    ask += [q['question'] for q in questions]
    return {'units': units, 'modules': modules, 'ask': ask, 'questions': questions, 'bus': out['bus'], 'read': out['read']}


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
    of most of its programs. These are the styles plc_generate applies itself (plcstyle.apply_to_spec). A style whose
    name the menu does not keep (plcstyle.in_menu) is no card: plc_style_list names it with that note."""
    if program != 'machine_expert':
        return []
    import collections
    import plcrefs
    import plcstyle
    fam = plcrefs._family(controller)
    out = []
    for r in plcstyle.listing():
        if r['name'] in taken or not r['in_menu']:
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
        # the program of the panel: the one the panel of the materials is made in, or the one picked in «Выбор»
        envs = panel_programs(u['controller'], u['panel'])
        named = next((e for e in envs if e['materials']), None)
        if named and lk['recommended'] in named['links'] and len(named['links']) > 1:
            named['recommended'] = lk['recommended']
        env = next((e for e in envs if e['program'] == u['panel_program']), None)
        offered, link_rec = lk['options'], lk['recommended']
        if env and not env['available']:
            bad.append(f'среда панели {env["title"]} недоступна: {env["why"]}')
        elif env and not env['materials']:
            # another program than the panel of the materials is made in, or the materials name no panel: the links
            # are those the panels of the picked program are known to do, and the model of the panel is asked
            offered = [{'link': k, 'title': plclink.LINK_RU[k].split(' (')[0], 'recommended': k == env['recommended']}
                       for k in env['links']]
            link_rec = env['recommended']
            ask.append(f'выбрана среда панели {env["title"]}'
                       + (f', а панель из материалов {named["model"]} — {named["title"]}' if named else '')
                       + f': какая модель панели {env["title"]} у этого шкафа?')
        if u['link'] and u['link'] not in {o['link'] for o in offered} and offered:
            bad.append(f'связь {u["link"]} не умеют оба устройства; можно: '
                       + ', '.join(o['title'] for o in offered))
        if not u['link'] and len(offered) == 1:
            u['link'] = offered[0]['link']
        ask += [a for a in lk['ask'] if a not in ask]
        if not u['panel'] and not (env and env['available']):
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
                     'family_hint': prog.get('family_hint'), 'languages': langs, 'links': offered, 'link_recommended': link_rec,
                     'link_why': lk['why'], 'panel_info': panel, 'panel_programs': envs, 'problems': bad, 'ask': ask})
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
    if row.get('panel_programs'):
        out['panels'] = [_panel_choice(e) for e in row['panel_programs']]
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
        if u.get('panel_programs'):
            lines.append('   среда панели: ' + ', '.join(
                e['title'] + (' (из материалов)' if e['materials'] else '')
                + ('' if e['available'] else f' (недоступна: {e["why"]})') for e in u['panel_programs'])
                + (f'; выбрана {PANEL_PROGRAMS[u["panel_program"]]}' if u.get('panel_program') else ''))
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
