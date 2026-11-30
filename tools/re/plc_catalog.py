"""Каталог контроллеров и модулей расширения для агентов: Haiwell и Schneider (Modicon M2xx + TM3).

    python tools/re/plc_catalog.py [--haiwell-cat Haiwell_PLC_Catalogue.pdf] [--tm3 TM3.pdf] [--m241 M241.pdf]

Haiwell: модули — из `gpchw.MODULES` (список `Modlue_EN.lst` самой Happy V2.2.13: код, каналы, тип), сколько модулей
ставится на процессор — из каталога Haiwell (haiwell.com/daruanjianen/Haiwell PLC Catalogue.pdf, колонка «Max exp.»).
Schneider: процессоры M241 и их каналы — каталог «Modicon M241» (2022), модули TM3 — каталог «Modicon TM3» (список
артикулов вынимается из PDF), предел — «Local I/O Maximum configuration: 7 … Remote: 14 (7 + 7) с TM3XTRA1/TM3XREC1».
"""
import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'hub' / 'seed' / 'haiwell-happy'))

HAIWELL_KINDS = {1: 'cpu', 2: 'digital', 3: 'analog', 4: 'temperature', 5: 'special', 6: 'communication'}
# «Max exp.» of the catalogue by the first letters of the CPU model
HAIWELL_LIMITS = [
    (r'^C\d', 0, 'C — классический ПЛК без модулей расширения («No expansion module function»), с. 13'),
    (r'^(T|H|N)\d', 7, 'T/H/N — «Expandable to Max. 7 Modules», колонка «Max exp.» = 7, с. 14–15'),
    (r'^AC\d', 3, 'AC — карточный ПЛК, «Exp.» = 3, с. 9'),
    (r'^(AT|AH)\d', 15, 'AT/AH — «Single machine can expand up to 15 modules», «Exp.» = 15, с. 8–9'),
]
HAIWELL_SRC = 'Haiwell PLC Products Catalogue (haiwell.com/daruanjianen/Haiwell PLC Catalogue.pdf)'


def haiwell():
    import gpchw
    cpus, modules = [], []
    for code, row in sorted(gpchw.MODULES.items()):
        name, di, do, ai, ao, desc, kind = row[:7]
        item = {'model': name, 'happy_code': code, 'kind': HAIWELL_KINDS.get(kind, str(kind)),
                'di': di, 'do': do, 'ai': ai, 'ao': ao, 'description': desc}
        if kind == 1:
            for pat, n, why in HAIWELL_LIMITS:
                if re.match(pat, name):
                    item['max_modules'], item['limit_source'] = n, why
                    break
            else:
                item['max_modules'], item['limit_source'] = None, 'нет в каталоге — уточнить'
            cpus.append(item)
        else:
            modules.append(item)
    return {
        'vendor': 'Haiwell', 'program': 'Haiwell Happy',
        'source': 'Modlue_EN.lst HaiwellHappy V2.2.13 (gpchw.MODULES) + ' + HAIWELL_SRC,
        'rules': [
            'Первым в конфигурации идёт процессор, за ним модули по порядку на шине.',
            'Адреса X/Y модулей идут подряд после процессора; AI/AQ — свои регистры (см. hawell_models).',
            'Модули связи не занимают каналов ввода-вывода, но считаются в пределе модулей.',
        ],
        'cpus': cpus, 'modules': modules,
    }


NOT_REFERENCES = {'TM3REC1', 'TM3XHSC', 'TM3XFHSC', 'TM3TI8', 'TM3TI8G'}


def tm3_io(ref):
    """Каналы модуля TM3 по артикулу (правила именования Schneider, сверены с каталогом TM3)."""
    r = ref
    if r in ('TM3XTRA1', 'TM3XREC1', 'TM3REC1'):
        return {'kind': 'bus_expansion'}
    if r.startswith('TM3BC'):
        return {'kind': 'bus_coupler'}
    if r.startswith('TM3SA'):
        return {'kind': 'safety'}
    if r.startswith(('TM3XHSC', 'TM3XFHSC')):
        return {'kind': 'counter', 'channels': 2}
    if r.startswith('TM3XTYS'):
        return {'kind': 'tesys', 'channels': 4}
    m = re.match(r'TM3DIA?(\d+)', r)
    if m:
        return {'kind': 'digital', 'di': int(m.group(1))}
    m = re.match(r'TM3DQ(\d+)', r)
    if m:
        return {'kind': 'digital', 'do': int(m.group(1))}
    m = re.match(r'TM3DM(\d+)', r)
    if m:
        n = int(m.group(1))
        return {'kind': 'digital', 'di': {8: 4, 24: 16}[n], 'do': {8: 4, 24: 8}[n]}
    m = re.match(r'TM3AI(\d+)', r)
    if m:
        return {'kind': 'analog', 'ai': int(m.group(1))}
    m = re.match(r'TM3AQ(\d+)', r)
    if m:
        return {'kind': 'analog', 'ao': int(m.group(1))}
    if r.startswith('TM3AM6'):
        return {'kind': 'analog', 'ai': 4, 'ao': 2}
    if r.startswith('TM3TM3'):
        return {'kind': 'temperature', 'ai': 2, 'ao': 1}
    m = re.match(r'TM3TI(\d+)', r)
    if m:
        return {'kind': 'temperature', 'ai': int(m.group(1))}
    return {'kind': 'other'}


