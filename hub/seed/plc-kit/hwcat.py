"""Каталог оборудования: панели (Weintek, ONI) и контроллеры с модулями (Haiwell, Schneider).

Данные — `catalog/*.json`, собраны из самих программ и документов производителей (tools/re/*_catalog.py), у
каждой строки источник. Здесь — поиск по тому, как модель записана в ТЗ или спецификации («cMT3072XH», «МТ8071iЕ»,
«ETG 7"», «15к42»), и проверка конфигурации контроллера (хватает ли места под модули).
"""
from __future__ import annotations

import difflib
import json
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent / 'catalog'
_CACHE: dict = {}

# Cyrillic letters that look like Latin ones: «МТ8071iЕ» typed in a Russian document is MT8071iE
_LOOK = str.maketrans('АВЕКМНОРСТХаеокрсухІі', 'ABEKMHOPCTXaeokpcyxIi')


def _load(name):
    if name not in _CACHE:
        p = HERE / name
        _CACHE[name] = json.loads(p.read_text(encoding='utf-8')) if p.exists() else {'models': []}
    return _CACHE[name]


def norm(s: str) -> str:
    return re.sub(r'[\s_\-()]+', '', str(s or '').translate(_LOOK)).upper()


def panels() -> list:
    """Все панели: [{vendor, program, model, aliases, inch, resolution, source, ...}]"""
    out = []
    for fn, key in (('panels_weintek.json', 'name'), ('panels_oni.json', 'article')):
        doc = _load(fn)
        for m in doc.get('models', []):
            row = dict(m)
            row['model'] = m.get(key)
            row['vendor'] = doc.get('vendor')
            row['program'] = doc.get('program')
            out.append(row)
    return [r for r in out if r.get('model')]


def _names(row):
    return [row['model']] + list(row.get('aliases') or [])


def find_panel(text: str, limit: int = 5) -> dict:
    """Панель по записи в документе. -> {found, panel | None, candidates, note}

    Точное совпадение артикула (без пробелов, дефисов, с кириллицей-двойником) — found. Иначе кандидаты по похожести
    и по диагонали из текста («15"», «7 дюймов»): агент показывает их инженеру, а не выбирает сам.
    """
    q = norm(text)
    rows = panels()
    for r in rows:
        if any(norm(n) == q for n in _names(r)):
            return {'found': True, 'panel': r, 'candidates': [], 'note': None}
    # the model is a word inside a longer text («Панель Weintek cMT3072XH 7"»)
    # the longest name found wins: «cMT3072X» in the text is cMT3072X (800x480), not the cMT3072 inside it
    hits = [(len(norm(n)), r, n) for r in rows for n in _names(r) if len(norm(n)) >= 6 and norm(n) in q]
    if hits:
        _, r, n = max(hits, key=lambda h: h[0])
        return {'found': True, 'panel': r, 'candidates': [], 'note': f'в тексте найдено «{n}»'}
    inch = None
    m = re.search(r'(\d{1,2}(?:[.,]\d)?)\s*(?:"|”|″|дюйм|inch|\'\')', str(text))
    if m:
        inch = float(m.group(1).replace(',', '.'))
    scored = []
    for r in rows:
        best = max(difflib.SequenceMatcher(None, q, norm(n)).ratio() for n in _names(r))
        if inch and r.get('inch') and abs(r['inch'] - inch) < 0.3:
            best += 0.25
        scored.append((best, r))
    scored.sort(key=lambda x: -x[0])
    cands = [dict(r, score=round(s, 2)) for s, r in scored[:limit] if s > 0.35]
    note = (f'«{text}» нет среди {len(rows)} моделей Weintek и ONI. Похожие — ниже; спросить инженера, какая '
            f'панель на самом деле, разрешение не угадывать.')
    return {'found': False, 'panel': None, 'candidates': cands, 'note': note}


