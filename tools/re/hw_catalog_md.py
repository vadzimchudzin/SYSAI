"""Статьи базы знаний asutp-kb из каталогов plc-kit: references/panels.md и references/controllers.md.

    python tools/re/hw_catalog_md.py

Каталоги собираются tools/re/weintek_catalog.py, oni_catalog.py, plc_catalog.py; статьи — их читаемый вид, чтобы
агент знал панели и контроллеры по умолчанию, даже не вызывая hw_panel / hw_plc.
"""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CAT = ROOT / 'hub' / 'seed' / 'plc-kit' / 'catalog'
REF = ROOT / 'hub' / 'seed' / 'asutp-kb' / 'references'


def load(n):
    return json.loads((CAT / n).read_text(encoding='utf-8'))


def panels_md():
    w, o = load('panels_weintek.json'), load('panels_oni.json')
    out = ['# Панели оператора: модель → экран', '',
           'Собрано из самих программ и документов производителей (`plc-kit/catalog/panels_*.json`, у каждой строки '
           'источник). Искать по записи из ТЗ — инструмент `hw_panel` (понимает кириллицу-двойник, пробелы, дефисы).',
           '', '**Правило.** Разрешение экранов проекта = разрешение панели из этого каталога. Модели в каталоге нет '
           '(в ТЗ «15к42», опечатка, неизвестная серия) — не угадывать: показать инженеру похожие и спросить, какая '
           'панель. Панель без своего экрана (cMT-SVR, cMT-FHD, шлюзы) — разрешение проекта выбирает инженер из '
           'допустимых.', '',
           f"## Weintek — EasyBuilder Pro {w.get('program_version') or ''}", '',
           'Модели «в новом проекте» — те, что EasyBuilder предлагает при создании; остальные он знает и открывает. '
           '«Также» — модели, которые EasyBuilder ведёт одной строкой: экран (разрешение) тот же, диагональ у '
           'корпуса может быть другой.',
           '', '| Модель | Также | Диагональ | Разрешение | В новом проекте |', '|---|---|---|---|---|']
    for m in w['models']:
        res = m.get('resolution') or (('на выбор: ' + ', '.join(m['resolutions'])) if m.get('resolutions') else
                                      ('без экрана' if m.get('headless') else '— уточнить'))
        inch = f"{m['inch']:g}\"" if m.get('inch') else ''
        out.append(f"| {m['name']} | {', '.join(m.get('aliases') or [])} | {inch} | {res} | "
                   f"{'да' if m.get('new_project') else ''} |")
    out += ['', 'Пустые проекты EasyBuilder под каждое разрешение лежат в папке программы `project\\template_<Ш>x<В>.cmtp` '
            '(`.emtp` — для серий iE/iP/XE): ' + ', '.join(t for t in w.get('templates', []) if t.endswith('.cmtp')),
            '', '## ONI (IEK) — ONI Visual Studio', '',
            '| Артикул | Серия | Диагональ | Разрешение | В продаже | Источник |', '|---|---|---|---|---|---|']
    for m in o['models']:
        inch = f"{m['inch']:g}\"" if m.get('inch') else ''
        out.append(f"| {m['article']} | {m['series']} | {inch} | {m.get('resolution') or '— уточнить'} | "
                   f"{'да' if m.get('on_sale') else ''} | {m['source']} |")
    return '\n'.join(out) + '\n'


def controllers_md():
    h, s = load('plc_haiwell.json'), load('plc_schneider.json')
    out = ['# Контроллеры и модули расширения', '',
           'Каталог `plc-kit/catalog/plc_*.json`; проверить конфигурацию из ТЗ — `hw_plc` («T60S0T + H40DI + '
           '2×H64XDT»): каналы итогом, сколько модулей встаёт, чего нет в каталоге.', '',
           '## Haiwell (Haiwell Happy)', '', *[f'- {r}' for r in h['rules']], '',
           '**Сколько модулей на процессор** (каталог Haiwell, «Max exp.»): C — без модулей; T, H, N — до 7; '
           'AC — до 3; AT, AH — до 15. Для остальных серий (B, D, AB, AN, AL, KT, A8) предела в каталоге нет — '
           'уточнить.', '',
           '| Процессор | DI | DO | AI | AO | Модулей |', '|---|---|---|---|---|---|']
    for c in h['cpus']:
        out.append(f"| {c['model']} | {c['di']} | {c['do']} | {c['ai']} | {c['ao']} | "
                   f"{'—' if c['max_modules'] is None else c['max_modules']} |")
    out += ['', '| Модуль | Вид | DI | DO | AI | AO |', '|---|---|---|---|---|---|']
    for m in h['modules']:
        out.append(f"| {m['model']} | {m['kind']} | {m['di']} | {m['do']} | {m['ai']} | {m['ao']} |")
    out += ['', '## Schneider Electric (Machine Expert): Modicon M2xx + TM3', '', *[f'- {r}' for r in s['rules']], '',
            '| Процессор | DI | DO | Выходы | Ethernet | CANopen | Модулей TM3 |', '|---|---|---|---|---|---|---|']
    for c in s['cpus']:
        out.append(f"| {c['model']} | {c['di']} | {c['do']} | {c['output']} | {'да' if c['ethernet'] else ''} | "
                   f"{'да' if c['canopen'] else ''} | {c['max_modules']} (с TM3XTRA1+TM3XREC1 — "
                   f"{c['max_modules_with_bus_expansion']}) |")
    said = {}
    for c in s['cpus']:
        if c.get('limit_source'):
            said.setdefault(c['family'], c['limit_source'])
    if said:
        out += ['', '**Откуда предел модулей.**', *[f'- {f}: {src}.' for f, src in said.items()]]
    out += ['', '| Модуль TM3 | Вид | DI | DO | AI | AO |', '|---|---|---|---|---|---|']
    for m in s['modules']:
        out.append(f"| {m['model']} | {m['kind']} | {m.get('di') or ''} | {m.get('do') or ''} | {m.get('ai') or ''} |"
                   f" {m.get('ao') or ''} |")
    return '\n'.join(out) + '\n'


if __name__ == '__main__':
    (REF / 'panels.md').write_text(panels_md(), encoding='utf-8')
    (REF / 'controllers.md').write_text(controllers_md(), encoding='utf-8')
    print('ok', REF / 'panels.md', REF / 'controllers.md')
