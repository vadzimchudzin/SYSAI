"""The specification of a project — `_work/spec/project.spec.json`: every mechanism and every signal of the object in
one compact file (10–20 KB for a whole line). It is the contract between the model, which reads the terms of reference
and the schemes once, and the code, which checks it and builds from it; the program, the channels and the screens are
made from this file, not from what was said in a conversation.

    {"project":    {"name", "controller", "panel", "link": "opcua" | "modbus_tcp" | "modbus_rtu", "template"},
     "expected":   {"mechanisms": 12, "signals": 96},      counted on the scheme itself, before anything is written out
     "types":      {"noria": {"title": "Нория", "in": ["speed", "belt"], "out": ["run"], "optional": ["vfd_ready"],
                              "faults": ["belt"], "pulse": ["speed"]}},      what the generator makes protections of
     "mechanisms": [{"id": "N1", "type": "noria", "title": "Нория 1",
                     "in": {"speed": "DI.I0", "belt": "DI.I1"}, "out": {"run": "DQ.Q0"},
                     "params": {"start_delay_s": 5}, "interlocks": {"requires_running": ["C1"], "stops": ["S2"]},
                     "drawing": "7", "src": "Э3 лист 7; ТЗ п.4.2"}],
     "signals":    [{"id": "EStop", "title": "Аварийный стоп", "dir": "in", "channel": "!DI.I5", "role": "estop", "src": "Э3 лист 2"}],
     "routes":     [{"id": "R1", "title": "Приём в силос 1", "mechanisms": ["N1", "C1"]}]}        from the start of the flow

A channel is «Устройство.Канал» as `plc_io` names them («DI.I0», «Module_5.I12», «DQ.Q3»), «!» before it — a normally
closed contact; "" — the signal has no
channel (it comes over the network or is not wired yet — the check says so).

`check` answers what a compiler never will: is anything of the scheme missing (the counts), does every mechanism have
all the signals of its kind, does one channel carry two signals, does an input sit on an output, do the interlocks
name mechanisms that exist — and do the channels exist in the controller at all: in the template when it is given,
otherwise in the controller and the modules `project.controller` names, by the catalog (plcchan) — so the channels are
written and checked before there is any template.

Several controllers on one object (facts.units: PLC1, PLC2 …) have a specification each: `_work/spec/PLC1.spec.json`.
A Haiwell controller names its channels by the address: «X12», «Y3» («PLC.X12» is the same)."""
import json
import os
import re

import plcchan
import plcownership
import plcbehavior

LINKS = ('opcua', 'modbus_tcp', 'modbus_rtu')
ID = re.compile(r'[A-Za-z_][A-Za-z0-9_]{0,39}$')
CHANNEL = re.compile(r'([A-Za-z_][\w]*)\.(%?[A-Za-z]{1,3}\d+(?:\.\d+)?)$')
HAIWELL = re.compile(r'(?:[A-Za-z_]\w*\.)?([XYxy])(\d{1,4})$')
UNIT = re.compile(r'[A-Za-z][A-Za-z0-9_]{0,15}$')
FILE = os.path.join('_work', 'spec', 'project.spec.json')
MAX_BYTES = 2_000_000

SKELETON = {
    'project': {'name': '', 'controller': '', 'panel': '', 'link': 'opcua', 'template': ''},
    'expected': {'mechanisms': 0, 'signals': 0},
    'types': {
        'noria': {'title': 'Нория', 'in': ['speed', 'belt', 'local_stop'], 'out': ['run'], 'optional': ['vfd_ready', 'plug'],
                  'faults': ['belt', 'local_stop', 'plug'], 'pulse': ['speed']},
        'conveyor': {'title': 'Конвейер', 'in': ['speed', 'local_stop'], 'out': ['run'], 'optional': ['plug'],
                     'faults': ['local_stop', 'plug'], 'pulse': ['speed']},
    },
    'mechanisms': [],
    'signals': [],
    'routes': [],
}


class SpecError(Exception):
    pass


def path_of(project_dir: str, unit: str = '') -> str:
    """The specification of the project, or of one of its controllers (`unit` — PLC1, PLC2 … from facts.units)."""
    unit = str(unit or '').strip()
    if not unit:
        return os.path.join(project_dir, FILE)
    if not UNIT.match(unit):
        raise SpecError(f'unit «{unit}» — id контроллера из facts.units латиницей: PLC1, PLC2')
    return os.path.join(project_dir, '_work', 'spec', f'{unit}.spec.json')


def files(project_dir: str, units=()) -> list:
    """The specifications the project has: [(unit or '', path)] — the common one and one per controller of `units`
    (the ids of facts.units) that is there."""
    out = []
    if os.path.isfile(path_of(project_dir)):
        out.append(('', path_of(project_dir)))
    for u in units or ():
        try:
            f = path_of(project_dir, u)
        except SpecError:
            continue
        if os.path.isfile(f):
            out.append((u, f))
    return out


