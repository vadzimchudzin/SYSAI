"""The course of a project «с нуля под ключ»: `pipeline.json` in the project folder.

The agent marks where the work is (the tool `plc_stage_update`); the window «Агент SYSAI» shows it as a strip of
stages over the project, and the next agent (or the same one tomorrow) reads it instead of guessing. The stages go in
this order; a stage is `todo`, `work`, `done` or `problem` (something the engineer must settle — the note says what).
"""
import contextlib
import datetime
import hashlib
import json
import os
import re
import time
import tempfile

import hwcat
import plcchan
import plcrecord
import plcspec

FILE = 'pipeline.json'
STAGES = [
    ('materials', 'Материалы', 'Прочитаны ТЗ и схемы; перечень механизмов и сигналов в project.md'),
    ('decisions', 'Решения', 'Контроллер, панель, связь (OPC UA / Modbus), стиль'),
    ('plc', 'Программа ПЛК', 'Файлы ST в plc/, проверка plc_check без ошибок'),
    ('build', 'Компиляция', 'Проект Machine Expert собран и скомпилирован без ошибок'),
    ('hmi', 'Экраны', 'Проект панели в hmi/, теги привязаны, cmtp_check без ошибок'),
    ('docs', 'Документы', 'Руководство пользователя и паспорт в docs/'),
]
STATES = ('todo', 'work', 'done', 'problem')
FACTS = ('scope', 'controller', 'panel', 'resolution', 'link', 'language', 'style', 'machine_expert', 'project_file', 'hmi_file',
         'doc_file', 'units', 'order')
# An object with several controllers (two lines, two cabinets — one on Machine Expert, the other on Haiwell): the
# fact `units` lists them ([{id, title, controller, panel, language, link, …}], see plcunits), and these stages go once
# per controller — «ПЛК 1 · Программа», «ПЛК 2 · Программа»… Materials, decisions and documents stay one for the object.
# `order`: parallel — every controller stage by stage (the strip shows a stage with a mark per controller);
# sequential — one controller to the end, then the next (the strip gets a step per controller: ПЛК 1, ПЛК 2…).
UNIT_STAGES = ('plc', 'build', 'hmi')
ORDERS = ('parallel', 'sequential')
# `style` — the reference project the program of this controller is written like: picked in the window's menu or by
# plc_units; without it here every plc_stage_update dropped the pick and the style cards «reset» (просьба владельца 04.12).
# `panel_program` — the program of the panel picked in the window's menu (the fourth group of «Выбор»); `panel` stays
# the model the materials or the engineer named.
UNIT_FIELDS = ('id', 'title', 'controller', 'panel', 'language', 'link', 'style', 'cabinet', 'src', 'program',
               'panel_program', 'revision', 'line_id', 'cabinet_id', 'spec_revision')
# The scope of a project, chosen when it is created: the whole of it, only the PLC program, only the panel screens.
# The stages a scope leaves out are skipped: they are not work to do, and a later stage closes without them.
# No scope written down — the whole project (projects made before the scope existed).
SCOPES = ('full', 'plc', 'hmi')
SKIP = {'full': (), 'plc': ('hmi',), 'hmi': ('plc', 'build')}
# The language of the PLC program: ST (text) or LD (ladder). Which one a controller's program accepts — plc_formats.
LANGUAGES = ('st', 'ld')
# The links of a panel and a controller (the same as plclink: OPCUA, MODBUS_TCP, MODBUS_RTU).
LINKS = ('opcua', 'modbus_tcp', 'modbus_rtu')
# The programs a panel is made in (the same as plcunits.PANEL_PROGRAMS: a test compares).
PANEL_PROGRAMS = ('easybuilder', 'oni')
# the number of a reference project as the window accepts it (lib/projects.js menuOf): «630-01-LD»
STYLE_ID = re.compile(r'[\w.-]{1,40}', re.ASCII)


def skipped(facts: dict) -> tuple:
    """The stages the scope of the project leaves out."""
    return SKIP.get(facts.get('scope') or 'full', ())


class StageError(ValueError):
    pass