def controllers() -> list:
    out = []
    for fn in ('plc_haiwell.json', 'plc_schneider.json'):
        doc = _load(fn)
        for kind in ('cpus', 'modules'):
            for m in doc.get(kind, []):
                out.append(dict(m, vendor=doc.get('vendor'), program=doc.get('program'),
                                role='cpu' if kind == 'cpus' else 'module'))
    return out


def _split_config(text: str) -> list:
    """«T60S0T + H40DI + 2×H64XDT» -> ['T60S0T', 'H40DI', 'H64XDT', 'H64XDT']"""
    items = []
    for part in re.split(r'[+,;]|\bи\b', str(text or '')):
        part = part.strip()
        if not part:
            continue
        m = re.match(r'(\d+)\s*[x×хX*]\s*(.+)', part)            # «2×H64XDT»
        if m:
            n, name = int(m.group(1)), m.group(2)
        else:
            m = re.match(r'(.+?)\s*[x×хX*]\s*(\d+)$', part)       # «TM3DI16 ×2»
            n, name = (int(m.group(2)), m.group(1)) if m and re.search(r'\s|[×*]', part[len(m.group(1)):]) \
                else (1, part)
        items += [name.strip()] * n
    return items


def find_controller(text: str) -> dict:
    """Контроллер и модули по записи «T60S0T + H40DI + 2×H64XDT» или «TM241CE40T, TM3DI16 ×2».

    -> {ok, cpu, modules, io: {di, do, ai, ao}, limit, problems, unknown}
    """
    rows = controllers()
    by = {}
    for r in rows:
        by.setdefault(norm(r['model']), r)
        # «B20M0R/T» is two models, B20M0R and B20M0T: the part after the slash replaces the end of the first
        parts = r['model'].split('/')
        for v in parts[1:]:
            by.setdefault(norm(parts[0][:len(parts[0]) - len(v)] + v), r)
        by.setdefault(norm(parts[0]), r)
    found, unknown = [], []
    for name in _split_config(text):
        r = by.get(norm(name)) or by.get(norm(re.sub(r'-E$', '', name, flags=re.I)))
        (found if r else unknown).append(r or name)
    cpus = [r for r in found if r['role'] == 'cpu']
    cpu = cpus[0] if cpus else None
    mods = [r for r in found if r['role'] == 'module']
    problems = []
    if not cpu:
        problems.append('процессора среди названного нет — первым должен идти CPU (T60S0T, TM241CE40T …)')
    if len(cpus) > 1:
        problems.append(f"названо {len(cpus)} процессора ({', '.join(c['model'] for c in cpus)}) — в одной "
                        f"конфигурации один CPU; каналы посчитаны только для {cpu['model']}")
    # channels of the one controller: its CPU and its modules (a second CPU is a mistake, not more channels)
    io = {k: sum(int(r.get(k) or 0) for r in ([cpu] if cpu else []) + mods) for k in ('di', 'do', 'ai', 'ao')}
    limit = None
    counted = [m for m in mods if m.get('kind') not in ('bus_expansion', 'bus_coupler')]
    if cpu:
        if cpu['vendor'] == 'Schneider Electric':
            # the 14-module bus needs both ends: the transmitter TM3XTRA1 and the receiver TM3XREC1
            tra = any(m['model'] == 'TM3XTRA1' for m in mods)
            rec = any(m['model'] == 'TM3XREC1' for m in mods)
            if tra != rec:
                problems.append(f"для расширения шины нужны оба модуля TM3XTRA1 и TM3XREC1, названо только "
                                f"{'TM3XTRA1' if tra else 'TM3XREC1'}")
            limit = cpu.get('max_modules_with_bus_expansion' if tra and rec else 'max_modules')
        else:
            limit = cpu.get('max_modules')
        if limit == 0 and counted:
            problems.append(f"{cpu['model']} — без модулей расширения (серия C), названо {len(counted)}: "
                            f"нужен процессор серии T/H/N или AT/AH")
        elif limit is not None and len(counted) > limit:
            how = '' if cpu['vendor'] != 'Schneider Electric' or limit == 14 else \
                ' (до 14 — с модулями шины TM3XTRA1 + TM3XREC1)'
            problems.append(f"на {cpu['model']} ставится не больше {limit} модулей{how}, названо {len(counted)}")
        elif limit is None and counted:
            problems.append(f"сколько модулей ставится на {cpu['model']}, в каталоге нет — названо {len(counted)}, "
                            f"уточнить у инженера")
        other = {m['vendor'] for m in mods} - {cpu['vendor']}
        if other:
            problems.append(f"модули другой марки ({', '.join(sorted(other))}) с процессором {cpu['vendor']}")
    if unknown:
        problems.append('нет в каталоге: ' + ', '.join(unknown) + ' — уточнить модель у инженера')
    return {'ok': not problems, 'cpu': cpu, 'modules': mods, 'io': io, 'limit': limit,
            'problems': problems, 'unknown': unknown}