def new(out_file: str, name: str = '', overwrite: bool = False, project=None, *, project_dir=None, unit=None) -> dict:
    """An empty specification with two kinds of mechanisms as an example of how a kind is written. `project` — what is
    already decided (the controller, the panel, the link of a unit from facts.units) goes into the project section."""
    kept = ''
    if os.path.exists(out_file):
        # Owner 04.12: «сбрасывает каждый раз, по новой начинает». The answer used to end with «(overwrite —
        # заменить)», and on every «Продолжить» the agent did just that: the filled specification went and the schemes
        # were written out again. Now it is told what is in the file and to go on with it; an overwrite asked for
        # anyway keeps the old file in old/ next to it — the work is never lost.
        if not overwrite:
            raise SpecError(started(out_file))
    data = json.loads(json.dumps(SKELETON))
    data['project']['name'] = str(name or '')[:120]
    for key, value in (project or {}).items():
        if key in data['project'] and str(value or '').strip():
            data['project'][key] = str(value).strip()[:200]
    if project_dir:
        data = stamp_source_ownership(project_dir, unit, data)
    if os.path.exists(out_file):
        kept = _keep_old(out_file)
    os.makedirs(os.path.dirname(os.path.abspath(out_file)), exist_ok=True)
    with open(out_file, 'w', encoding='utf-8', newline='\n') as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
        f.write('\n')
    if kept:
        data = dict(data, kept=kept)
    return data


def _set_project(file: str, key: str, value: str) -> str:
    """Write one field of the project section of a specification, nothing else in it changes. -> what it was."""
    data = load(file)
    project = data.get('project') if isinstance(data.get('project'), dict) else None
    if project is None:
        raise SpecError('в спецификации нет раздела project')
    was = str(project.get(key) or '')
    project[key] = value
    tmp = file + '.tmp'
    with open(tmp, 'w', encoding='utf-8', newline='\n') as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
        f.write('\n')
    os.replace(tmp, file)
    return was


def set_controller(file: str, controller: str) -> str:
    """Write `controller` into project.controller of a specification, nothing else in it changes. -> what it was."""
    return _set_project(file, 'controller', str(controller).strip()[:200])


def set_link(file: str, link: str) -> str:
    """Write `link` into project.link of a specification, nothing else in it changes. -> what it was."""
    link = str(link or '').strip().lower()
    if link not in LINKS:
        raise SpecError(f'link: {link} — нужно одно из {", ".join(LINKS)}')
    return _set_project(file, 'link', link)


def _filled(file: str) -> tuple:
    """(mechanisms, signals) already written in a specification; (0, 0) when it does not read."""
    try:
        data = load(file)
    except SpecError:
        return 0, 0
    count = lambda key: len(data.get(key)) if isinstance(data.get(key), list) else 0  # noqa: E731
    return count('mechanisms'), count('signals')


def started(file: str) -> str:
    """What to say when the specification is already there: it is the work so far, go on with it."""
    mech, sig = _filled(file)
    if mech or sig:
        what = f'в ней уже {mech} механизм(ов) и {sig} сигнал(ов) вне механизмов'
    else:
        what = 'она пока пустая'
    return (f'спецификация уже есть: {file} — {what}. Это начатая работа: не создавайте её заново, дополняйте этот '
            'файл; чего не хватает до схемы — покажет plc_spec_check. Начать с нуля — только если человек сам попросил '
            '(тогда overwrite: true, прежний файл сохранится в _work/spec/old).')


def _keep_old(file: str) -> str:
    """Copy a specification about to be replaced into old/ next to it; the path of the copy ('' when it was empty)."""
    if _filled(file) == (0, 0):
        return ''
    import datetime
    import shutil
    folder = os.path.join(os.path.dirname(os.path.abspath(file)), 'old')
    os.makedirs(folder, exist_ok=True)
    stem = os.path.splitext(os.path.basename(file))[0]
    stamp = datetime.datetime.now().strftime('%Y%m%d-%H%M%S')
    target = os.path.join(folder, f'{stem}.{stamp}.json')
    n = 1
    while os.path.exists(target):
        n += 1
        target = os.path.join(folder, f'{stem}.{stamp}-{n}.json')
    shutil.copy2(file, target)
    return target


def load(file: str) -> dict:
    try:
        if os.path.getsize(file) > MAX_BYTES:
            raise SpecError('спецификация больше 2 МБ: это не она')
        with open(file, encoding='utf-8-sig') as f:
            data = json.load(f)
    except OSError as exc:
        raise SpecError(f'спецификация не читается: {exc}') from None
    except ValueError as exc:
        raise SpecError(f'спецификация — не JSON: {exc}') from None
    if not isinstance(data, dict):
        raise SpecError('спецификация — объект JSON с полями project, types, mechanisms, signals')
    return data