def read(project_dir: str) -> dict:
    """The pipeline of the project (an empty one when the file is not there or is broken)."""
    data = {}
    try:
        with open(os.path.join(project_dir, FILE), encoding='utf-8-sig') as f:
            data = json.load(f)
    except (OSError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    stages = data.get('stages') if isinstance(data.get('stages'), dict) else {}
    out = {'version': 1, 'stages': {}, 'facts': {}}
    for key, _, _ in STAGES:
        s = stages.get(key) if isinstance(stages.get(key), dict) else {}
        state = s.get('state') if s.get('state') in STATES else 'todo'
        out['stages'][key] = {'state': state, 'note': str(s.get('note') or '')[:500], 'updated': str(s.get('updated') or '')}
    facts = data.get('facts') if isinstance(data.get('facts'), dict) else {}
    out['facts'] = {k: facts[k] for k in FACTS if facts.get(k) not in (None, '')}
    # one broken row (written by hand, by an older window) costs that row, not the whole list: before, read() dropped
    # every controller, the tree went back to «не выбран» and the agent began the project again (owner 04.12)
    units = _units_lenient(out['facts'].get('units'))
    if (out['facts'].get('units') and
            (not isinstance(out['facts']['units'], list) or len(units) != len(out['facts']['units']))):
        out['unit_roster_error'] = True
    if units:
        out['facts']['units'] = units
    else:
        out['facts'].pop('units', None)
    if out['facts'].get('order') not in ORDERS:
        out['facts'].pop('order', None)
    saved = data.get('units') if isinstance(data.get('units'), dict) else {}
    out['units'] = {}
    if len(units) > 1:
        for u in units:
            src = saved.get(u['id']) if isinstance(saved.get(u['id']), dict) else {}
            row = {}
            for key in UNIT_STAGES:
                s = src.get(key) if isinstance(src.get(key), dict) else {}
                row[key] = {'state': s.get('state') if s.get('state') in STATES else 'todo',
                            'note': str(s.get('note') or '')[:500], 'updated': str(s.get('updated') or '')}
            out['units'][u['id']] = row
        for key in UNIT_STAGES:
            out['stages'][key] = _together([out['units'][u['id']][key] for u in units])
    model = _model(data.get('model'))
    if model:
        out['model'] = dict(model, updated=str(data['model'].get('updated') or ''))
    return out


def checked(project_dir: str) -> dict:
    """read() for the places that take a choice of the engineer from the file (the style of a cabinet): no file is an
    empty pipeline as before, but a file that is there and does not read is an error with its name. read() takes it
    for an empty one so that the strip of stages still draws; there «broken» would pass for «nothing was picked»."""
    path = os.path.join(project_dir, FILE)
    try:
        with open(path, encoding='utf-8-sig') as f:
            data = json.load(f)
    except FileNotFoundError:
        return read(project_dir)
    except OSError as exc:
        raise StageError(f'{path} не читается: {exc}') from None
    except ValueError:
        raise StageError(f'{path} повреждён (это не JSON): выбор шкафа из него не прочитать. Исправьте файл или '
                         f'верните его из копии, потом повторите') from None
    if not isinstance(data, dict):
        raise StageError(f'{path} повреждён (в нём не объект JSON): выбор шкафа из него не прочитать. Исправьте файл '
                         f'или верните его из копии, потом повторите')
    return read(project_dir)


MODEL_TIER = re.compile(r'[a-z]{1,16}')


def _model(value) -> dict:
    """The level of the model chosen for the next stage and why (plcmodel.pick): {tier, stage, pinned, reason} and
    `wanted` — the level the project asks for when the profile does not allow it. Anything else is dropped."""
    if not isinstance(value, dict) or not str(value.get('reason') or '').strip():
        return {}

    def tier(key):
        return value[key] if isinstance(value.get(key), str) and MODEL_TIER.fullmatch(value[key]) else ''
    stage = value.get('stage') if value.get('stage') in [k for k, _, _ in STAGES] else ''
    out = {'tier': tier('tier'), 'stage': stage, 'pinned': value.get('pinned') is True,
           'reason': str(value['reason']).strip()[:500]}
    if tier('wanted'):
        out['wanted'] = tier('wanted')
    return out


def _units(value) -> list:
    """The controllers of the object as written in the facts; a broken list is refused, not half-read."""
    if value in (None, '', []):
        return []
    if not isinstance(value, list):
        raise StageError('units — список контроллеров: [{"id": "PLC1", "controller": "TM241CE40R", …}, …]')
    out, seen = [], set()
    for n, u in enumerate(value, 1):
        if not isinstance(u, dict):
            raise StageError(f'units: контроллер {n} — объект {{"id", "controller", "panel", …}}')
        x = {k: str(u[k]).strip() for k in UNIT_FIELDS if u.get(k) not in (None, '')}
        x['id'] = x.get('id') or f'PLC{n}'
        ch = _choices(u.get('choices'))
        if ch:
            x['choices'] = ch
        if not x['id'].replace('_', '').isalnum() or not x['id'].isascii() or len(x['id']) > 16:
            raise StageError(f'units: id «{x["id"]}» — латиница и цифры, например PLC{n}')
        if x['id'].lower() in seen:
            raise StageError(f'units: id «{x["id"]}» повторяется')
        if x.get('language') and x['language'] not in LANGUAGES:
            raise StageError(f'units: {x["id"]}: language — st или ld')
        if x.get('panel_program') and x['panel_program'] not in PANEL_PROGRAMS:
            raise StageError(f'units: {x["id"]}: panel_program (среда панели) — ' + ' или '.join(PANEL_PROGRAMS))
        seen.add(x['id'].lower())
        out.append(x)
    return out


def _units_lenient(value) -> list:
    """The controllers that read; a broken one is skipped, the others stay."""
    if not isinstance(value, list):
        return []
    out, seen = [], set()
    for n, u in enumerate(value, 1):
        try:
            x = _units([dict(u, id=u.get('id') or f'PLC{n}')] if isinstance(u, dict) else [u])[0]
        except StageError:
            continue
        if x['id'].lower() in seen:
            continue
        seen.add(x['id'].lower())
        out.append(x)
    return out


def _stable_ids(value, before: list):
    """A cabinet keeps its id. A controller written without an id takes the id it had (by src, cabinet, title — see
    plcunits.keep_ids), not the place in the list; a controller written with the id another cabinet had (the same src,
    another id) is refused: its specification, progress and program would land on the other cabinet (owner 04.12)."""
    if not isinstance(value, list):
        return value
    import plcunits
    value = plcunits.keep_ids(value, before)
    by_src = {}
    for u in before or []:
        if isinstance(u, dict) and u.get('id') and str(u.get('src') or '').strip():
            by_src.setdefault(' '.join(str(u['src']).split()).lower(), []).append(str(u['id']))
    for u in value:
        if not isinstance(u, dict) or not str(u.get('src') or '').strip() or not u.get('id'):
            continue
        was = by_src.get(' '.join(str(u['src']).split()).lower()) or []
        if len(was) == 1 and was[0].lower() != str(u['id']).strip().lower():
            raise StageError(f'units: шкаф «{u["src"]}» уже {was[0]}, а записан как {u["id"]} — id шкафа не меняется '
                             f'(спецификация, ход и программа {was[0]} — его). Запишите его как {was[0]} или без id.')
    return value


def _merge_units(new: list, before: list, drop=()) -> list:
    """facts.units from the agent names the controllers it writes about: those are replaced, the others stay. Before, a
    list with one controller (the agent answering «Связь» for PLC2) erased PLC1 and the per-controller progress, and
    the project began again (owner 04.12). A controller goes only when `drop_units` names it."""
    drop = {str(d).lower() for d in drop or ()}
    named = {u['id'].lower(): u for u in new}
    out = []
    for u in before:
        if not isinstance(u, dict) or not u.get('id') or u['id'].lower() in drop:
            continue
        out.append(named.pop(u['id'].lower(), u))
    out += [u for u in new if u['id'].lower() in named and u['id'].lower() not in drop]
    return out


# the program of the panel goes before the link: the links offered are those of the picked program
PICKS = ('language', 'panel_program', 'link', 'style')


def _cpu(controller) -> str:
    """The processor of a controller string («TM241CE40T + 2×TM3DI32K» -> «tm241ce40t»), for comparing."""
    return str(controller or '').split('+')[0].strip().lower()


def _keep_picks(units: list, before: list) -> list:
    """The agent writes the list of controllers again (plc_units once more): what the person picked in the window's
    menu (language, link, style) stays on the same controller when the new list names none and the new menu still
    offers it — before, the cards «reset» to nothing picked (просьба владельца 04.12)."""
    old = {u['id'].lower(): u for u in before if isinstance(u, dict) and u.get('id')}
    for x in units:
        was = old.get(x['id'].lower())
        if was and not x.get('controller') and was.get('controller'):
            # a list without the models (only ids and links) does not unchoose the hardware: the tree showed
            # «ПЛК 1 — не выбран» in the middle of the program stage (owner 04.12)
            x['controller'] = was['controller']
            for k in ('panel', 'program', 'title', 'cabinet', 'src'):
                if not x.get(k) and was.get(k):
                    x[k] = was[k]
            if not x.get('choices') and was.get('choices'):
                x['choices'] = was['choices']
        for k in ('revision', 'line_id', 'cabinet_id', 'spec_revision'):
            if was and k not in x and k in was:
                x[k] = was[k]
        # the same processor is the same hardware choice: its modules, found by the schemes on a later pass
        # («TM241CE40T» → «TM241CE40T + 2×TM3DI32K»), do not unpick the language, the link and the style
        if not was or _cpu(was.get('controller')) != _cpu(x.get('controller')):
            continue
        if not x.get('panel') and was.get('panel'):
            x['panel'] = was['panel']
        ch = x.get('choices') or {}
        envs = {p['id']: p for p in ch.get('panels') or []}
        offer = {'language': ch.get('languages'), 'link': ch.get('links'),
                 'style': [s['id'] for s in ch.get('styles') or []] or None,
                 'panel_program': [i for i, p in envs.items() if p['available']] or None}
        for k in PICKS:
            if k == 'link' and x.get('panel_program') in envs:
                offer['link'] = envs[x['panel_program']]['links']   # as the window's menu counts them (menuOf)
            if x.get(k) or not was.get(k):
                continue
            if offer[k] is not None and was[k] not in offer[k]:
                continue   # the new menu does not offer it (another program, another panel): the person picks again
            x[k] = was[k]
    return units


def _choices(value) -> dict:
    """The menu of a controller as plc_units wrote it (languages, links, the recommended ones); anything else is dropped."""
    if not isinstance(value, dict):
        return {}
    out = {}
    langs = [x for x in value.get('languages') or [] if x in LANGUAGES] if isinstance(value.get('languages'), list) else []
    links = [x for x in value.get('links') or [] if x in LINKS] if isinstance(value.get('links'), list) else []
    if langs:
        out['languages'] = langs
        if value.get('language_recommended') in langs:
            out['language_recommended'] = value['language_recommended']
    if links:
        out['links'] = links
        if value.get('link_recommended') in links:
            out['link_recommended'] = value['link_recommended']
    # the style cards (plc_units → plcrefs): the number and the language of each reference project, nothing else
    styles = []
    for x in value.get('styles') if isinstance(value.get('styles'), list) else []:
        if not isinstance(x, dict) or not isinstance(x.get('id'), str) or not STYLE_ID.fullmatch(x['id']):
            continue
        row = {'id': x['id']}
        if str(x.get('language') or '').upper() in ('ST', 'LD'):
            row['language'] = str(x['language']).upper()
        if isinstance(x.get('examples'), int) and not isinstance(x.get('examples'), bool):
            row['examples'] = x['examples']
        styles.append(row)
    if styles:
        out['styles'] = styles[:24]
        if value.get('style_recommended') in {x['id'] for x in styles}:
            out['style_recommended'] = value['style_recommended']
    # the programs of the panel (plc_units → plcunits.panel_programs): which can be picked and why not, the links the
    # panels of each can do with the controller, the one the panel of the materials is made in
    panels = []
    for x in value.get('panels') if isinstance(value.get('panels'), list) else []:
        if not isinstance(x, dict) or x.get('id') not in PANEL_PROGRAMS or any(p['id'] == x['id'] for p in panels):
            continue
        row = {'id': x['id'], 'available': x.get('available') is not False,
               'links': [k for k in x['links'] if k in LINKS] if isinstance(x.get('links'), list) else []}
        if not row['available'] and isinstance(x.get('why'), str) and x['why'].strip():
            row['why'] = x['why'].strip()[:200]
        unknown = [k for k in x['links_unknown'] if k in LINKS and k not in row['links']] \
            if isinstance(x.get('links_unknown'), list) else []
        if unknown:
            row['links_unknown'] = unknown
        if x.get('link_recommended') in row['links']:
            row['link_recommended'] = x['link_recommended']
        if x.get('materials') is True:
            row['materials'] = True
            if isinstance(x.get('model'), str) and x['model'].strip():
                row['model'] = x['model'].strip()[:60]
        panels.append(row)
    if panels:
        out['panels'] = panels
    return out


def _together(rows: list) -> dict:
    """A stage of several controllers as one: done when all are, a problem when any is, at work when any started."""
    states = [r['state'] for r in rows]
    state = 'done' if all(s == 'done' for s in states) else 'problem' if 'problem' in states else \
        'work' if any(s in ('work', 'done') for s in states) else 'todo'
    last = max(rows, key=lambda r: r['updated'] or '') if rows else {'note': '', 'updated': ''}
    return {'state': state, 'note': last['note'], 'updated': last['updated']}


def units_of(data: dict) -> list:
    """The controllers whose stages go one by one (empty for an object with one controller)."""
    units = data['facts'].get('units') or []
    return units if len(units) > 1 else []


LOCK_STALE = 30   # seconds: a lock left by a crashed writer is taken over after this


@contextlib.contextmanager
def locked(project_dir: str, wait: float = 10.0):
    """One writer of pipeline.json at a time: the agent (here) and the window (menu choices, lib/projects.js) both
    read the whole file and write it back, so each holds pipeline.json.lock from the read to the rename."""
    path = os.path.join(project_dir, FILE + '.lock')
    end = time.monotonic() + wait
    while True:
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, f'{os.getpid()} plc_stage'.encode())
            os.close(fd)
            break
        except FileExistsError:
            try:
                if time.time() - os.path.getmtime(path) > LOCK_STALE:
                    os.remove(path)
                    continue
            except OSError:
                continue
            if time.monotonic() > end:
                raise StageError('ход проекта сейчас пишет окно (выбор в меню) — повторите через секунду')
            time.sleep(0.05)
    try:
        yield
    finally:
        try:
            os.remove(path)
        except OSError:
            pass