# ── Modules for the channels the object needs: the fewest spare channels, then the fewest modules ──────────────────
# Which modules go on which processor (Haiwell): the series of the processor and the series of its modules — the two
# objects of the company agree (Благовещенск: T60S0T + H40DI + H64XDT; ВНИИ СОИ: AT16S0T + A16DI + A16XDT). The S…
# analog modules of the T/H/N line are from the catalogue, not met on an object yet.
HAIWELL_SERIES = [(r'^(AT|AH|AC)', ('A',)), (r'^[THN]\d', ('H', 'S'))]
DIGITAL = ('digital',)
ANALOG = ('analog', 'temperature')


def _haiwell_prefixes(cpu_model: str):
    for rx, prefixes in HAIWELL_SERIES:
        if re.match(rx, cpu_model):
            return prefixes
    return None


def _output_kind(model: str, vendor: str) -> str:
    """'relay' / 'transistor' of an output module or a processor ('' — no outputs or not told by the name)."""
    m = norm(model)
    if vendor == 'Haiwell':
        mm = re.match(r'^[A-Z]*\d+[A-Z]*?(DOR|DOT|XDR|XDT)$', m)
        if mm:
            return 'relay' if mm.group(1).endswith('R') else 'transistor'
        mm = re.match(r'^[A-Z]+\d+[SM]\d([RT])', m)
        return {'R': 'relay', 'T': 'transistor'}.get(mm.group(1), '') if mm else ''
    if re.match(r'^TM3D[QM]\d+R', m) or re.match(r'^TM2\d+C\w*R$', m) or re.match(r'^TM241C\w*\d+R$', m):
        return 'relay'
    if re.match(r'^TM3D[QM]\d+[TU]', m) or re.match(r'^TM241C\w*\d+[TU]$', m):
        return 'transistor'
    return ''


def module_candidates(cpu: dict, output: str = '') -> list:
    """Modules that go on this processor and give I/O channels, without terminal variants (Schneider G / K, but the
    32-channel ones exist only as K), of the output kind wanted (relay / transistor)."""
    vendor = cpu['vendor']
    out = []
    for m in controllers():
        if m['role'] != 'module' or m['vendor'] != vendor or m.get('kind') not in DIGITAL + ANALOG:
            continue
        model = m['model']
        if vendor == 'Haiwell':
            pref = _haiwell_prefixes(cpu['model'])
            if not pref or not model.startswith(pref) or model.startswith('LR'):
                continue
            if m.get('kind') in ANALOG and int(m.get('ai') or 0) + int(m.get('ao') or 0) == 0:
                continue
        else:
            if re.search(r'G$', model) or (model.endswith('K') and not re.search(r'32', model)):
                continue
            if re.match(r'^TM3(DI8A|DIA8)$', model):          # 120/230 V AC inputs: only when the scheme says so
                continue
        if int(m.get('do') or 0) and output and _output_kind(model, vendor) not in ('', output):
            continue
        if vendor == 'Schneider Electric' and re.match(r'^TM3DQ\d+U', model) and output != 'sink':
            continue
        if not any(int(m.get(k) or 0) for k in ('di', 'do', 'ai', 'ao')):
            continue
        out.append(m)
    return out


