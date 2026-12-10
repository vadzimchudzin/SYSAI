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


# Native Machine Expert order labels are not physical BOM aliases. In particular,
# CE40T and CE40U have different electrical outputs despite sharing a native identity.
def me_order_model(label: str) -> str:
    key = norm(label)
    return 'TM241CE40T' if key == 'TM241CE40T/U' else key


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


MAX_BOM_ITEMS = 128  # Parser resource limit, not a hardware limit.


def _sku_key(label):
    # Preserve suffixes and separators; only normalize case/document lookalikes.
    return label.strip().translate(_LOOK).upper()


def _split_config(text: str) -> list:
    """«T60S0T + H40DI + 2×H64XDT» -> ['T60S0T', 'H40DI', 'H64XDT', 'H64XDT']"""
    items = []
    for part in re.split(r'[+,;]|\bи\b', str(text or '')):
        part = part.strip()
        if not part:
            continue
        m = re.fullmatch(r'(\d+)\s*[x×хX*]\s*(.+)', part)
        if m:
            digits, name = m.groups()
        else:
            m = re.fullmatch(r'(.+?)\s*[x×хX*]\s*(\d+)', part)
            if m and re.search(r'\s|[×*]', part[len(m.group(1)):]):
                name, digits = m.groups()
            else:
                digits, name = '1', part
        if (len(digits) > len(str(MAX_BOM_ITEMS)) or
                not 1 <= int(digits) <= MAX_BOM_ITEMS - len(items)):
            raise ValueError(f'Недопустимое количество в «{part[:80]}»: BOM до {MAX_BOM_ITEMS} позиций')
        items.extend([name.strip()] * int(digits))
    return items


def find_controller(text: str) -> dict:
    """Контроллер и модули по записи «T60S0T + H40DI + 2×H64XDT» или «TM241CE40T, TM3DI16 ×2».

    `ok` means no lookup/structural issue was detected. `io` is diagnostic;
    this lookup never verifies electrical compatibility or approves the BOM.
    """
    rows = controllers()
    by = {}
    for r in rows:
        parts = r['model'].split('/')
        keys = [r['model'], parts[0]] + [parts[0][:-len(v)] + v for v in parts[1:]]
        for key in keys:
            bucket = by.setdefault(_sku_key(key), [])
            if r not in bucket:
                bucket.append(r)
    problems = []
    found, unknown, ambiguous = [], [], []
    try:
        items = _split_config(text)
    except ValueError as exc:
        items = []
        problems.append(str(exc))
    for name in items:
        matches = by.get(_sku_key(name), [])
        if not matches:
            unknown.append(name)
        elif len(matches) != 1 or '/' in matches[0]['model']:
            ambiguous.append(name)
        else:
            found.append(matches[0])
    if ambiguous:
        problems.append('Не установлен точный артикул для групповой/неоднозначной записи: ' + ', '.join(ambiguous))
    cpus = [r for r in found if r['role'] == 'cpu']
    cpu = cpus[0] if cpus else None
    mods = [r for r in found if r['role'] == 'module']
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
        limit = cpu.get('max_modules')
        if cpu['vendor'] == 'Schneider Electric':
            expanded, topology_problem = _tm3_topology(cpu, [m['model'] for m in mods])
            if topology_problem:
                problems.append(topology_problem)
            elif expanded:
                limit = cpu.get('max_modules_with_bus_expansion')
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
        if any(m['vendor'] == cpu['vendor'] and not _supported_module(cpu, m) for m in mods):
            problems.append('Сочетание серий не подтверждено каталогом — уточнить у инженера')
        if other:
            problems.append(f"модули другой марки ({', '.join(sorted(other))}) с процессором {cpu['vendor']}")
    if unknown:
        problems.append('нет в каталоге: ' + ', '.join(unknown) + ' — уточнить модель у инженера')
    return {'ok': not problems, 'cpu': cpu, 'modules': mods, 'io': io, 'limit': limit,
            'problems': problems, 'unknown': unknown, 'ambiguous': ambiguous,
            'status': 'blocked' if problems else 'needs_evidence', 'approved': False}