def update(project_dir: str, stage: str = '', state: str = '', note=None, facts=None, unit: str = '') -> dict:
    """Mark a stage and / or write down facts; the whole pipeline back. See _update."""
    if not os.path.isdir(project_dir):
        raise StageError(f'нет папки проекта {project_dir}')
    with locked(project_dir):
        return _update(project_dir, stage, state, note, facts, unit)


def _update(project_dir: str, stage: str = '', state: str = '', note=None, facts=None, unit: str = '') -> dict:
    """Mark a stage and / or write down facts (the controller, the panel, the link…); the whole pipeline back.
    With several controllers (facts.units) the stages plc, build, hmi are marked per controller: `unit` — its id."""
    if not os.path.isdir(project_dir):
        raise StageError(f'нет папки проекта {project_dir}')
    data = read(project_dir)
    now = datetime.datetime.now().replace(microsecond=0).isoformat()
    if isinstance(facts, dict) and facts.get('scope') == 'hmi' and 'build' not in skipped(data['facts']):
        if (data['facts'].get('scope') == 'plc' or data['facts'].get('units')
                or any(data['stages'][k]['state'] != 'todo' for k in ('plc', 'build'))):
            raise StageError('проект ПЛК нельзя переключить в режим только экранов для обхода проверки')
    if isinstance(facts, dict) and ('units' in facts or 'order' in facts or 'drop_units' in facts):
        # the controllers first: a stage of the same call is marked against the new list
        if 'units' in facts or 'drop_units' in facts:
            before = data['facts'].get('units') or []
            drop = facts.get('drop_units') or []
            if not isinstance(drop, list):
                raise StageError('drop_units — список id контроллеров, которых на объекте больше нет: ["PLC2"]')
            units = _keep_picks(_units(_stable_ids(facts.get('units'), before)), before)
            if units or 'units' not in facts or facts['units'] not in ([], None, ''):
                units = _merge_units(units, before, drop)   # an empty list said outright still clears them all
            data.pop('unit_roster_error', None)  # a corrected, explicit roster replaces malformed legacy input
            data['facts']['units'] = units
            if not units:
                data['facts'].pop('units', None)
        if 'order' in facts:
            if facts['order'] in (None, ''):
                data['facts'].pop('order', None)
            elif facts['order'] not in ORDERS:
                raise StageError('order: parallel (все контроллеры этап за этапом) или sequential (по очереди: ПЛК 1, ПЛК 2…)')
            else:
                data['facts']['order'] = facts['order']
        data = _rebuild(data)
        facts = {k: v for k, v in facts.items() if k not in ('units', 'order', 'drop_units')}
    requested_stage, requested_state = stage, state
    multi = units_of(data)
    unit = str(unit or '').strip()
    if unit and not stage:
        raise StageError('назовите этап (stage) для контроллера')
    closes_build, build_unit = stage == 'build' and state == 'done', ''
    if stage and multi and stage in UNIT_STAGES:
        ids = [u['id'] for u in multi]
        match = next((i for i in ids if i.lower() == unit.lower()), '')
        if not match:
            raise StageError(f'этап «{stage}» отмечается для каждого контроллера: unit — ' + ', '.join(ids))
        _mark_unit(data, stage, match, state, note, facts, now)
        build_unit = match
        stage = ''
        state = ''
        note = None
    elif unit and stage and stage not in UNIT_STAGES:
        raise StageError(f'этап «{stage}» общий для объекта: без unit')
    elif unit and not multi:
        raise StageError('контроллер в проекте один: unit не нужен (несколько — факт units)')
    if stage:
        if stage not in data['stages']:
            raise StageError(f'нет этапа «{stage}»; этапы: ' + ', '.join(k for k, _, _ in STAGES))
        if state not in STATES:
            raise StageError('state: todo (не начат), work (идёт), done (готов), problem (нужен инженер)')
        order = [k for k, _, _ in STAGES]
        if state == 'done':
            skip = skipped(dict(data['facts'], **(facts if isinstance(facts, dict) else {})))
            late = [k for k in order[:order.index(stage)] if data['stages'][k]['state'] not in ('done',) and k not in skip]
            if multi:
                late = [k for k in late if k not in UNIT_STAGES]
                if stage == 'docs':
                    late += _units_not_done(data, multi, skip)
            if late:
                raise StageError('этап нельзя закрыть раньше предыдущих: не готовы ' + ', '.join(late))
        data['stages'][stage] = {'state': state, 'note': str(data['stages'][stage]['note'] if note is None else note)[:500],
                                 'updated': now}
    elif state or note is not None:
        raise StageError('назовите этап (stage)')
    if isinstance(facts, dict):
        for k, v in facts.items():
            if k not in FACTS:
                raise StageError(f'нет такого поля «{k}»; поля: ' + ', '.join(FACTS))
            if k == 'scope' and v not in (None, '') and v not in SCOPES:
                raise StageError('scope: full (проект полностью), plc (только ПЛК), hmi (только экраны)')
            if k == 'language' and v not in (None, '') and v not in LANGUAGES:
                raise StageError('language: st или ld')
            if v in (None, ''):
                data['facts'].pop(k, None)
            else:
                data['facts'][k] = v if isinstance(v, (str, int, float, list)) else str(v)
    if closes_build and 'build' not in skipped(data['facts']):
        # after the facts of the same call: `project_file` named together with the stage is the file that is checked
        _need_record(project_dir, data['facts'], build_unit)
    current = seen(project_dir, data)
    if requested_state in ('work', 'done') and requested_stage in ('hmi', 'docs'):
        issues = [f'{r["unit"] or "PLC"}: {i["note"]}'
                  for r in current.get('plc_gates', []) for i in r['issues']]
        if issues:
            raise StageError('этап ПЛК не завершён: ' + '; '.join(issues))
    if data.get('unit_roster_error') and (stage or requested_stage or facts):
        raise StageError('исправьте неполный или повторяющийся список шкафов (facts.units)')
    if not data.get('unit_roster_error'):
        _save(project_dir, data)
    return view(current)