def _source_context(project_dir, unit):
    # Lazy import: intake reads pipeline state, which in turn uses plcspec.
    import plcintake
    try:
        return plcintake.ownership_context(project_dir, unit)
    except (plcintake.IntakeError, OSError, KeyError) as exc:
        raise SpecError(str(exc)) from exc


def stamp_source_ownership(project_dir, unit, spec):
    """Bind a newly authored spec to current ownership. Never update an old binding."""
    context = _source_context(project_dir, unit)
    binding = context[0] if context else None
    if 'source_ownership' in spec and spec['source_ownership'] != binding:
        raise SpecError('нельзя обновлять отметку устаревшей спецификации; пересоздайте её по текущим источникам')
    return dict(spec, source_ownership=binding) if binding else dict(spec)


def require_source_ownership(project_dir, unit, spec):
    """Reject stale stamps and field claims outside this unit's confirmed source rows."""
    context = _source_context(project_dir, unit)
    if context is None:
        if 'source_ownership' in spec:
            raise SpecError('для отмеченной спецификации отсутствуют данные принадлежности механизмов этого PLC')
        return
    binding, mechanisms, signals = context
    if spec.get('source_ownership') != binding:
        raise SpecError('спецификация не соответствует текущей ревизии принадлежности механизмов этого PLC')
    selected = [m['behavior']['selection'] for m in mechanisms if m.get('behavior', {}).get('selection')]
    try:
        plcbehavior.validate_selections(selected)
    except ValueError as exc:
        raise SpecError(str(exc)) from exc
    _require_source_rows(spec, mechanisms, signals)


def source_behavior_request(project_dir, unit, spec, *, dependency_adapter=None):
    """Build inputs for the shared library resolver, never a write authorization."""
    if dependency_adapter not in (None, 'running_permit_v1'):
        raise SpecError('неподдерживаемый адаптер зависимостей PLC')
    require_source_ownership(project_dir, unit, spec)
    import plcintake
    try:
        request = plcintake.behavior_request(project_dir, unit, expected_binding=spec.get("source_ownership"))
        if request and request['plan']['dependencies'] and dependency_adapter:
            request['dependency_adapter'] = dependency_adapter
        return request
    except plcintake.IntakeError as exc:
        raise SpecError(str(exc)) from exc


def reviewed_build_handoff(project_dir, unit, spec):
    import plcintake
    try:
        return plcintake.reviewed_build_handoff(project_dir, unit, expected_binding=spec['source_ownership'])
    except plcintake.IntakeError as exc:
        raise SpecError(str(exc)) from exc


def require_source_behavior(project_dir, unit, spec, *, dependency_adapter=None):
    """Resolve the exact current plan. Only an offline draft candidate can pass."""
    request = source_behavior_request(project_dir, unit, spec, dependency_adapter=dependency_adapter)
    if request is None:
        return None
    try:
        catalog = plcbehavior.plcmechanisms.project_implementation_catalog(request['plan']['project_id'])
        result = catalog.call('implementation_plan', request)
    except (AttributeError, KeyError, ValueError) as exc:
        raise SpecError('не установлен общий проверенный реестр реализации PLC') from exc
    if (result.get('status') != 'draft_candidate' or
            result.get('plan_sha256') != plcbehavior.plcmechanisms._hash(request['plan']) or
            result.get('targets_sha256') != plcbehavior.plcmechanisms._hash({row['controller']: row for row in request['targets']})):
        raise SpecError('поведение механизмов PLC не квалифицировано для генерации')
    if request['plan']['dependencies']:
        graph = result.get('dependency_graph') or {}
        if not dependency_adapter or graph.get('adapter') != dependency_adapter:
            raise SpecError('зависимости PLC не подтверждены для выбранного адаптера')
    return result