def _tm3_topology(cpu, bus):
    """Structural check only; does not establish current draw or hardware compatibility."""
    tx, rx = 'TM3XTRA1', 'TM3XREC1'
    if any(m.startswith('TM3BC') for m in bus):
        return False, 'Топология с шинным ответвителем TM3BC не подтверждена'
    if tx not in bus and rx not in bus:
        return False, None
    if bus.count(tx) != 1 or bus.count(rx) != 1:
        return False, 'Для расширения шины нужны ровно по одному TM3XTRA1 и TM3XREC1'
    pos = bus.index(tx)
    if bus.index(rx) != pos + 1:
        return False, 'TM3XREC1 должен идти сразу после TM3XTRA1'
    per = cpu.get('max_modules')
    total = cpu.get('max_modules_with_bus_expansion')
    if per is None or total is None:
        return False, 'Лимиты сегментов TM3XTRA1/TM3XREC1 не подтверждены'
    if max(pos, len(bus) - pos - 2) > per or len(bus) - 2 > total:
        return False, f'До TM3XTRA1 и после TM3XREC1 — не больше {per} модулей в каждой части'
    return True, None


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
        if int(m.get('do') or 0) and (not output or _output_kind(model, vendor) != output):
            continue
        if vendor == 'Schneider Electric' and re.match(r'^TM3D[QM]\d+U', model):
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


CHANNELS = ('di', 'do', 'ai', 'ao')
REQUIRED_EVIDENCE = (
    'channel_mapping', 'electrical', 'connector_and_common_groups', 'bus_and_slot',
    'power', 'timing', 'safety', 'price',
)
REVIEW_NOTE = ('Только расчёт вместимости — не замена. Требуется подтверждение распиновки, электрических '
               'параметров, разъёмов и общих групп, шины и слотов, питания, времени, безопасности и цены.')


def _supported_module(cpu, module):
    if cpu['vendor'] != module['vendor']:
        return False
    if cpu['vendor'] == 'Haiwell':
        prefixes = _haiwell_prefixes(cpu['model'])
        return bool(prefixes and module['model'].startswith(prefixes))
    return (cpu['vendor'] == 'Schneider Electric' and
            cpu['model'].startswith(('TM241', 'TM251', 'TM262')) and module['model'].startswith('TM3'))


def _pick_capacity(cpu_model: str, need: dict, reserve: float, output: str, reserve_channels: dict) -> dict:
    """Internal channel arithmetic, not a compatibility assessment."""
    r = find_controller(cpu_model)
    cpu = r['cpu']
    if not r['ok'] or r['modules'] or len(_split_config(cpu_model)) != 1:
        return {'ok': False, 'cpu': None, 'problems': r['problems'] or ['Укажите только один CPU']}
    import math
    want = {k: max(math.ceil(v * (1 + reserve)), v + reserve_channels.get(k, 0)) for k, v in need.items()}
    own = {k: int(cpu.get(k) or 0) for k in want}
    cpu_output = _output_kind(cpu['model'], cpu['vendor'])
    if output and (cpu_output != output or re.fullmatch(r'TM241C.*\dU', cpu['model'])):
        own['do'] = 0  # No credit for built-in outputs of a different or unconfirmed type.
    left = {k: max(0, want[k] - own[k]) for k in want}
    output = output or cpu_output
    problems = []
    limit = cpu.get('max_modules')
    if limit == 0 and any(left.values()):
        return {'ok': False, 'cpu': cpu['model'], 'vendor': cpu['vendor'], 'need': need, 'reserve': reserve,
                'with_reserve': want, 'cpu_io': own, 'modules': [], 'config': cpu['model'], 'io': own,
                'spare': {k: own[k] - need[k] for k in own}, 'limit': 0,
                'limit_source': cpu.get('limit_source') or '', 'output': output,
                'problems': [f'{cpu["model"]} без модулей расширения, а каналов процессора не хватает: '
                             + ', '.join(f'{k.upper()} {own[k]} из {want[k]}' for k in want if left[k])
                             + ' — нужна серия T/H/N или AT/AH']}
    if (limit is None or (cpu['vendor'] == 'Haiwell' and _haiwell_prefixes(cpu['model']) is None)) and any(left.values()):
        problems.append(f'{cpu["model"]}: какие модули ставятся на эту серию, в каталоге не сказано — уточнить')
    cands = [m for m in module_candidates(cpu, output) if _supported_module(cpu, m)] \
        if any(left.values()) and not problems else []
    # Reject impossible channel counts before allocating the dynamic-programming tables.
    ceiling = max(limit or 0, cpu.get('max_modules_with_bus_expansion') or 0)
    for k in left:
        per_module = max((int(m.get(k) or 0) for m in cands), default=0)
        if left[k] and per_module and left[k] > ceiling * per_module:
            problems.append(f'{k.upper()}: требуемое число каналов превышает предел модулей')
            cands = []
            break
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