def _need_record(project_dir: str, facts: dict, uid: str = '') -> None:
    """The stage «Компиляция» is closed by a record of a clean build of the project file of the cabinet, not by a
    word (plcrecord): without a fresh one — StageError with the file and the reason. Nothing here writes a record."""
    ev = plcrecord.evidence(project_dir, facts, uid)
    if not ev['fresh']:
        raise StageError(f'этап «Компиляция»{" " + uid if uid else ""} не закрыт: {ev["reason"]}')


GATE_SUFFIX = '.plc-verification.json'


_VERIFICATIONS = {
    'spec': ('спецификации', ('approved', 'rejected'), {}),
    'test': ('испытаний', ('verified', 'failed'), {'method': ('simulator', 'controller')}),
    'connection': ('подключения/загрузки', ('verified', 'failed'), {'operation': ('connect', 'download')}),
}


def _observation_error(key, record):
    """Validate the shape and provenance, not the truth of the externally performed operation."""
    label, verdicts, enums = _VERIFICATIONS[key]
    if not isinstance(record, dict):
        return f'нет подтверждения {label}'
    fields = {'verdict', 'source', 'actor', 'at', 'reference'} | set(enums)
    if key == 'connection':
        fields.add('target')
    if set(record) != fields or any(not isinstance(v, str) or not v.strip() for v in record.values()):
        return f'неполная запись {label} (нужны результат и происхождение)'
    if record['source'] not in ('engineer', 'external_tool') or record['verdict'] not in verdicts:
        return f'неверный источник или результат {label}'
    if any(record[k] not in values for k, values in enums.items()):
        return f'неверный способ {label}'
    try:
        if datetime.datetime.fromisoformat(record['at'].replace('Z', '+00:00')).utcoffset() is None:
            raise ValueError('timezone required')
    except ValueError:
        return f'дата {label} должна содержать дату, время и часовой пояс (ISO 8601)'
    return ''