def _require_source_rows(spec, mechanisms, signals):
    source_mechanisms = {m['id']: m for m in mechanisms}
    source_signals = {s['id']: s for s in signals}
    used_mechanisms, used_signals = set(), set()
    directions = {'di': 'in', 'ai': 'in', 'do': 'out', 'ao': 'out'}

    def signal_claim(sid, mid, direction, role, channel):
        got = source_signals.get(sid) if isinstance(sid, str) else None
        if not got or got['mechanism_id'] != mid or sid in used_signals:
            raise SpecError(f'{role}: сигнал отсутствует у этого механизма/PLC или уже использован')
        if not str(channel or '').strip() or directions.get(got['group']) != direction:
            raise SpecError(f'{role}: нет канала или направление противоречит источнику')
        if mid and got['role'] not in ('other_documented', role):
            raise SpecError(f'{role}: назначение не соответствует источнику ({got["role"]})')
        program = got.get('channel_program')
        expected = plcownership.channel_identity(program, got.get('ide_channel'))
        if not expected or plcownership.channel_identity(program, channel) != expected:
            raise SpecError(f'{role}: канал IDE не соответствует подтверждённому адресу источника ({expected or "не установлен"})')
        used_signals.add(sid)

    # Old drawing indexes without ownership observations stay compatible.
    if not source_mechanisms and not source_signals:
        return
    for row in spec.get('mechanisms') or []:
        if not isinstance(row, dict):
            raise SpecError('неверная строка механизма')
        mid = row.get('source_mechanism_id')
        if not isinstance(mid, str) or mid not in source_mechanisms or mid in used_mechanisms:
            raise SpecError(f'{row.get("id")}: механизм отсутствует в подтверждённых источниках PLC или повторяется')
        behavior = source_mechanisms[mid].get('behavior') or {}
        declaration = {k: behavior[k] for k in ('selection', 'bindings', 'dependencies', 'style')} if behavior.get('selection') else None
        if declaration or 'source_behavior' in row:
            if not declaration or row.get('source_behavior') != declaration:
                raise SpecError(f'{row.get("id")}: source_behavior не соответствует подтверждённому выбору')
        for binding in (declaration or {}).get('bindings', []):
            side = 'in' if binding['direction'] == 'input' else 'out'
            claimed = row.get('source_signals', {})
            claims = claimed.get(side, {}) if isinstance(claimed, dict) else {}
            if not isinstance(claims, dict) or claims.get(binding['role']) != binding['signal']:
                raise SpecError(f'{row.get("id")}: роль не соответствует подтверждённой привязке поведения')
        used_mechanisms.add(mid)
        maps = row.get('source_signals') or {}
        if not isinstance(maps, dict) or set(maps) - {'in', 'out'}:
            raise SpecError('source_signals: требуются словари in/out с идентификаторами сигналов')
        for side in ('in', 'out'):
            authored, claims = row.get(side, {}), maps.get(side, {})
            if not isinstance(authored, dict) or not isinstance(claims, dict) or authored.keys() != claims.keys():
                raise SpecError(f'{row.get("id")}: все сигналы {side} должны иметь исходный идентификатор')
            for role, sid in claims.items():
                signal_claim(sid, mid, side, role, authored[role])
    for row in spec.get('signals') or []:
        if not isinstance(row, dict):
            raise SpecError('неверная строка системного сигнала')
        signal_claim(row.get('source_signal_id'), '', row.get('dir'), row.get('id'), row.get('channel'))
    if source_mechanisms.keys() - used_mechanisms or source_signals.keys() - used_signals:
        raise SpecError('в спецификации пропущены подтверждённые механизмы или сигналы этого PLC')


def _role(item) -> str:
    """The name of a signal of a kind: «level:INT» (a signal that is a number) → «level»."""
    return str(item).partition(':')[0].strip()


def _direction(channel: str) -> str:
    """'in' / 'out' / '' by the name of a channel: I0, IW3, %IX0.1 — an input, Q5, QW1 — an output; Haiwell X12 — an
    input, Y3 — an output."""
    m = CHANNEL.match(channel)
    name = (m.group(2) if m else channel if HAIWELL.match(channel) else '').lstrip('%').upper()
    return 'in' if name.startswith(('I', 'X')) else 'out' if name.startswith(('Q', 'Y')) else ''


def signals(data: dict) -> list:
    """Every signal of the specification as a row: {owner, role, dir, channel, title, src} — of the mechanisms first."""
    rows = []
    for m in data.get('mechanisms') or []:
        if not isinstance(m, dict):
            continue
        for side in ('in', 'out'):
            part = m.get(side)
            for role, channel in (part.items() if isinstance(part, dict) else ()):
                rows.append({'owner': str(m.get('id') or ''), 'role': str(role), 'dir': side, 'channel': str(channel or ''),
                             'title': str(m.get('title') or ''), 'src': str(m.get('src') or '')})
    for s in data.get('signals') or []:
        if isinstance(s, dict):
            rows.append({'owner': '', 'role': str(s.get('id') or ''), 'dir': str(s.get('dir') or ''),
                         'channel': str(s.get('channel') or ''), 'title': str(s.get('title') or ''), 'src': str(s.get('src') or '')})
    return rows


def _num(v) -> str:
    m = re.match(r'\s*(\d+)', str(v or ''))
    return str(int(m.group(1))) if m else ''