def _requirements(need, reserve, reserve_channels):
    import math
    need = {} if need is None else need
    reserve_channels = {} if reserve_channels is None else reserve_channels
    if (not isinstance(need, dict) or not isinstance(reserve_channels, dict) or
            any(k not in CHANNELS or type(v) is not int or v < 0
                for counts in (need, reserve_channels) for k, v in counts.items())):
        raise ValueError('Каналы и обязательный резерв: неотрицательные целые DI/DO/AI/AO')
    if any(v > 2048 for counts in (need, reserve_channels) for v in counts.values()):
        raise ValueError('Число каналов превышает предел расчёта вместимости')
    if isinstance(reserve, bool):
        raise ValueError('Доля резерва должна быть от 0 до 1')
    try:
        reserve = float(reserve)
    except (TypeError, ValueError, OverflowError):
        raise ValueError('Доля резерва должна быть от 0 до 1') from None
    if not math.isfinite(reserve) or not 0 <= reserve <= 1:
        raise ValueError('Доля резерва должна быть от 0 до 1')
    return {k: need.get(k, 0) for k in CHANNELS}, reserve, reserve_channels


def pick_modules(cpu_model: str, need: dict, reserve: float = 0.1, output: str = '', *,
                 reserve_channels: dict | None = None) -> dict:
    """Calculate capacity only. This catalogue cannot approve a BOM or estimate savings."""
    try:
        need, reserve, reserve_channels = _requirements(need, reserve, reserve_channels)
        if output not in ('', 'relay', 'transistor'):
            raise ValueError('Тип выхода не подтверждён (в том числе sink/source)')
    except ValueError as exc:
        result = {'ok': False, 'cpu': None, 'problems': [str(exc)]}
    else:
        result = _pick_capacity(cpu_model, need, reserve, output, reserve_channels)
    capacity_ok = result['ok']
    config = result.pop('config', None)
    if capacity_ok:
        result['candidate_config'] = config
        result['problems'].append(REVIEW_NOTE)
    if result.get('cpu'):
        # The legacy renderer prints this field verbatim. Do not display an
        # actionable BOM there; the SKU string lives in candidate_config only.
        result['config'] = 'Расчёт вместимости (проектная конфигурация не утверждена)'
    result.update(ok=False, capacity_ok=capacity_ok, approved_replacement=None,
                  status='needs_evidence' if capacity_ok else 'blocked',
                  required_evidence=list(REQUIRED_EVIDENCE))
    return result


def compare_config(config: str, need: dict, reserve: float = 0.1, *, reserve_channels: dict | None = None) -> dict:
    """Retain the original BOM; expose only a separate, unapproved capacity candidate."""
    raw = find_controller(config)
    cpu, modules = raw['cpu'], raw['modules']
    result = {
        'given': {'config': config, 'io': raw['io'], 'modules': [m['model'] for m in modules],
                  'unknown': raw['unknown'], 'ambiguous': raw['ambiguous'], 'problems': raw['problems']},
        'proposal': None, 'approved_replacement': None, 'capacity_candidate': None,
        'saved_channels': 0, 'saved_modules': 0, 'status': 'blocked', 'notes': list(raw['problems']),
    }
    if not raw['ok']:
        return result
    notes = result['notes']
    try:
        need, reserve, reserve_channels = _requirements(need, reserve, reserve_channels)
    except ValueError as exc:
        notes.append(str(exc))
        return result
    if any(raw['io'][k] < need[k] for k in CHANNELS):
        notes.append('в названной конфигурации не хватает каналов: ' + ', '.join(
            f'{k.upper()} {raw["io"][k]} из {need[k]}' for k in CHANNELS if raw['io'][k] < need[k]))
        return result
    # Do not drop bus/communication hardware or reinterpret a fallback SKU.
    if (sorted(map(norm, _split_config(config))) != sorted(norm(m['model']) for m in [cpu] + modules) or
            any(not _supported_module(cpu, m) or m.get('kind') not in DIGITAL + ANALOG or
                re.fullmatch(r'TM3(DI8A|DIA8)', m['model']) or re.match(r'TM3D[QM]\d+U', m['model']) for m in modules)):
        notes.append('Не подтверждены точный артикул, серия, назначение или электрический тип исходных модулей.')
        return result
    # A CPU output suffix is not evidence of the expansion modules' output type.
    kinds = {_output_kind(m['model'], m['vendor']) for m in modules if m.get('do')}
    if '' in kinds or len(kinds) > 1:
        notes.append('Не подтверждён единый тип выходов модулей в исходной спецификации.')
        return result
    prop = pick_modules(cpu['model'], need, reserve, next(iter(kinds), ''), reserve_channels=reserve_channels)
    if not prop['capacity_ok']:
        notes.extend(prop['problems'])
        return result
    fewer_channels = sum(raw['io'].values()) - sum(prop['io'].values())
    fewer_modules = len(modules) - len(prop['modules'])
    if fewer_modules < 0 or fewer_channels < 0 or (fewer_channels == 0 and fewer_modules == 0):
        result['status'] = 'no_candidate'
        notes.append('По числу каналов и модулей меньшего варианта не найдено. Исходная спецификация сохранена.')
        return result
    notes.append(REVIEW_NOTE)
    result.update(status='needs_evidence', capacity_candidate=prop,
                  saved_channels=fewer_channels, saved_modules=fewer_modules)
    return result