def _hardware_signature(config):
    """CPU and ordered module instances; normalize notation, not model suffixes."""
    return tuple(item.strip().casefold() for item in hwcat._split_config(plcchan.VENDOR.sub('', config.strip())))


def _verification_config(root, config, identity, multi, ide, controller):
    """Bind effective engineering inputs, not presentation labels, menu options or workflow order."""
    picked = {key: str(config.get(key) or '').strip() for key in (
        'language', 'style', 'link', 'panel', 'panel_program', 'resolution', 'cabinet', 'src')}
    picked.update(controller=controller, ide=ide)
    for key in ('revision', 'line_id', 'cabinet_id', 'spec_revision'):
        if config.get(key):
            picked[key] = str(config[key]).strip()
    # An unspecified Machine Expert language remains unselected (projects can contain both ST and LD).
    picked['language'] = picked['language'].lower() or ('ld' if ide == 'haiwell_happy' else '')
    st_dir = os.path.join(root, '_work', 'st')
    dirs = [os.path.join(st_dir, identity)] if identity else [st_dir]
    if identity and not multi:
        dirs.append(st_dir)  # legacy one-cabinet source layout and named one-cabinet layout
    sources = {}
    for folder in dirs:
        for name in ('project.json', 'io_map.json'):
            file = os.path.join(folder, name)
            if os.path.commonpath((root, os.path.realpath(file))) != root:
                raise ValueError('настройки программы находятся вне папки проекта')
            if not os.path.lexists(file):
                continue  # explicitly optional for native-only projects
            if not os.path.isfile(file):
                raise ValueError('настройки программы не являются файлом')
            sources[os.path.relpath(file, root).replace(os.sep, '/')] = plcrecord.sha256_of(file)
    serialized = json.dumps({'picked': picked, 'sources': sources}, sort_keys=True,
                            ensure_ascii=True, separators=(',', ':')).encode('ascii')
    return picked, hashlib.sha256(serialized).hexdigest()


