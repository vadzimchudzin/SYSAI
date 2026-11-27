"""Каталог панелей ONI (IEK) для агентов: артикул, диагональ, разрешение — из документов производителя.

    python tools/re/oni_catalog.py <системное руководство ONI .pdf> [<страница каталога oni-system.com .html>]
                                   [--out hub/seed/plc-kit/catalog/panels_oni.json]

1. «Сенсорные панели оператора ONI. Системное руководство» (20201215.C1): таблицы «Варианты исполнения» —
   диагональ и разрешение по столбцам, артикулы столбцов — строкой «Артикул» на следующей странице.
2. Каталог oni-system.com («Панели оператора общепромышленные»): у новых моделей разрешение в описании.

Установщик ONI Visual Studio на диске ОПО повреждён (248 МБ из 1,28 ГБ контейнера) — список моделей из самой
программы снять нельзя; документы производителя — источник у каждой строки.
"""
import argparse
import html
import json
import re
from pathlib import Path

RES = re.compile(r'(\d{3,4})\s*[xх×X]\s*(\d{3,4})')


def norm_article(s):
    return s.replace('\ufffe', '').replace('\u00ad', '').replace(' ', '')


def from_manual(path):
    import pypdfium2
    pdf = pypdfium2.PdfDocument(path)
    pages = [pdf[i].get_textpage().get_text_range() for i in range(len(pdf))]
    out = []
    for i, t in enumerate(pages):
        flat = re.sub(r'\s+', ' ', t)
        m = re.search(r'Параметр \\ Артикул ((?:(?:ETG|ETC|ETP|OEM|TD) [\d.]+” ?)+)', flat)
        r = re.search(r'Разрешение экрана ((?:\d{3,4}x\d{3,4} ?)+)', flat)
        d = re.search(r'Диагональ экрана ((?:[\d.]+’’ ?)+)', flat)
        if not (m and r):
            continue
        heads = re.findall(r'(ETG|ETC|ETP|OEM|TD) ([\d.]+)”', m.group(1))
        res = r.group(1).split()
        diag = [float(x.rstrip('’')) for x in d.group(1).split()] if d else [float(h[1]) for h in heads]
        # the articles of these columns: the row «Артикул» on this page or the next
        arts = []
        for t2 in (t, pages[i + 1] if i + 1 < len(pages) else ''):
            a = re.search(r'Артикул\s+((?:[A-Z0-9][A-Z0-9\ufffe\-\s]+?)+)\s*\*', re.sub(r'\ufffe\s*', '-', t2))
            if a and re.search(r'(ETG|ETC|ETP|OEM)-', a.group(1)):
                arts = re.findall(r'(?:ETG|ETC|ETP|OEM|TD)-[A-Z0-9\-\s]+?-\d{3}', a.group(1))
                arts = [re.sub(r'\s+', '', x) for x in arts]
                break
        for k, (series, _) in enumerate(heads):
            out.append({
                'article': arts[k] if k < len(arts) else None, 'series': series,
                'inch': diag[k] if k < len(diag) else None,
                'resolution': res[k] if k < len(res) else None,
                'source': f'ONI «Системное руководство» 20201215.C1, с. {i + 1}',
            })
    return out


def from_site(path):
    s = Path(path).read_text(encoding='utf-8', errors='replace')
    out = []
    for m in re.finditer(r'<p[^>]*>([^<]{20,600})</p>\s*<div class="ProductArticle_wrapper[^"]*">.*?'
                         r'btn-text[^>]*>([A-Z0-9\-]+)</span>', s, re.S):
        desc, art = html.unescape(m.group(1)), m.group(2)
        r = RES.search(desc)
        d = re.search(r'(\d{1,2}(?:[.,]\d)?)\s*["”]', desc)
        out.append({'article': art, 'series': art.split('-')[0], 'description': desc.strip(),
                    'inch': float(d.group(1).replace(',', '.')) if d else None,
                    'resolution': f'{r.group(1)}x{r.group(2)}' if r else None,
                    'source': 'oni-system.com, каталог «Панели оператора общепромышленные»'})
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('manual')
    ap.add_argument('site', nargs='?')
    ap.add_argument('--out', default='hub/seed/plc-kit/catalog/panels_oni.json')
    a = ap.parse_args()
    rows = {r['article'] or f"?{i}": r for i, r in enumerate(from_manual(a.manual))}
    if a.site:
        for r in from_site(a.site):
            old = rows.get(r['article'])
            if old:
                old['description'] = r['description']
                old['on_sale'] = True
                if not old.get('resolution'):
                    old['resolution'], old['source'] = r['resolution'], r['source']
            else:
                r['on_sale'] = True
                rows[r['article']] = r
    models = sorted(rows.values(), key=lambda r: (r['series'], r.get('inch') or 0, r['article'] or ''))
    doc = {'vendor': 'ONI (IEK)', 'program': 'ONI Visual Studio', 'models': models}
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(json.dumps(doc, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
    for r in models:
        print(f"{r['article']!s:<24} {r.get('inch')!s:>5} {r.get('resolution')!s:>10}")
    print(len(models), '→', a.out)


if __name__ == '__main__':
    main()