class MeDeviceError(ValueError):
    pass


# Devices of the ME 2.2 repository that are not TM3 modules on the IO bus (catalog `me_other_devices`): their
# identification is known, but a project is not built with them — why, by the bus they go on.
ME_OTHER_BUS = {
    'TM2': 'модуль TM2: в новых проектах TM2 не используем (правило каталога)',
    'TMC4': 'картридж TMC4: ставится в слот картриджа контроллера, а не на шину TM3',
    'TM4': 'модуль TM4: ставится слева от контроллера, а не на шину TM3',
}


def _me_other(model: str):
    key = norm(model)
    return next((r for r in _load('plc_schneider.json').get('me_other_devices', []) if norm(r['model']) == key), None)


def me_device(model: str) -> dict:
    """Machine Expert 2.2 device identification for a Schneider model: {'type', 'id', 'version'}.

    From the ME 2.2 device repository (catalog `me_device_source`): controllers, TM3 modules and the other devices of
    the repository (`me_other_devices`: TM2, TMC4, TM4). Raises MeDeviceError when the model is unknown or the
    repository has no device for it; when the catalog names the device ME 2.2 has instead (`me_see`), the message
    names it — the engineer decides, it is not put in silently.
    """
    key = norm(model)
    doc = _load('plc_schneider.json')
    for row in doc.get('cpus', []) + doc.get('modules', []):
        if norm(row['model']) == key:
            if not row.get('me_device'):
                see = row.get('me_see')
                if see:
                    alt = me_device(see)
                    raise MeDeviceError(
                        f'{row["model"]}: нет описания устройства в репозитории Machine Expert 2.2; в ME 2.2 есть '
                        f'{see} (type {alt["type"]}, id {alt["id"]}, version {alt["version"]}) — если ставится '
                        f'он, укажите {see}')
                raise MeDeviceError(f'{row["model"]}: нет описания устройства в репозитории Machine Expert 2.2')
            return dict(row['me_device'])
    other = _me_other(model)
    if other:
        return dict(other['me_device'])
    raise MeDeviceError(f'{model}: модели нет в каталоге Schneider')


def me_other_note(model: str):
    """Why a device of the ME 2.2 repository that is not a TM3 module does not go in a project, or None."""
    row = _me_other(model)
    if row is None:
        return None
    d = row['me_device']
    return (f'{row["model"]} — {ME_OTHER_BUS[row["bus"]]}; в репозитории ME 2.2 он есть (type {d["type"]}, '
            f'id {d["id"]}), но в дерево проекта не ставится')


def me_device_tree(controller: str, modules: list) -> dict:
    """Device tree for a Machine Expert 2.2 project: TM241 controller and TM3 modules on its IO bus, in order.

    Returns {'controller': {model, type, id, version}, 'io_bus': [{slot, model, type, id, version}, …]}.
    Checks the limits from the catalog: up to 7 TM3 modules locally, 14 with TM3XTRA1 + TM3XREC1; bus
    modules (TM3XTRA1/TM3XREC1) do not count. Raises MeDeviceError on an unknown model or too many modules;
    every model is checked first, so a TM2 / TMC4 / TM4 device or a model without a device says so itself.
    """
    doc = _load('plc_schneider.json')
    cpu = next((c for c in doc.get('cpus', []) if norm(c['model']) == norm(controller)), None)
    if cpu is None:
        raise MeDeviceError(f'{controller}: контроллера нет в каталоге Schneider')
    known = {norm(x['model']) for x in doc.get('modules', [])}
    rows = []
    for slot, m in enumerate(modules, 1):
        if norm(m) not in known:
            note = me_other_note(m)
            raise MeDeviceError(f'{note} (слот {slot})' if note else f'{m}: это не модуль TM3 из каталога (слот {slot})')
        rows.append(dict(slot=slot, model=norm(m), **me_device(m)))
    bus = [norm(m) for m in modules]
    io = [m for m in bus if m not in ('TM3XTRA1', 'TM3XREC1') and not m.startswith('TM3BC')]
    expanded, problem = _tm3_topology(cpu, bus)
    if problem:
        raise MeDeviceError(f'{cpu["model"]}: {problem}')
    limit = cpu.get('max_modules_with_bus_expansion' if expanded else 'max_modules') or 7
    if len(io) > limit:
        raise MeDeviceError(f'{cpu["model"]}: модулей TM3 {len(io)}, можно не больше {limit}')
    return {'controller': dict(model=cpu['model'], **me_device(cpu['model'])), 'io_bus': rows}