def _choose(cpu: dict, dig: list, ana: list, left: dict, problems: list, by_count: bool = False) -> list:
    chosen = []
    for group, keys in ((dig, ('di', 'do')), (ana, ('ai', 'ao'))):
        if not (left[keys[0]] or left[keys[1]]):
            continue
        if not group:
            if not problems:
                problems.append(f'нет модулей {"/".join(k.upper() for k in keys)} для {cpu["model"]} в каталоге')
            continue
        got = _cheapest(group, (left[keys[0]], left[keys[1]]), keys, by_count)
        if got[0] >= 10 ** 9:
            problems.append(f'каналы {"/".join(k.upper() for k in keys)} не набираются модулями каталога')
            continue
        chosen += list(got[2])
    return chosen


def _cheapest(cands: list, need: tuple, keys: tuple, by_count: bool = False) -> tuple:
    """Fewest channels in all, then fewest modules, that cover `need` (two kinds of channel): dynamic programming over
    what is still to cover. -> (channels, modules, [models])"""
    a_max, b_max = need
    INF = (10 ** 9, 10 ** 9, ())
    best = [[INF] * (b_max + 1) for _ in range(a_max + 1)]
    best[0][0] = (0, 0, ())
    rows = [(int(m.get(keys[0]) or 0), int(m.get(keys[1]) or 0), m['model']) for m in cands]
    rows = [r for r in rows if r[0] or r[1]]
    for a in range(a_max + 1):
        for b in range(b_max + 1):
            if a == 0 and b == 0:
                continue
            cur = INF
            for x, y, model in rows:
                if (a and x) or (b and y):
                    prev = best[max(0, a - x)][max(0, b - y)]
                    if prev[0] >= 10 ** 9:
                        continue
                    cand = (prev[0] + x + y, prev[1] + 1, prev[2] + (model,))
                    if ((cand[1], cand[0]) < (cur[1], cur[0])) if by_count else (cand[:2] < cur[:2]):
                        cur = cand
            best[a][b] = cur
    return best[a_max][b_max]