def _against_drawing(mechanisms: list, drawn: list, add) -> None:
    """Every mechanism with a motor on the scheme (drawkit.mechanisms) has its line in the specification: a
    mechanism names its number on the scheme in `drawing` («14» for 14M1). The count of `expected` is written by the
    same model that writes the list, so it can miss the same mechanism twice; the scheme cannot."""
    named = {}
    for m in mechanisms:
        if isinstance(m, dict):
            n = _num(m.get('drawing'))
            if n:
                named.setdefault(n, []).append(str(m.get('id') or '?'))
            else:
                add('warning', 'схема', f"у механизма {m.get('id') or '?'} нет drawing — номера на схеме («14» для 14M1): "
                                        'без него его не сверить со схемой')
    on_scheme = {_num(r.get('mechanism')): r for r in drawn if isinstance(r, dict) and _num(r.get('mechanism'))}
    for n, r in sorted(on_scheme.items(), key=lambda kv: int(kv[0])):
        if r.get('drive') and n not in named:
            devs = ', '.join((r.get('devices') or [])[:6])
            sheets = ', '.join(str(s) for s in (r.get('sheets') or [])[:4])
            add('error', 'схема', f'на схеме механизм {n} с двигателем ({devs}; листы {sheets}) — в спецификации его нет: '
                                  'допишите механизм с drawing: "' + n + '"')
    for n, ids in sorted(named.items(), key=lambda kv: int(kv[0])):
        if n not in on_scheme:
            add('warning', 'схема', f"{', '.join(ids)}: номера {n} на схеме нет — проверьте drawing")
        elif len(ids) > 1:
            add('warning', 'схема', f"номер {n} на схеме у нескольких механизмов: {', '.join(ids)}")


# the name Machine Expert gives a module on the bus; any other name of a device is one the engineer gave it himself
MODULE = re.compile(r'Module_\d+$', re.I)


def _bus_order(item) -> tuple:
    """Module_2 before Module_10: the devices of a message go in the order of the bus."""
    m = re.search(r'(\d+)$', item[0])
    return (re.sub(r'\d+$', '', item[0]).lower(), int(m.group(1)) if m else -1)


def absent_modules_text(controller: str, absent: dict, limit: int = 12) -> str:
    """One error for all the channels that stand on modules the controller does not name: which module, which
    channels, what to write. Before, this was a remark, the program and io_map.json were made all the same, and the
    build wrote a project with the processor alone — 4 variables of 12 on the channels (owner 07.12)."""
    parts = []
    for dev, rows in sorted(absent.items(), key=_bus_order):
        shown = ', '.join(f'{ch} — {where}' for ch, where in rows[:limit])
        parts.append(f"{dev}: {shown}" + (f' … ещё {len(rows) - limit}' if len(rows) > limit else ''))
    total = sum(len(rows) for rows in absent.values())
    return (f"каналов на модулях, которых в project.controller («{controller}») нет: {total} — " + '; '.join(parts)
            + '. Запишите в project.controller все модули шкафа по порядку на шине («TM241CE40T + 2×TM3DI32K + '
              'TM3DQ16T», Module_1 — первый на шине): состав шкафа по схеме называет plc_units {project_dir}, имена '
              'каналов — plc_channels. Пока модули не названы, программа и файл проекта не делаются')


