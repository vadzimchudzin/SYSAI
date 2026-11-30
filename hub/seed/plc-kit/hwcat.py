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