def pick_modules(cpu_model: str, need: dict, reserve: float = 0.1, output: str = '') -> dict:
    """Expansion modules for the channels an object needs, economical: a module no bigger than the channels left
    after the processor's own, with `reserve` spare (0.1 — 10 %, rounded up). Fewest channels in all, then fewest
    modules; the limit of modules of the processor is checked.

    -> {ok, cpu, need, with_reserve, cpu_io, modules: [model…], config: 'T60S0T + H40DI + …', io, spare, problems}"""
    r = find_controller(cpu_model)
    cpu = r['cpu']
    if not cpu:
        return {'ok': False, 'cpu': None, 'problems': r['problems'] or [f'процессор {cpu_model} не найден']}
    try:
        reserve = max(0.0, min(1.0, float(reserve)))
    except (TypeError, ValueError):
        reserve = 0.1
    need = {k: max(0, int((need or {}).get(k) or 0)) for k in ('di', 'do', 'ai', 'ao')}
    import math
    want = {k: (math.ceil(v * (1 + reserve)) if v else 0) for k, v in need.items()}
    own = {k: int(cpu.get(k) or 0) for k in want}
    left = {k: max(0, want[k] - own[k]) for k in want}
    output = output or _output_kind(cpu['model'], cpu['vendor'])
    problems = []
    limit = cpu.get('max_modules') if cpu['vendor'] == 'Haiwell' else cpu.get('max_modules')
    if limit == 0 and any(left.values()):
        return {'ok': False, 'cpu': cpu['model'], 'vendor': cpu['vendor'], 'need': need, 'reserve': reserve,
                'with_reserve': want, 'cpu_io': own, 'modules': [], 'config': cpu['model'], 'io': own,
                'spare': {k: own[k] - need[k] for k in own}, 'limit': 0,
                'limit_source': cpu.get('limit_source') or '', 'output': output,
                'problems': [f'{cpu["model"]} без модулей расширения, а каналов процессора не хватает: '
                             + ', '.join(f'{k.upper()} {own[k]} из {want[k]}' for k in want if left[k])
                             + ' — нужна серия T/H/N или AT/AH']}
    if cpu['vendor'] == 'Haiwell' and _haiwell_prefixes(cpu['model']) is None and any(left.values()):
        problems.append(f'{cpu["model"]}: какие модули ставятся на эту серию, в каталоге не сказано — уточнить')
    cands = module_candidates(cpu, output) if any(left.values()) and not problems else []
    dig = [m for m in cands if m['kind'] in DIGITAL]
    ana = [m for m in cands if m['kind'] in ANALOG]
    chosen = _choose(cpu, dig, ana, left, problems)
    if limit and len(chosen) > limit:
        # more modules than the processor takes: the fewest modules instead (bigger ones), then the fewest channels
        chosen = _choose(cpu, dig, ana, left, [], by_count=True)
    by = {m['model']: m for m in cands}
    chosen.sort(key=lambda x: (by[x]['kind'] in ANALOG, -sum(int(by[x].get(k) or 0) for k in ('di', 'do', 'ai', 'ao')), x))
    io = {k: own[k] + sum(int(by[m].get(k) or 0) for m in chosen) for k in own}
    if limit is not None and len(chosen) > limit:
        bus = cpu['vendor'] == 'Schneider Electric' and len(chosen) <= (cpu.get('max_modules_with_bus_expansion') or 0)
        problems.append(f'нужно {len(chosen)} модулей, а на {cpu["model"]} ставится {limit}'
                        + (' — с TM3XTRA1 + TM3XREC1 до 14' if bus else ' — нужен процессор больше'))
    counts = {}
    for m in chosen:
        counts[m] = counts.get(m, 0) + 1
    config = ' + '.join([cpu['model']] + [f'{n}×{m}' if n > 1 else m for m, n in counts.items()])
    return {'ok': not problems, 'cpu': cpu['model'], 'vendor': cpu['vendor'], 'need': need, 'reserve': reserve,
            'with_reserve': want, 'cpu_io': own, 'modules': chosen, 'config': config, 'io': io,
            'spare': {k: io[k] - need[k] for k in io}, 'limit': limit,
            'limit_source': cpu.get('limit_source') or '', 'output': output, 'problems': problems}


def compare_config(config: str, need: dict, reserve: float = 0.1) -> dict:
    """A configuration named in the documents against the economical one for the same need: which modules are
    bigger than needed. -> {given, proposal, saved_channels, saved_modules, notes}"""
    need = {k: max(0, int((need or {}).get(k) or 0)) for k in ('di', 'do', 'ai', 'ao')}
    given = find_controller(config)
    if not given['cpu']:
        return {'given': given, 'proposal': None, 'notes': given['problems']}
    prop = pick_modules(given['cpu']['model'], need, reserve)
    cap = lambda io: sum(io.values())  # noqa: E731
    g_mod = [m for m in given['modules'] if m.get('kind') not in ('bus_expansion', 'bus_coupler', 'communication')]
    notes = []
    short = {k: v for k, v in need.items() if v and given['io'].get(k, 0) < v}
    if short:
        notes.append('в названной конфигурации не хватает каналов: '
                     + ', '.join(f'{k.upper()} {given["io"].get(k, 0)} из {v}' for k, v in short.items()))
    saved_ch = cap(given['io']) - cap(prop.get('io') or {}) if prop.get('io') else 0
    saved_mod = len(g_mod) - len(prop.get('modules') or [])
    if prop.get('ok') and not short and (saved_ch >= 8 or saved_mod > 0):
        notes.append(f'экономнее: {prop["config"]} — на {saved_ch} каналов'
                     + (f' и {saved_mod} модул{"ь" if saved_mod == 1 else "я" if saved_mod < 5 else "ей"}' if saved_mod > 0 else '')
                     + ' меньше, запас ' + ', '.join(f'{k.upper()} +{v}' for k, v in prop['spare'].items() if v or need[k]))
    return {'given': {'config': config, 'io': given['io'], 'modules': [m['model'] for m in g_mod],
                      'problems': given['problems']},
            'proposal': prop, 'saved_channels': saved_ch, 'saved_modules': saved_mod, 'notes': notes}


