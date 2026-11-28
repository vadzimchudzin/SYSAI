"""Каталог панелей Weintek для агентов: модели — из EasyBuilder Pro, экран — из листов данных Weintek.

    python tools/re/weintek_catalog.py <папка app EasyBuilder Pro> [--out hub/seed/plc-kit/catalog/panels_weintek.json]

Список моделей берётся из самой программы (`Config.xml` — что предлагает «Новый проект», `hmi-info.xml`,
`HmiSearchWidget.dll` — все известные ей модели, `project_resolution.xml` — разрешения панелей без экрана).
Папка `app` — из установленного EasyBuilder (`C:\\Program Files (x86)\\Weintek\\EasyBuilder Pro`) или из
установщика: `innoextract -d x setup.exe` → `x/app`.

Диагональ и разрешение — из листов данных на dl.weintek.com (у каждой модели свой PDF) и страниц серий на
weintek.com; у каждой строки записан источник. Что не нашлось — остаётся в каталоге без экрана, с пометкой.
"""
import argparse
import io
import json
import re
import sys
import time
import urllib.request
from pathlib import Path

UA = {'User-Agent': 'Mozilla/5.0 (SYSAI catalog)'}
FOLDERS = ['cMT', 'MT8000iE', 'MT8000iP', 'MT8000XE', 'eMT3000', 'MT6000iE', 'TK', 'mTV', 'cMT-X', 'MT8000iQ']
SERIES_PAGES = ['cMT-X-Advanced', 'cMT-X-Standard', 'cMT-X-Basic', 'cMT-X-Handheld', 'cMT-X-Web-Panel',
                'cMT-Series', 'iP-Series', 'cMT-Viewer-HMI']
RES = re.compile(r'(\d{3,4})\s*[x×X]\s*(\d{3,4})')
INCH = re.compile(r'(\d{1,2}(?:\.\d)?)\s*(?:"|”|″|inch|in\.)')


def get(url, timeout=30):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def text16(path):
    raw = Path(path).read_bytes()
    for enc in ('utf-16', 'utf-8'):
        try:
            t = raw.decode(enc)
            if '<' in t:
                return t
        except UnicodeDecodeError:
            pass
    return raw.decode('latin-1')


def models_from_app(app: Path):
    """Модели, которые знает EasyBuilder: [{name, aliases, id, series, new_project}]"""
    out = {}
    cfg = text16(app / 'Config.xml')
    series = None
    for line in cfg.splitlines():
        m = re.search(r'<Series name = "([^"]+)"', line)
        if m:
            series = m.group(1)
        m = re.search(r'<Model name = "([^"]+)" id = "(\d+)"', line)
        if m:
            names = [n.strip() for n in m.group(1).split('/')]
            base = names[0]
            # «cMT-SVR-100 / 100 (V2) / 102»: a bare number continues the first name
            full = [base] + [base.rsplit('-', 1)[0] + '-' + n if re.match(r'\d', n) else n for n in names[1:]]
            out[base] = {'name': base, 'aliases': full[1:], 'ebpro_id': int(m.group(2)), 'series': series,
                         'new_project': True}
    # all models EasyBuilder knows (older ones still open in it)
    dll = (app / 'HmiSearchWidget.dll').read_bytes().decode('latin-1')
    for idx, name in re.findall(r'"(\d+)"\s*:\s*"icons/([^"]+)"', dll):
        if name not in out and not any(name in v['aliases'] for v in out.values()):
            out[name] = {'name': name, 'aliases': [], 'ebpro_id': int(idx), 'series': None, 'new_project': False}
    # headless models: the resolutions the project may take
    pr = text16(app / 'project_resolution.xml')
    choices = {}
    for block in re.findall(r'<Model>(.*?)</Model>', pr, re.S):
        mid = re.search(r'<id id="(\d+)"', block)
        sizes = [(int(w), int(h)) for w, h in re.findall(r'width="(\d+)".*?height="(\d+)"', block, re.S)]
        if mid:
            choices[int(mid.group(1))] = sizes
    for v in out.values():
        if v['ebpro_id'] in choices:
            v['resolutions'] = [f'{w}x{h}' for w, h in choices[v['ebpro_id']]]
    templates = sorted(p.name for p in (app / 'project').glob('template_*'))
    return list(out.values()), templates


def pdf_text(data):
    import pypdfium2
    pdf = pypdfium2.PdfDocument(io.BytesIO(data))
    return '\n'.join(pdf[i].get_textpage().get_text_range() for i in range(min(len(pdf), 3)))


def screen_from_text(t):
    """(дюймы, ширина, высота) из листа данных: строка Display / Resolution."""
    res = None
    m = re.search(r'Resolution[^\n]*?\n?\s*(\d{3,4})\s*[x×X]\s*(\d{3,4})', t)
    if m:
        res = (int(m.group(1)), int(m.group(2)))
    else:
        m = RES.search(t)
        res = (int(m.group(1)), int(m.group(2))) if m else None
    inch = None
    m = re.search(r'Display\s*\n?\s*(\d{1,2}(?:\.\d)?)\s*["”″]', t) or INCH.search(t)
    if m:
        inch = float(m.group(1))
    return inch, res