def check(data: dict, channels=None, drawn=None, *, project_dir=None, unit=None) -> dict:
    """-> {'summary': {...}, 'issues': [{level, where, text}]}. `channels` — the rows of `plcproj.io` of the template
    (or of the built project): then every channel of the specification is looked up in the controller. Without them
    the channels are looked up in the catalog by `project.controller` (plcchan): the processor always, the modules when
    the controller names them («TM241CE40T + 2×TM3DI32K»)."""
    issues = []

    def add(level, where, text):
        issues.append({'level': level, 'where': where, 'text': text})

    if project_dir:
        try:
            require_source_ownership(project_dir, unit, data)
        except SpecError as exc:
            add('error', 'source_ownership', str(exc))

    project = data.get('project') if isinstance(data.get('project'), dict) else {}
    if not isinstance(data.get('project'), dict):
        add('error', 'project', 'нет раздела project: {name, controller, panel, link, template}')
    for key in ('name', 'controller'):
        if not str(project.get(key) or '').strip():
            add('error', 'project', f'не заполнено поле {key}')
    link = str(project.get('link') or '').strip().lower()
    if link and link not in LINKS:
        add('error', 'project', f'link: {link} — нужно одно из {", ".join(LINKS)}')
    elif not link:
        add('warning', 'project', 'связь с панелью (link) не решена: opcua, modbus_tcp или modbus_rtu — plc_link подскажет')

    types = data.get('types') if isinstance(data.get('types'), dict) else {}
    if not isinstance(data.get('types'), dict):
        add('error', 'types', 'нет раздела types: виды механизмов и сигналы, которые у каждого вида должны быть')
    for name, t in types.items():
        if not isinstance(t, dict):
            add('error', f'types.{name}', 'вид механизма — объект {title, in, out, optional}')
            continue
        for side in ('in', 'out', 'optional', 'faults', 'pulse'):
            if not isinstance(t.get(side, []), list) or not all(isinstance(x, str) for x in t.get(side, [])):
                add('error', f'types.{name}', f'{side} — список имён сигналов')
        roles = {_role(x) for side in ('in', 'out', 'optional') for x in (t.get(side) if isinstance(t.get(side), list) else [])}
        for side in ('faults', 'pulse'):   # what the generator makes protections of: signals the kind really has
            for x in (t.get(side) if isinstance(t.get(side), list) else []):
                if isinstance(x, str) and x.lstrip('!') not in roles:
                    add('error', f'types.{name}', f'{side}: сигнала «{x.lstrip("!")}» у вида нет (in, out, optional)')
        if 'pins' in t and not isinstance(t.get('pins'), dict):
            add('error', f'types.{name}', 'pins — объект «вход или выход блока: сигнал»')
        if not (t.get('in') or t.get('out')):
            add('warning', f'types.{name}', 'у вида нет ни одного обязательного сигнала: проверка полноты его не видит')

    mechanisms = data.get('mechanisms') if isinstance(data.get('mechanisms'), list) else []
    if not isinstance(data.get('mechanisms'), list):
        add('error', 'mechanisms', 'нет раздела mechanisms (список механизмов)')
    ids, by_type = {}, {}
    for n, m in enumerate(mechanisms, 1):
        if not isinstance(m, dict):
            add('error', f'mechanisms[{n}]', 'механизм — объект {id, type, title, in, out, src}')
            continue
        mid = str(m.get('id') or '')
        where = mid or f'mechanisms[{n}]'
        if not ID.match(mid):
            add('error', where, 'id — латиница, цифры и _, не с цифры (он станет именем экземпляра в программе)')
        elif mid.lower() in ids:
            add('error', where, f'id повторяется (механизмы {ids[mid.lower()]} и {n} по порядку)')
        ids.setdefault(mid.lower(), n)
        if not str(m.get('title') or '').strip():
            add('warning', where, 'нет названия (title): его увидит оператор на экране и в руководстве')
        if not str(m.get('src') or '').strip():
            add('warning', where, 'не сказано, откуда взят (src: файл, лист, пункт ТЗ) — инженеру нечем проверить')
        kind = str(m.get('type') or '')
        by_type[kind] = by_type.get(kind, 0) + 1
        t = types.get(kind)
        if not isinstance(t, dict):
            add('error', where, f'вид «{kind}» не описан в types' if kind else 'не назван вид механизма (type)')
            continue
        for side in ('in', 'out'):
            have = m.get(side) if isinstance(m.get(side), dict) else {}
            if side in m and not isinstance(m.get(side), dict):
                add('error', where, f'{side} — объект «сигнал: канал»')
            missing = [_role(r) for r in t.get(side, []) if isinstance(r, str) and _role(r) not in have]
            if missing:
                add('error', where, f'у вида «{kind}» должны быть сигналы {side}: {", ".join(missing)} — их нет. Нет на схеме — '
                                    'спросите инженера; не нужен этому виду — перенесите в optional')
            known = {_role(r) for r in list(t.get(side, [])) + list(t.get('optional', [])) if isinstance(r, str)}
            extra = [r for r in have if r not in known]
            if extra:
                add('warning', where, f'сигналы {side}, которых у вида «{kind}» нет: {", ".join(extra)} — допишите в types '
                                      '(in/out или optional) или уберите')
    for n, m in enumerate(mechanisms, 1):
        locks = m.get('interlocks') if isinstance(m, dict) and isinstance(m.get('interlocks'), dict) else {}
        for rule, names in locks.items():
            for other in (names if isinstance(names, list) else [names]):
                if rule not in ('requires_running', 'stops'):
                    add('warning', str(m.get('id') or f'mechanisms[{n}]'), f'блокировка «{rule}» генератору неизвестна: он знает '
                                                                         'requires_running (работает, пока работают они) и '
                                                                         'stops (они работают, пока работает он)')
                    break
                if str(other).lower() not in ids:
                    add('error', str(m.get('id') or f'mechanisms[{n}]'), f'блокировка {rule}: механизма {other} в спецификации нет')
                elif str(other).lower() == str(m.get('id') or '').lower():
                    add('error', str(m.get('id')), f'блокировка {rule}: механизм ссылается сам на себя')

    route_ids = set()
    for n, r in enumerate(data.get('routes') if isinstance(data.get('routes'), list) else [], 1):
        where = str(r.get('id') or f'routes[{n}]') if isinstance(r, dict) else f'routes[{n}]'
        if not isinstance(r, dict) or not ID.match(str(r.get('id') or '')):
            add('error', where, 'маршрут — объект {id латиницей, title, mechanisms: [от начала потока к концу]}')
            continue
        if str(r['id']).lower() in route_ids or str(r['id']).lower() in ids:
            add('error', where, 'id маршрута повторяется или занят механизмом')
        route_ids.add(str(r['id']).lower())
        chain = r.get('mechanisms') if isinstance(r.get('mechanisms'), list) else []
        if not chain:
            add('error', where, 'в маршруте нет механизмов (mechanisms: от начала потока к концу)')
        for other in chain:
            if str(other).lower() not in ids:
                add('error', where, f'механизма {other} в спецификации нет')
        if len({str(x).lower() for x in chain}) != len(chain):
            add('error', where, 'механизм назван в маршруте дважды')

    seen = set()
    for n, s in enumerate(data.get('signals') if isinstance(data.get('signals'), list) else [], 1):
        if not isinstance(s, dict):
            add('error', f'signals[{n}]', 'сигнал — объект {id, title, dir, channel, src}')
            continue
        sid = str(s.get('id') or '')
        where = sid or f'signals[{n}]'
        if not ID.match(sid):
            add('error', where, 'id — латиница, цифры и _, не с цифры')
        elif sid.lower() in seen or sid.lower() in ids:
            add('error', where, 'id повторяется')
        seen.add(sid.lower())
        if s.get('dir') not in ('in', 'out'):
            add('error', where, 'dir — in (вход контроллера) или out (выход)')

    rows = signals(data)
    used = {}
    known, source, catalog = None, '', None
    if channels is not None:
        known = {f"{r['device']}.{r['channel']}".lower(): r for r in channels}
        source = 'template'
    elif str(project.get('controller') or '').strip():
        catalog = plcchan.known(str(project['controller']))
        if catalog:
            known = {r['spec'].lower(): r for r in catalog['rows']}
            source = 'catalog'
    haiwell = bool(catalog and catalog['program'] == 'haiwell_happy')
    # Machine Expert names a channel by its device: Module_N the controller string does not name is not in the project.
    # A device under a name of the engineer's own (IN1, OUT2) is known only to a finished project: with the processor
    # alone it stays a remark, as before
    devices = {d['device'].lower() for d in catalog['devices']} if catalog and not haiwell else None
    strict = {'di', 'dq'} if catalog and not haiwell and not catalog['modules'] else None
    absent, unchecked = {}, set()
    no_channel = 0
    for r in rows:
        where = f"{r['owner']}.{r['role']}" if r['owner'] else r['role']
        ch = r['channel'].strip()
        if not ch:
            no_channel += 1
            continue
        ch = ch.lstrip('!').strip()   # «!DI.I11» — a normally closed contact: the generator puts NOT on it
        if haiwell:
            h = HAIWELL.match(ch)
            if not h:
                add('error', where, f'канал «{ch}» — у Haiwell канал — это адрес: X0 (вход), Y3 (выход), «!X5» — '
                                    'нормально замкнутый; какие есть у контроллера и модулей — plc_channels')
                continue
            ch = f'{h.group(1).upper()}{int(h.group(2))}'
        elif not CHANNEL.match(ch):
            if plcchan.is_address(ch):
                add('error', where, f'«{ch}» — адрес, а не имя канала: пишите «Устройство.Канал» — DI.I3 (вход 3 '
                                    'процессора), DQ.Q0, Module_1.I12; все имена по контроллеру — plc_channels')
            else:
                add('error', where, f'канал «{ch}» — нужно «Устройство.Канал», как в plc_io: DI.I0, Module_5.I12, DQ.Q3 '
                                    '(«!» впереди — нормально замкнутый контакт); все имена по контроллеру — plc_channels')
            continue
        used.setdefault(ch.lower(), []).append((where, bool(r['owner'])))
        way = _direction(ch)
        if way and r['dir'] in ('in', 'out') and way != r['dir']:
            add('error', where, f"{'вход' if r['dir'] == 'in' else 'выход'} стоит на канале {ch} — это "
                                f"{'выход' if way == 'out' else 'вход'} контроллера")
        dev = ch.split('.')[0]
        if source == 'catalog' and devices is not None and MODULE.match(dev) and dev.lower() not in devices:
            absent.setdefault(dev, []).append((ch.split('.', 1)[1], where))
        elif source == 'catalog' and strict is not None and dev.lower() not in strict:
            unchecked.add(dev)
        elif known is not None:
            row = known.get(ch.lower())
            if row is None and source == 'catalog':
                add('error', where, f"канала {ch} у {project.get('controller')} нет (по каталогу; plc_channels покажет, "
                                    'какие есть)')
            elif row is None:
                add('error', where, f'канала {ch} в контроллере шаблона нет (plc_io покажет, какие есть)')
            elif row.get('direction') in ('input', 'output') and r['dir'] in ('in', 'out') \
                    and (row['direction'] == 'input') != (r['dir'] == 'in'):
                add('error', where, f"канал {ch} в шаблоне — {'вход' if row['direction'] == 'input' else 'выход'}, а сигнал — "
                                    f"{'вход' if r['dir'] == 'in' else 'выход'}")
    for ch, owners in used.items():
        if len(owners) > 1:
            names = ", ".join(w for w, _ in owners[:6])
            if any(m for _, m in owners) and any(not m for _, m in owners):
                # the usual slip: a signal of a mechanism written out again in «signals»
                add('error', 'каналы', f'на канале {ch} два сигнала: {names} — сигнал механизма повторён в signals. В '
                                       'signals — только сигналы ВНЕ механизмов (аварийный стоп, общий пуск, давление): '
                                       'уберите повтор из signals, у механизма канал уже есть')
            else:
                add('error', 'каналы', f'на канале {ch} два сигнала: {names}')
    if absent:
        add('error', 'каналы', absent_modules_text(str(project.get('controller') or ''), absent))
    if unchecked:
        add('warning', 'каналы', f"устройств {', '.join(sorted(unchecked))} в project.controller нет — их каналы не "
                                 'проверены: модуль, переименованный в Machine Expert, виден только в готовом проекте '
                                 '(plc_spec_check {template_file}). Сборка не запишет файл, если такого устройства в '
                                 'проекте не окажется')
    if no_channel:
        add('warning', 'каналы', f'сигналов без канала: {no_channel} — они придут по сети или ещё не разведены; проверьте по схеме')

    expected = data.get('expected') if isinstance(data.get('expected'), dict) else {}
    counted = {'mechanisms': len(mechanisms), 'signals': len(rows)}
    for key, ru in (('mechanisms', 'механизмов'), ('signals', 'сигналов')):
        want = expected.get(key)
        if not isinstance(want, int) or isinstance(want, bool) or want <= 0:
            add('error', 'expected', f'не сказано, сколько {ru} на схеме (expected.{key}): пересчитайте по схеме, а не по '
                                     'тому, что уже выписано — иначе пропущенное не найти')
        elif want != counted[key]:
            add('error', 'expected', f'на схеме {ru}: {want}, в спецификации: {counted[key]} — '
                                     f"{'не хватает' if want > counted[key] else 'лишних'} {abs(want - counted[key])}"
                                     + (' (expected.signals — ВСЕ сигналы: in/out механизмов плюс signals вне механизмов)'
                                        if key == 'signals' else ''))
    if drawn is not None:
        _against_drawing(mechanisms, drawn, add)
    free = None
    if known is not None:
        free = sum(1 for key in known if key not in used)
    levels = {k: sum(1 for i in issues if i['level'] == k) for k in ('error', 'warning')}
    order = {'error': 0, 'warning': 1}
    issues.sort(key=lambda i: order.get(i['level'], 2))
    summary = {'mechanisms': counted['mechanisms'], 'signals': counted['signals'],
               'inputs': sum(1 for r in rows if r['dir'] == 'in'), 'outputs': sum(1 for r in rows if r['dir'] == 'out'),
               'by_type': dict(sorted(by_type.items(), key=lambda kv: -kv[1])), 'without_channel': no_channel,
               'errors': levels['error'], 'warnings': levels['warning'], 'complete': levels['error'] == 0}
    if free is not None and source == 'template':
        summary['template_channels'] = len(known)
        summary['template_channels_free'] = free
    summary['channels_checked_by'] = source or 'none'
    if absent:
        summary['absent_modules'] = {dev: [c for c, _ in rows_] for dev, rows_ in sorted(absent.items(), key=_bus_order)}
    if source == 'catalog':
        summary['controller_channels'] = len(known)
        summary['controller_channels_free'] = free
    return {'summary': summary, 'issues': issues}


def io_changes(data: dict, prefix: str = '') -> list:
    """What `plc_io_map` needs to put the signals of the specification on their channels: [{device, channel, variable}],
    the variable is «<id механизма>_<сигнал>» (or the id of a signal of its own) — the names the program declares."""
    out = []
    for r in signals(data):
        m = CHANNEL.match(r['channel'].strip())
        if not m:
            continue
        name = f"{r['owner']}_{r['role']}" if r['owner'] else r['role']
        out.append({'device': m.group(1), 'channel': m.group(2), 'variable': prefix + name})
    return out