class MeDeviceError(ValueError):
    pass


def me_device(model: str) -> dict:
    """Machine Expert 2.2 device identification for a Schneider model: {'type', 'id', 'version'}.

    From the ME 2.2 device repository (catalog `me_device_source`). Raises MeDeviceError when the model is
    unknown or the repository has no device for it.
    """
    key = norm(model)
    for row in _load('plc_schneider.json').get('cpus', []) + _load('plc_schneider.json').get('modules', []):
        if norm(row['model']) == key:
            if not row.get('me_device'):
                raise MeDeviceError(f'{row["model"]}: нет описания устройства в репозитории Machine Expert 2.2')
            return dict(row['me_device'])
    raise MeDeviceError(f'{model}: модели нет в каталоге Schneider')


def me_device_tree(controller: str, modules: list) -> dict:
    """Device tree for a Machine Expert 2.2 project: TM241 controller and TM3 modules on its IO bus, in order.

    Returns {'controller': {model, type, id, version}, 'io_bus': [{slot, model, type, id, version}, …]}.
    Checks the limits from the catalog: up to 7 TM3 modules locally, 14 with TM3XTRA1 + TM3XREC1; bus
    modules (TM3XTRA1/TM3XREC1) do not count. Raises MeDeviceError on an unknown model or too many modules.
    """
    doc = _load('plc_schneider.json')
    cpu = next((c for c in doc.get('cpus', []) if norm(c['model']) == norm(controller)), None)
    if cpu is None:
        raise MeDeviceError(f'{controller}: контроллера нет в каталоге Schneider')
    bus = [norm(m) for m in modules]
    io = [m for m in bus if m not in ('TM3XTRA1', 'TM3XREC1') and not m.startswith('TM3BC')]
    expanded = 'TM3XTRA1' in bus and 'TM3XREC1' in bus
    limit = cpu.get('max_modules_with_bus_expansion' if expanded else 'max_modules') or 7
    if len(io) > limit:
        raise MeDeviceError(f'{cpu["model"]}: модулей TM3 {len(io)}, можно не больше {limit}'
                            + ('' if expanded else ' (14 — с TM3XTRA1 + TM3XREC1)'))
    if expanded:
        tx, rx = bus.index('TM3XTRA1'), bus.index('TM3XREC1')
        if rx != tx + 1:
            raise MeDeviceError(f'{cpu["model"]}: TM3XREC1 должен идти сразу после TM3XTRA1')
        local = [m for m in bus[:bus.index('TM3XTRA1')] if m in io]
        per = cpu.get('max_modules') or 7
        if len(local) > per or len(io) - len(local) > per:
            raise MeDeviceError(f'{cpu["model"]}: до TM3XTRA1 и после TM3XREC1 — не больше {per} модулей в каждой части '
                                f'(сейчас {len(local)} и {len(io) - len(local)})')
    tree = {'controller': dict(model=cpu['model'], **me_device(cpu['model'])), 'io_bus': []}
    known = {norm(x['model']) for x in doc.get('modules', [])}
    for slot, m in enumerate(modules, 1):
        if norm(m) not in known:
            raise MeDeviceError(f'{m}: это не модуль TM3 из каталога (слот {slot})')
        row = me_device(m)
        tree['io_bus'].append(dict(slot=slot, model=norm(m), **row))
    return tree