def _readiness(project_dir, data, builds):
    """Read externally produced verification; stage updates never write it."""
    gates = []
    artifact_paths = {}
    root = os.path.realpath(project_dir)
    for uid, ev, build in builds:
        issues = []

        def issue(stage, note, state='problem'):
            issues.append(dict(stage=stage, state=state, note=note))

        if data.get('unit_roster_error'):
            issue('build', 'неполный или повторяющийся список шкафов (facts.units)')
        stages = data['units'][uid] if uid else data['stages']
        for key in ('materials', 'decisions', 'plc'):
            row = stages.get(key) or data['stages'][key]
            if row['state'] != 'done':
                issue(key, row['note'] or f'не закрыт этап {key}', row['state'])
        if build['state'] != 'done' or not ev['fresh']:
            issue('build', ev['reason'] or build['note'] or 'не закрыт этап сборки', build['state'])

        config = next((u for u in data['facts'].get('units', []) if u['id'] == uid), {}) if uid else (
            (data['facts'].get('units') or [data['facts']])[0])
        identity = config.get('id', '')
        # Import lazily: intake uses the pipeline serializer and lock.
        import plcintake
        try:
            plcintake.require_ownership_ready(project_dir, identity)
        except (plcintake.IntakeError, OSError, KeyError) as exc:
            issue('ownership', str(exc))
        spec_hash = ''
        try:
            spec_path = plcspec.path_of(project_dir, identity)
            if identity and not uid and not os.path.exists(spec_path):
                spec_path = plcspec.path_of(project_dir)
            if os.path.commonpath((root, os.path.realpath(spec_path))) != root:
                raise plcspec.SpecError('спецификация находится вне папки проекта')
            spec_rel = os.path.relpath(spec_path, project_dir).replace(os.sep, '/')
            spec_hash = plcrecord.sha256_of(spec_path)
            spec = plcspec.load(spec_path)
            plcspec.require_source_ownership(project_dir, identity, spec)
            if not plcspec.check(spec)['summary']['complete']:
                raise plcspec.SpecError('спецификация неполная')
            if plcrecord.sha256_of(spec_path) != spec_hash:
                raise plcspec.SpecError('спецификация изменилась при проверке')
        except (OSError, plcspec.SpecError, ValueError, TypeError, KeyError, AttributeError) as exc:
            issue('spec', f'нет полной спецификации: {exc}')
            spec_hash = ''

        evidence = None
        binding = None
        if ev['fresh'] and spec_hash:
            try:
                native = os.path.join(project_dir, ev['file'])
                actual = os.path.realpath(native)
                if os.path.commonpath((root, actual)) != root or not os.path.isfile(actual):
                    raise ValueError('файл проекта находится вне папки проекта или отсутствует')
                artifact_paths[identity] = actual
                build_path = native + plcrecord.SUFFIX
                if os.path.commonpath((root, os.path.realpath(build_path))) != root:
                    raise ValueError('запись сборки находится вне папки проекта')
                build_hash = plcrecord.sha256_of(build_path)
                receipt = plcrecord.check(native)
                if (receipt['state'] != 'fresh' or plcrecord.sha256_of(build_path) != build_hash
                        or receipt['record'].get('errors', 0) != 0):
                    raise ValueError('нет актуальной записи чистой сборки проекта')
                specified = str(spec.get('project', {}).get('controller') or '').strip()
                controller = str(config.get('controller') or specified).strip()
                declared_bom = _hardware_signature(specified)
                if not declared_bom or _hardware_signature(controller) != declared_bom:
                    raise ValueError('состав ПЛК и порядок модулей в настройках шкафа и спецификации не совпадают')
                ide = next(k for k, exts in plcrecord.FORMATS.items() if actual.lower().endswith(exts))
                if plcrecord.program_of(config) not in ('', ide):
                    raise ValueError('файл не соответствует выбранной среде шкафа')
                picked, config_hash = _verification_config(root, config, identity, bool(uid), ide, controller)
                allowed_languages = {'machine_expert': ('', 'st', 'ld'), 'haiwell_happy': ('ld',)}
                if picked['language'] not in allowed_languages.get(ide, ()):
                    raise ValueError(f'язык {picked["language"]} несовместим со средой {ide}')
                binding = dict(version=2, controller=controller, ide=ide, link=picked['link'], unit=identity,
                               language=picked['language'], style=picked['style'], config_sha256=config_hash,
                               file=ev['file'], sha256=receipt['record']['sha256'].strip().lower(), build_sha256=build_hash,
                               spec_file=spec_rel, spec_sha256=spec_hash)
                evidence_path = native + GATE_SUFFIX
                if os.path.commonpath((root, os.path.realpath(evidence_path))) != root:
                    raise ValueError('подтверждение находится вне папки проекта')
                with open(evidence_path, encoding='utf-8-sig') as f:
                    evidence = json.load(f)
                if not isinstance(evidence, dict) or not _binding_matches(evidence.get('binding'), binding):
                    raise ValueError('неверная версия или не совпадает шкаф, файл, сборка, спецификация или настройки')
            except FileNotFoundError:
                issue('verification', f'нет квитанции {ev["file"]}{GATE_SUFFIX}')
                evidence = None
            except (OSError, ValueError, StopIteration) as exc:
                issue('verification', f'нет актуального подтверждения: {exc}')
                evidence = None

        for key, (label, verdicts, _) in _VERIFICATIONS.items():
            record = evidence.get(key) if evidence else None
            err = _observation_error(key, record)
            if err:
                issue(key, err)
            elif record['verdict'] != verdicts[0]:
                issue(key, f'отрицательный результат {label}')
        gates.append(dict(unit=identity, ready=not issues, issues=issues, binding=binding, **{
            k: binding[k] for k in ('file', 'sha256', 'spec_file', 'spec_sha256') if binding}))

    for gate in gates:
        resolved = artifact_paths.get(gate['unit'])
        if resolved and list(artifact_paths.values()).count(resolved) > 1:
            gate['issues'].append(dict(stage='build', state='problem', note='один файл назначен нескольким шкафам'))
            gate['ready'] = False
    return gates


def _binding_matches(supplied, current):
    return (isinstance(supplied, dict) and type(supplied.get('version')) is int and supplied == current)


def record_verification(project_dir: str, receipt: dict) -> dict:
    """Import external observations for the exact build/spec snapshot the caller actually verified."""
    if not os.path.isdir(project_dir):
        raise StageError(f'нет папки проекта {project_dir}')
    if not isinstance(receipt, dict) or set(receipt) != {'binding', *_VERIFICATIONS}:
        raise StageError('квитанция: binding, spec, test, connection')
    for key in _VERIFICATIONS:
        err = _observation_error(key, receipt[key])
        if err:
            raise StageError(err)
    with locked(project_dir):
        state = seen(project_dir)
        gate = next((g for g in state['plc_gates'] if _binding_matches(receipt['binding'], g['binding'])), None)
        if not gate or any(i['stage'] in ('build', 'materials', 'decisions', 'plc') for i in gate['issues']):
            raise StageError('нет актуальной привязки шкафа к завершённой сборке и спецификации; проверьте plc_gates')
        native = os.path.join(project_dir, gate['binding']['file'])
        tmp = ''
        try:
            with tempfile.NamedTemporaryFile(dir=os.path.dirname(native), prefix='.plc-verification-',
                                             mode='w', encoding='utf-8', delete=False) as f:
                tmp = f.name
                json.dump(receipt, f, ensure_ascii=False, indent=2)
                f.write('\n')
            os.replace(tmp, native + GATE_SUFFIX)
        finally:
            if tmp and os.path.exists(tmp):
                os.unlink(tmp)
        return view(seen(project_dir))