def pdf_text(path):
    import pypdfium2
    pdf = pypdfium2.PdfDocument(path)
    return ' '.join(re.sub(r'\s+', ' ', pdf[i].get_textpage().get_text_range()) for i in range(len(pdf)))


def schneider(tm3_pdf, m241_pdf):
    refs = sorted(set(re.findall(r'\bTM3[A-Z0-9]{3,}\b', pdf_text(tm3_pdf)))) if tm3_pdf else []
    # words of the catalogue that are families or a broken line, not references
    refs = [r for r in refs if r not in NOT_REFERENCES]
    modules = [{'model': r, **tm3_io(r)} for r in refs]
    cpus = []
    if m241_pdf:
        for ref in sorted(set(re.findall(r'\bTM241C(?:E|EC)?(?:24|40)[RTU]\b', pdf_text(m241_pdf)))):
            n = int(re.match(r'TM241C(?:EC|E)?(\d+)', ref).group(1))
            cpus.append({'model': ref, 'family': 'M241', 'di': 14 if n == 24 else 24, 'do': 10 if n == 24 else 16,
                         'output': {'R': 'relay', 'T': 'transistor source', 'U': 'transistor sink'}[ref[-1]],
                         'ethernet': 'CE' in ref, 'canopen': 'CEC' in ref,
                         'max_modules': 7, 'max_modules_with_bus_expansion': 14,
                         'source': 'Modicon M241 catalogue 2022, Selection guide / References'})
    families = [
        {'family': f, 'max_modules': 7, 'max_modules_with_bus_expansion': 14}
        for f in ('M221', 'M221 Book', 'M241', 'M251', 'M262')
    ]
    return {
        'vendor': 'Schneider Electric', 'program': 'EcoStruxure Machine Expert',
        'source': 'Modicon TM3 catalogue (DIA3ED2140109EN) + Modicon M241 catalogue 2022',
        'rules': [
            'Локально на контроллер M221/M241/M251/M262 — до 7 модулей TM3 (каталог TM3: «Local I/O Maximum '
            'configuration: 7»).',
            'С модулями шины TM3XTRA1 (передатчик) + TM3XREC1 (приёмник) — до 14: 7 локально + 7 удалённо.',
            'В зависимости от потребления модулей их может быть меньше 7 (каталог TM3, расчёт тока шины, с. 12) — '
            'итог проверяет Machine Expert при сборке конфигурации.',
            'TM3XTRA1/TM3XREC1 и TM3BC* (каплеры) не считаются модулями ввода-вывода.',
            'На M241 можно и TM2 — с ограничениями (каталог M241), в новых проектах не используем.',
            'Суффикс G — те же каналы, винтовые клеммы с шагом 5,08 (или пружинные); K — разъём HE10.',
        ],
        'families': families, 'cpus': cpus, 'modules': modules,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--tm3')
    ap.add_argument('--m241')
    ap.add_argument('--out', default='hub/seed/plc-kit/catalog')
    a = ap.parse_args()
    # the Schneider catalog is read from both PDFs: with one of them (or none) it would be written half-empty and
    # hw_controller would stop knowing the M241 / TM3 it knew. With none, the Haiwell part is made and the
    # Schneider file is left as it is.
    if bool(a.tm3) != bool(a.m241):
        ap.error('для каталога Schneider нужны оба PDF: --tm3 и --m241')
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    h = haiwell()
    (out / 'plc_haiwell.json').write_text(json.dumps(h, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
    if not a.tm3:
        print(f"Haiwell: {len(h['cpus'])} процессоров, {len(h['modules'])} модулей; Schneider не тронут "
              f"(нет --tm3 и --m241)")
        return
    s = schneider(a.tm3, a.m241)
    (out / 'plc_schneider.json').write_text(json.dumps(s, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
    print(f"Haiwell: {len(h['cpus'])} процессоров, {len(h['modules'])} модулей; "
          f"Schneider: {len(s['cpus'])} процессоров M241, {len(s['modules'])} модулей TM3")


if __name__ == '__main__':
    main()