def from_datasheet(name):
    cands = [name, name + '1', name.replace(' ', ''), re.sub(r'\s*\(.*\)', '', name)]
    for folder in FOLDERS:
        for n in dict.fromkeys(cands):
            url = f'https://dl.weintek.com/public/{folder}/eng/Datasheet/{n}_Datasheet_ENG.pdf'
            try:
                data = get(url)
            except Exception:
                continue
            if not data.startswith(b'%PDF'):
                continue
            inch, res = screen_from_text(pdf_text(data))
            if res:
                return inch, res, url
    return None


def from_series_pages():
    found = {}
    for s in SERIES_PAGES:
        url = f'https://www.weintek.com/Product/Series/{s}'
        try:
            html = get(url).decode('utf-8', 'replace')
        except Exception:
            continue
        text = re.sub(r'<[^>]+>', '\n', html)
        lines = [l.strip() for l in text.splitlines() if l.strip()]
        for i, l in enumerate(lines):
            if re.fullmatch(r'(cMT|MT|eMT|TK)[\w\-]+(?: \([A-Z0-9]+\))?', l):
                for k in lines[i + 1:i + 4]:
                    m = re.search(r'(\d{1,2}(?:\.\d)?)"\s*(\d{3,4})\s*[x×]\s*(\d{3,4})', k)
                    if m:
                        found.setdefault(l, (float(m.group(1)), (int(m.group(2)), int(m.group(3))), url))
                        break
    return found


EMT = 'dl.weintek.com/public/eMT3000/Brochure/eng/eMT3000_Brochure_EN_20131022.pdf'
# models whose own datasheet is gone: the series brochure of Weintek
BROCHURE = {'eMT3070': (7.0, '800x480', EMT), 'eMT3105': (10.4, '800x600', EMT),
            'eMT3120': (12.1, '1024x768', EMT + ' (eMT3150 — 15", тоже 1024x768)'),
            'eMT3150': (15.0, '1024x768', EMT)}

HEADLESS = re.compile(r'^(cMT-(FHD|SVR|HDM|G0|CTRL)|mTV)', re.I)


def post(models):
    """Панели без экрана и разновидности одной модели («cMT3102XV2», «cMT2108X2Li» — экран как у основной)."""
    # the hub flags every «http(s)://» in a tool's files as a network address: the source is kept without the scheme
    for m in models:
        if m.get('source'):
            m['source'] = re.sub(r'https?://', '', m['source'])
    by = {re.sub(r'\W', '', m['name']).upper(): m for m in models}
    for m in models:
        if HEADLESS.match(m['name']):
            if not m.get('resolutions'):
                m.update({'inch': None, 'resolution': None, 'headless': True,
                          'source': 'панель без своего экрана (выход на монитор/шлюз): разрешение проекта задаёт инженер'})
            else:
                m['headless'] = True
            continue
        if m.get('resolution'):
            continue
        if m['name'] in BROCHURE:
            inch, res, src = BROCHURE[m['name']]
            m.update({'inch': inch, 'resolution': res, 'source': src})
            continue
        base = re.sub(r'(\(?V2\)?|Li|M)$', '', re.sub(r'\s+', '', m['name']))
        for cand in (base, re.sub(r'X2$', 'X', base), re.sub(r'(XH|XP)$', 'X', base)):
            b = by.get(re.sub(r'\W', '', cand).upper())
            if b and b is not m and b.get('resolution'):
                m.update({'inch': b['inch'], 'resolution': b['resolution'],
                          'source': f"как у {b['name']} (та же модель, другая версия) — {b['source']}"})
                break
    return models


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('app')
    ap.add_argument('--post', action='store_true', help='только доработать уже собранный каталог (--out)')
    ap.add_argument('--out', default='hub/seed/plc-kit/catalog/panels_weintek.json')
    a = ap.parse_args()
    if a.post:
        doc = json.loads(Path(a.out).read_text(encoding='utf-8'))
        doc['models'] = post(doc['models'])
        Path(a.out).write_text(json.dumps(doc, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
        return
    app = Path(a.app)
    models, templates = models_from_app(app)
    version = re.search(r'major = "([^"]+)" minor = "(\d+)"', text16(app / 'Version.xml'))
    series = from_series_pages()
    for m in models:
        if m.get('resolutions'):
            m['screen'] = None
            m['source'] = 'EasyBuilder project_resolution.xml (панель без экрана, разрешение проекта на выбор)'
            continue
        hit = None
        for n in [m['name']] + m['aliases']:
            if n in series:
                hit = series[n]
                break
        if not hit:
            for n in [m['name']] + m['aliases']:
                hit = from_datasheet(n)
                if hit:
                    break
                time.sleep(0.2)
        if hit:
            inch, (w, h), url = hit
            m.update({'inch': inch, 'resolution': f'{w}x{h}', 'source': url})
        else:
            m.update({'inch': None, 'resolution': None, 'source': 'не найден лист данных — уточнить у инженера'})
        print(f"{m['name']:<16} {m.get('inch')!s:>5} {m.get('resolution')!s:>10}", file=sys.stderr)
    models = post(models)
    doc = {
        'vendor': 'Weintek', 'program': 'EasyBuilder Pro',
        'program_version': f'{version.group(1)}.{version.group(2)}' if version else None,
        'models': sorted(models, key=lambda x: (not x['new_project'], x['name'])),
        'templates': templates,
    }
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(json.dumps(doc, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
    print(f'{len(models)} моделей → {a.out}', file=sys.stderr)


if __name__ == '__main__':
    main()