def seen(project_dir: str, data: dict = None) -> dict:
    """Effective pipeline. Revalidate evidence on read without rewriting historical stage marks."""
    data = read(project_dir) if data is None else data
    skip = skipped(data['facts'])
    out = dict(data, stages={k: dict(v) for k, v in data['stages'].items()},
               units={u: {k: dict(v) for k, v in row.items()} for u, row in (data.get('units') or {}).items()})
    if 'build' in skip:
        return dict(out, plc_gates=[], plc_ready=False, hmi_allowed=True)
    units = units_of(out)
    rows = [(u['id'], out['units'][u['id']]['build']) for u in units] if units else [('', out['stages']['build'])]
    builds = []
    for uid, row in rows:
        ev = plcrecord.evidence(project_dir, out['facts'], uid)
        if row['state'] == 'done' and not ev['fresh']:
            row.update(state='todo', note=ev['short'])
        row['evidence'] = plcrecord.shown(ev)
        builds.append((uid, ev, row))
    if units:
        out['stages']['build'] = _together([row for _, row in rows])
    gates = _readiness(project_dir, out, builds)
    ready = all(row['ready'] for row in gates)
    if not ready:
        downstream = [out['stages'][k] for k in ('hmi', 'docs') if k not in skip]
        downstream += [u['hmi'] for u in out['units'].values() if 'hmi' not in skip]
        for row in downstream:
            if row['state'] in ('work', 'done'):
                row.update(state='todo', note='этап ПЛК не завершён')
    return dict(out, plc_gates=gates, plc_ready=ready, hmi_allowed=ready and 'hmi' not in skip)


def _save(project_dir: str, data: dict) -> None:
    data.setdefault('units', {})
    if not data['units']:
        data.pop('units')
    # a temporary name of its own: the window writes the same pipeline.json (the menu) and must not share it
    tmp = os.path.join(project_dir, f'{FILE}.{os.getpid()}.tmp')
    with open(tmp, 'w', encoding='utf-8', newline='\n') as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write('\n')
    os.replace(tmp, os.path.join(project_dir, FILE))


def note_model(project_dir: str, choice: dict) -> dict:
    """Write down the level of the model chosen for the next stage and why; what is written comes back. The window
    sets the model of the conversation by it, and the engineer reads there why. `updated` moves only with the choice."""
    with locked(project_dir):
        data = read(project_dir)
        new = _model(choice)
        old = {k: v for k, v in (data.get('model') or {}).items() if k != 'updated'}
        if new and new != old and not data.get('unit_roster_error'):
            data['model'] = dict(new, updated=datetime.datetime.now().replace(microsecond=0).isoformat())
            _save(project_dir, data)
        return data.get('model') or {}


# What a folder of results holds; everything else belongs to _work/ (drafts the window shows folded).
RESULTS = {'plc': ('.project', '.projectarchive'), 'hmi': ('.cmtp', '.emtp', '.cxob', '.exob'), 'docs': ('.docx', '.pdf')}
# What Machine Expert and EasyBuilder keep next to a project themselves (the lock of an open project, the options of
# the user, the caches of a compilation, backups): not a result and not a draft — it stays where the program put it.
# `.build.json` — the record of a clean build (plcrecord): it is read next to the project file and nowhere else.
SERVICE = ('.~u', '.opt', '.precompilecache', '.bootinfo', '.bootinfo_guids', '.compileinfo', '.map', '.settings.conf',
           '.backup', '.bak', plcrecord.SUFFIX, GATE_SUFFIX)


def extra(project_dir: str, limit: int = 200) -> list:
    """Files in plc/, hmi/, docs/ that are not a result: sources, scripts, tables, notes — ['plc/Main.st', …]."""
    out = []
    for part, exts in RESULTS.items():
        root = os.path.join(project_dir, part)
        for base, dirs, files in os.walk(root):
            dirs[:] = sorted(d for d in dirs if not d.startswith('.'))
            for name in sorted(files):
                if name.startswith(('.', '~$')) or name.lower().endswith(exts + SERVICE):
                    continue
                out.append(os.path.relpath(os.path.join(base, name), project_dir).replace(os.sep, '/'))
                if len(out) >= limit:
                    return out
    return out


def _rebuild(data: dict) -> dict:
    """Keep the per-controller states in step with facts.units (a new controller — todo, a removed one — gone)."""
    units = units_of(data)
    old = data.get('units') or {}
    if units and not old:
        # one controller became several: the first one keeps what was done for the project so far
        old = {units[0]['id']: {k: dict(data['stages'][k]) for k in UNIT_STAGES}}
    if not units and old:
        # On collapse, retain only the surviving controller's state, never the old aggregate.
        roster = data['facts'].get('units') or []
        row = old.get(roster[0]['id'], {}) if len(roster) == 1 else {}
        for key in UNIT_STAGES:
            data['stages'][key] = dict(row.get(key) or {'state': 'todo', 'note': '', 'updated': ''})
    data['units'] = {}
    for u in units:
        row = old.get(u['id']) or {}
        data['units'][u['id']] = {k: row.get(k) or {'state': 'todo', 'note': '', 'updated': ''} for k in UNIT_STAGES}
    if units:
        for key in UNIT_STAGES:
            data['stages'][key] = _together([data['units'][u['id']][key] for u in units])
    return data


def _units_not_done(data: dict, units: list, skip: tuple, upto: int = None, stages=UNIT_STAGES) -> list:
    """Unfinished required stages for the selected controllers, including build."""
    out = []
    for n, u in enumerate(units[:upto] if upto is not None else units, 1):
        for key in stages:
            if key in skip:
                continue
            if data['units'][u['id']][key]['state'] != 'done':
                out.append(f'{u["id"]}: {key}')
    return out


def _mark_unit(data, stage, uid, state, note, facts, now):
    if state not in STATES:
        raise StageError('state: todo (не начат), work (идёт), done (готов), problem (нужен инженер)')
    units = units_of(data)
    skip = skipped(dict(data['facts'], **(facts if isinstance(facts, dict) else {})))
    if state == 'done':
        late = [k for k in ('materials', 'decisions') if data['stages'][k]['state'] != 'done' and k not in skip]
        row = data['units'][uid]
        for k in UNIT_STAGES[:UNIT_STAGES.index(stage)]:
            if k in skip:
                continue
            if row[k]['state'] != 'done':
                late.append(f'{uid}: {k}')
        if data['facts'].get('order') == 'sequential':
            n = [u['id'] for u in units].index(uid)
            late += _units_not_done(data, units, skip, upto=n,
                                    stages=UNIT_STAGES if stage == 'hmi' else ('plc', 'build'))
        if late:
            raise StageError('этап нельзя закрыть раньше предыдущих: не готовы ' + ', '.join(late))
    old = data['units'][uid][stage]
    data['units'][uid][stage] = {'state': state, 'note': str(old['note'] if note is None else note)[:500], 'updated': now}
    data['stages'][stage] = _together([data['units'][u['id']][stage] for u in units])


def unit_title(units: list, uid: str) -> str:
    n = [u['id'] for u in units].index(uid) + 1
    return f'ПЛК {n}'


def view(data: dict) -> dict:
    """The pipeline with the titles of the stages and the stage to do next.

    With several controllers: every stage plc / build / hmi carries `units` ([{unit, title, state, note}]); `steps` is
    the strip as the window draws it — for the order sequential a step per controller (ПЛК 1, ПЛК 2…) between the
    decisions and the documents; `next_unit` — the controller of the next stage.

    `data` from `seen()`: the build of a cabinet (of the project when it has one) carries `evidence` — the record of
    its clean build as it stands against the project file now; from `read()` — the states as pipeline.json holds them."""
    skip = skipped(data['facts'])
    units = units_of(data)
    rows = [{'stage': k, 'title': title, 'goal': goal, **data['stages'][k], 'skipped': k in skip} for k, title, goal in STAGES]
    nxt, nxt_unit = '', ''
    seq = data['facts'].get('order') == 'sequential'
    if units:
        for r in rows:
            if r['stage'] in UNIT_STAGES:
                r['units'] = [{'unit': u['id'], 'title': unit_title(units, u['id']), 'name': u.get('title') or '',
                               **data['units'][u['id']][r['stage']]} for u in units]
        pending = []   # (stage, unit) in the order of the work
        head = [(r['stage'], '') for r in rows if r['stage'] in ('materials', 'decisions')]
        tail = [('docs', '')]
        if seq:
            # All PLCs must pass before the first HMI handoff, even in sequential mode.
            body = [(k, u['id']) for u in units for k in ('plc', 'build')]
            body += [('hmi', u['id']) for u in units]
        else:
            body = [(k, u['id']) for k in UNIT_STAGES for u in units]
        for key, uid in head + body + tail:
            if key in skip:
                continue
            st = data['units'][uid][key]['state'] if uid else data['stages'][key]['state']
            if st != 'done':
                pending.append((key, uid, st))
        # Parallel work may continue on another PLC, but never go to HMI while a build is blocked.
        go = pending[0] if pending else None
        if not seq:
            go = next((p for p in pending if p[0] in ('materials', 'decisions', 'plc', 'build')
                       and not (p[0] == 'build' and p[2] == 'problem')), go)
        if go:
            nxt, nxt_unit = go[0], go[1]
    else:
        nxt = next((r['stage'] for r in rows if r['state'] != 'done' and not r['skipped']), '')
    steps = rows
    if units and seq:
        steps = [r for r in rows if r['stage'] in ('materials', 'decisions')]
        for u in units:
            parts = [{'stage': k, 'title': t, **data['units'][u['id']][k], 'skipped': k in skip}
                     for k, t, _ in STAGES if k in UNIT_STAGES]
            agg = _together([p for p in parts if not p['skipped']] or parts)
            steps.append({'stage': 'unit', 'unit': u['id'], 'title': unit_title(units, u['id']),
                          'goal': ' · '.join(x for x in (u.get('title'), u.get('controller')) if x),
                          **agg, 'skipped': False, 'parts': parts})
        steps += [r for r in rows if r['stage'] == 'docs']
    if data.get('plc_gates') and not data['plc_ready'] and nxt in ('hmi', 'docs', ''):
        nxt = 'build'  # an evidence gap is not a handoff; inspect plc_gates for the exact reason
        nxt_unit = next(g['unit'] for g in data['plc_gates'] if not g['ready']) if units else ''
    return {'stages': rows, 'steps': steps, 'facts': data['facts'], 'next': nxt, 'next_unit': nxt_unit,
            'scope': data['facts'].get('scope') or 'full', 'order': data['facts'].get('order') or 'parallel',
            **{k: data[k] for k in ('plc_gates', 'plc_ready', 'hmi_allowed') if k in data},
            **({'model': data['model']} if data.get('model') else {})}


def _main():
    import argparse
    import sys

    parser = argparse.ArgumentParser(description='Импорт результатов проверки ПЛК. Не запускает IDE и не подключается к ПЛК.')
    commands = parser.add_subparsers(dest='command', required=True)
    show = commands.add_parser('status')
    write = commands.add_parser('record-verification')
    for command in (show, write):
        command.add_argument('--project-dir', required=True)
    write.add_argument('--input', required=True, help='JSON квитанции')
    args = parser.parse_args()
    try:
        if not os.path.isdir(args.project_dir):
            raise StageError(f'нет папки проекта {args.project_dir}')
        if args.command == 'status':
            result = view(seen(args.project_dir))
        else:
            with open(args.input, encoding='utf-8-sig') as f:
                result = record_verification(args.project_dir, json.load(f))
        print(json.dumps(result, ensure_ascii=True, indent=2))
        return 0
    except (OSError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(_main())
