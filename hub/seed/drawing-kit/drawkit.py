"""Reading drawings in PDF without a model: the words of every sheet with their places, the designators of devices
(10M1, 10KM1, 10SQ2 …), the modules of the controller and their channels, the tables of the specification and of the
technological scheme — as compact «cards of sheets» cached by the sha256 of the file.

What it is for: a scheme Э3 of a line is 40–90 sheets A3. Shown to a model as pictures it costs hundreds of thousands
of tokens and small print is misread; its text layer, read here, is a few kilobytes a sheet and exact. The model then
asks «where is 10SQ2», «what stands on the channels of module A1.1», «which mechanisms are on the scheme» and gets
rows with the file, the sheet and the place — and looks at a picture only where the text does not answer.

Only PDF with a text layer (what a CAD exports); a scan has no words — `sheets` says so, and such sheets go to OCR or to
a vision model, cut to the place in question.

Coordinates: points (1/72 inch) from the top left corner of the sheet. `zone` — the column 0–9 of the frame of an A3
sheet (the numbers along its top edge), as people call a place on a scheme."""
import hashlib
import sys
import zipfile
from xml.etree.ElementTree import ParseError
import json
import importlib.util
import os
import re

# Some legacy PLC callers load this file directly without adding its directory
# to sys.path. Resolve the bundled table reader by path in both runtimes.
_tables_spec = importlib.util.spec_from_file_location(
    'sysai_drawing_tables', os.path.join(os.path.dirname(__file__), 'drawtables.py'))
drawtables = importlib.util.module_from_spec(_tables_spec)
_tables_spec.loader.exec_module(drawtables)

MAX_PAGES = 400
CACHE_VERSION = 14
GAP = 0.45  # letters of one word stand closer than this part of their height
# A designator of the scheme: optional number of the mechanism, letters of the kind, a number — 10KM1, 1SF3, QF2, HL1.
# Kinds by GOST 2.710 as the schemes of the customer use them.
KINDS = {
    'M': 'двигатель', 'KM': 'контактор', 'QF': 'автомат', 'SF': 'автомат цепей управления', 'K': 'реле', 'KK': 'тепловое реле',
    'SQ': 'концевой выключатель / датчик положения', 'SR': 'датчик скорости', 'SL': 'датчик уровня', 'SP': 'датчик давления',
    'SK': 'датчик температуры', 'SB': 'кнопка', 'SA': 'переключатель', 'S': 'выключатель', 'HL': 'лампа', 'HA': 'сирена',
    'UZ': 'преобразователь частоты', 'U': 'блок питания / преобразователь', 'YA': 'электромагнит', 'Y': 'клапан',
    'BK': 'датчик температуры', 'BP': 'датчик давления', 'BL': 'датчик уровня', 'BR': 'датчик скорости', 'B': 'датчик',
    'TV': 'трансформатор', 'T': 'трансформатор', 'FU': 'предохранитель', 'F': 'защита', 'R': 'резистор', 'XT': 'клеммник',
    'X': 'клеммник', 'XS': 'розетка', 'XP': 'вилка', 'A': 'устройство', 'PA': 'амперметр', 'PV': 'вольтметр', 'EL': 'освещение',
    'EK': 'нагреватель', 'QS': 'рубильник', 'Q': 'выключатель силовой', 'KT': 'реле времени', 'KV': 'реле напряжения',
}
_DESIGNATOR = re.compile(r'^(\d{0,3})([A-Z]{1,2})(\d{1,3})$')
# what Latin and Cyrillic write alike: a designator typed with a Cyrillic «К» or «М» is the same device
_LOOKALIKE = str.maketrans('АВЕКМНОРСТУХ', 'ABEKMHOPCTYX')
_MODULE = re.compile(r'^(TM\d{3}[A-Z0-9]{2,12}|TM[23][A-Z]{2,4}\d{1,2}[A-Z0-9]{0,6}|TMC\d[A-Z0-9]{2,6}|BMX[A-Z0-9]{4,12})$')
_CHANNEL = re.compile(r'^%?([IQ])(\d{1,2})(?:\.(\d{1,2}))?$')
# controllers that name their channels X… (inputs) and Y… (outputs): Haiwell, Mitsubishi, Delta. Latin letters only —
# a Cyrillic «Х2» is a terminal block
_CHANNEL_XY = re.compile(r'^([XY])(\d{1,3})$')
_WORD = re.compile(r'[0-9A-Za-zА-Яа-яЁё]{2,}')


class DrawError(Exception):
    pass


def fix_text(text: str) -> str:
    """A PDF from some CAD exports keeps Cyrillic as the two bytes of UTF-8 read as one UTF-16 unit («Н», bytes D0 9D,
    comes out as U+D09D «킝»). Such pairs are put back; everything else is left as it is."""
    text = text.replace('\u8496', '№')  # «№» (three bytes of UTF-8) loses its first byte the same way
    if not any('퀀' <= ch <= '폿' for ch in text):
        return text
    out = []
    for ch in text:
        code = ord(ch)
        if 0xD080 <= code <= 0xD3BF and 0x80 <= (code & 0xFF) <= 0xBF:
            try:
                out.append(bytes((code >> 8, code & 0xFF)).decode('utf-8'))
                continue
            except UnicodeDecodeError:
                pass
        out.append(ch)
    return ''.join(out)


def sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for block in iter(lambda: f.read(1 << 20), b''):
            h.update(block)
    return h.hexdigest()


def _pdfium():
    try:
        import pypdfium2
    except ImportError:
        raise DrawError('нет библиотеки pypdfium2: инструмент ставит её сам (requirements.txt) — обновите инструмент '
                        'в Хабе или выполните pip install pypdfium2') from None
    return pypdfium2


def _chars(tp, height: float) -> list:
    """Every visible character of a sheet with its box: [(ch, x, y_top, w, h)]. A CAD draws a text letter by letter, so
    the words are put together here (`_words`), not taken from the runs of the file."""
    out = []
    seen = set()
    spaced = False  # the file itself has a space before this character: a new word even when it stands close
    for i in range(tp.count_chars()):
        ch = fix_text(tp.get_text_range(i, 1))
        if not ch or ch.isspace() or ch in '\ufffe\uffff' or ord(ch[0]) < 32:
            spaced = True
            continue
        left, bottom, right, top = tp.get_charbox(i)
        if right <= left and top <= bottom:
            continue
        # Some CAD exports paint an identical text layer twice. Keep the first
        # glyph, including its original source-space hint, not doubled letters.
        glyph = (ch, left, bottom, right, top)
        if glyph not in seen:
            seen.add(glyph)
            out.append((ch, left, height - top, right - left, top - bottom, height - bottom, spaced, i))
        spaced = False
    return out


def _words(chars: list, cell_cuts=()) -> list:
    """Characters standing on one line next to each other are a word: [{t, x, y, w, h}]."""
    rows = []  # [the middle of the line, its height, its characters]
    prev_by_index = {c[7]: c for c in chars}

    def middle(c):
        # A tiny period in a large A1.2 label sits below a row's center.
        # If PDF source order and the baseline both agree, keep it in that row.
        prev = prev_by_index.get(c[7] - 1)
        if (c[0] == '.' and not c[6] and prev and prev[0][-1].isalnum()
                and abs(c[5] - prev[5]) < 0.3 * prev[4]
                and 0 <= c[1] - prev[1] <= prev[3] + 0.5 * prev[4]):
            return prev[2] + prev[4] / 2
        # A CAD wire dash can be drawn low even though it sits between two
        # consecutive source glyphs in the same ruled cell.
        after = prev_by_index.get(c[7] + 1) if cell_cuts and c[0] in ('-', '–', '−') else None
        if (prev and after and not c[6] and not after[6] and prev[0].isalnum() and after[0].isalnum()
                and prev[1] < c[1] < after[1] and abs(after[2] - prev[2]) < 1
                and prev[2] < c[2] < c[5] <= prev[5] and after[1] - prev[1] < 2 * prev[4]):
            return prev[2] + prev[4] / 2
        return c[2] + c[4] / 2

    for c in sorted(chars, key=lambda c: (middle(c), c[1])):
        mid = middle(c)
        if rows and abs(rows[-1][0] - mid) <= 0.45 * max(rows[-1][1], c[4], 3.0):
            rows[-1][2].append(c)
            rows[-1][1] = max(rows[-1][1], c[4])
            rows[-1][0] += (mid - rows[-1][0]) / len(rows[-1][2])  # the middle of the line follows its letters
        else:
            rows.append([mid, c[4], [c]])
    words = []
    for mid, _, row in rows:
        row.sort(key=lambda c: c[1])
        cur = [row[0]]
        for c in row[1:]:
            last = cur[-1]
            size = max(last[4], c[4], 3.0)
            split = c[6] and 0 < c[7] - last[7] <= 3  # a space of the file between these two
            split = split or any(y0 <= mid <= y1 and last[1] + last[3]/2 < x <= c[1] + c[3]/2
                                 for y0, y1, x in cell_cuts)
            if c[1] - (last[1] + last[3]) <= size * GAP and c[1] >= last[1] - 0.5 and not split:
                cur.append(c)
            else:
                words.append(cur)
                cur = [c]
        words.append(cur)
    out = []
    for w in words:
        x0, x1 = w[0][1], max(c[1] + c[3] for c in w)
        top = min(c[2] for c in w)
        out.append({'t': ''.join(c[0] for c in w), 'x': round(x0, 1), 'y': round(top, 1), 'w': round(x1 - x0, 1),
                    'h': round(max(c[5] for c in w) - top, 1)})
    return out


def read_pages(path: str) -> list:
    """[{page, width, height, words: [{t, x, y, w, h}]}] — every run of text of every sheet with its box (top-left
    origin, points), Cyrillic repaired."""
    pdfium = _pdfium()
    try:
        doc = pdfium.PdfDocument(path)
    except Exception as exc:  # noqa: BLE001 — pdfium raises its own classes
        raise DrawError(f'PDF не читается: {exc}') from None
    pages = []
    try:
        if len(doc) > MAX_PAGES:
            raise DrawError(f'в файле {len(doc)} листов — больше {MAX_PAGES}: разбейте его')
        for n in range(len(doc)):
            page = doc[n]
            try:
                width, height = page.get_size()
                tp = page.get_textpage()
                try:
                    chars = _chars(tp, height)
                    words = _words(chars)
                    parsed = {'page': n + 1, 'width': round(width), 'height': round(height), 'words': words,
                              'rules': drawtables.rules(page, height, words, pdfium.raw)}
                    if cuts := drawtables.cell_cuts(parsed):
                        parsed['table_words'] = _words(chars, cuts)
                        # PDF text order within a ruled comment cell handles CAD
                        # text whose superscripts/descenders split geometry rows.
                        parsed['bounded_captions'] = {}
                        for row in drawtables.wiring_rows(parsed):
                            left, top, right, bottom = row['caption_bounds']
                            key = drawtables.bounds_key(row['caption_bounds'])
                            if key not in parsed['bounded_captions']:
                                value = fix_text(tp.get_text_bounded(left, height-bottom, right, height-top))
                                parsed['bounded_captions'][key] = ' '.join(value.split())
                finally:
                    tp.close()
                pages.append(parsed)
            finally:
                page.close()
    except pdfium.PdfiumError as exc:
        raise DrawError(f'лист {len(pages) + 1} не читается: {exc}') from exc
    finally:
        doc.close()
    return pages


def zone(x: float, width: float) -> int:
    """The column 0–9 of the frame of the sheet the place is in."""
    return max(0, min(9, int(10 * x / width))) if width else 0


def designator(text: str):
    """('10', 'KM', '1', 'контактор') for «10KM1» (Cyrillic look-alikes too); None — not a designator."""
    t = text.strip().upper().translate(_LOOKALIKE)
    m = _DESIGNATOR.match(t)
    if not m:
        return None
    kind = m.group(2)
    if kind not in KINDS:
        return None
    return m.group(1), kind, m.group(3), KINDS[kind]


def _rows(words: list, tolerance: float = 4.0) -> list:
    """Words gathered into lines of text: the same height on the sheet, left to right."""
    rows = []
    for w in sorted(words, key=lambda w: (w['y'], w['x'])):
        if rows and abs(rows[-1][0] - w['y']) <= tolerance:
            rows[-1][1].append(w)
        else:
            rows.append([w['y'], [w]])
    return [sorted(r, key=lambda w: w['x']) for _, r in rows]


def lines_of(page: dict, gap: float = 14.0) -> list:
    """The sheet as lines of text: [{y, x, text}] — words of one line closer than `gap` are one phrase."""
    out = []
    for row in _rows(page['words']):
        phrase = [row[0]]
        for w in row[1:]:
            last = phrase[-1]
            if w['x'] - (last['x'] + last['w']) <= gap:
                phrase.append(w)
            else:
                out.append(phrase)
                phrase = [w]
        out.append(phrase)
    return [{'y': round(p[0]['y']), 'x': round(p[0]['x']), 'w': round(p[-1]['x'] + p[-1]['w'] - p[0]['x']),
             'text': ' '.join(w['t'] for w in p)} for p in out]


def channel_style(pages: list) -> str:
    """'iq' — the channels of the scheme are I… / Q… (Schneider, Siemens); 'xy' — X… / Y… (Haiwell, Mitsubishi, Delta).
    Decided for the whole file: a scheme uses one way, and «Y3» on a Schneider scheme is a terminal of a module."""
    iq = xy = 0
    for page in pages:
        for w in page['words']:
            for piece in re.split(r'[\s,;()]+', w['t']):
                word = piece.strip().upper()
                if _CHANNEL.match(word):
                    iq += 1
                elif _CHANNEL_XY.match(piece.strip()):
                    xy += 1
    return 'xy' if xy >= 10 and iq < xy / 4 else 'iq'


def card(page: dict, style: str = 'iq') -> dict:
    """What a sheet holds: its designators, the modules of the controller, the channels and how much text there is."""
    width = page['width']
    devices, modules, channels = {}, [], []
    cyr = 0
    for w in page['words']:
        t = w['t']
        cyr += sum(1 for ch in t if 'а' <= ch.lower() <= 'я' or ch in 'ёЁ')
        for piece in re.split(r'[\s,;()]+', t):
            word = piece.strip().upper()
            m = _CHANNEL_XY.match(piece.strip()) if style == 'xy' else _CHANNEL.match(word)
            d = None if m else designator(piece)   # «Q3» next to a module is its output, not a switch
            if m:
                channels.append({'name': word.lstrip('%'), 'dir': 'in' if m.group(1) in ('I', 'X') else 'out',
                                 'x': round(w['x']), 'y': round(w['y'])})
            elif d:
                name = word.translate(_LOOKALIKE)
                devices.setdefault(name, {'name': name, 'mechanism': d[0], 'kind': d[1], 'what': d[3], 'x': round(w['x']),
                                          'y': round(w['y']), 'zone': zone(w['x'], width), 'count': 0})['count'] += 1
            elif _MODULE.match(word):
                modules.append({'name': word, 'x': round(w['x']), 'y': round(w['y'])})
    chars = sum(len(w['t']) for w in page['words'])
    return {'page': page['page'], 'size': [page['width'], page['height']], 'words': len(page['words']), 'chars': chars,
            'cyrillic': cyr, 'scan': chars < 40, 'devices': sorted(devices.values(), key=lambda d: (d['x'], d['y'])),
            'modules': modules, 'channels': channels}


# what may stand on a channel: the sensor or contact of an input, the relay, contactor or lamp of an output
_ON_INPUT = {'SQ', 'SR', 'SL', 'SP', 'SK', 'SB', 'SA', 'S', 'B', 'BK', 'BP', 'BL', 'BR', 'K', 'KM', 'KK', 'QF', 'SF', 'UZ', 'KV', 'KT'}
_ON_OUTPUT = {'K', 'KM', 'HL', 'HA', 'Y', 'YA', 'UZ', 'KT'}


def channel_map(page: dict, reach: float = 26.0, style: str = 'iq') -> list:
    """For a sheet with a module of the controller: every channel label with what is drawn in its column — the nearest
    sensor, button or contact (an input) or relay, contactor, lamp (an output) within `reach` points sideways, and the
    caption written in that column. A guess from the geometry: `distance` says how far the device is, the scheme
    itself is the judge."""
    c = card(page, style)
    phrases = [p for p in lines_of(page) if len(re.findall('[А-Яа-яЁё]', p['text'])) >= 3]
    # a sheet with inputs above and outputs below: a caption belongs to the half its channel is in
    ins = sorted(ch['y'] for ch in c['channels'] if ch['dir'] == 'in')
    outs = sorted(ch['y'] for ch in c['channels'] if ch['dir'] == 'out')
    border = (ins[len(ins) // 2] + outs[len(outs) // 2]) / 2 if ins and outs and abs(ins[len(ins) // 2] - outs[len(outs) // 2]) > 60 else None
    out = []
    for ch in c['channels']:
        fits = _ON_INPUT if ch['dir'] == 'in' else _ON_OUTPUT
        best = None
        for d in c['devices']:
            dx = abs(d['x'] - ch['x'])
            if dx > reach or d['kind'] not in fits:
                continue
            if not d['mechanism'] and len(d['kind']) == 1:
                continue  # «Y3», «K2» without the number of a mechanism: a terminal of the module, not a device
            if border is not None and (d['y'] < border) != (ch['y'] < border):
                continue
            score = dx * 4 + abs(d['y'] - ch['y'])
            if best is None or score < best[0]:
                best = (score, d, dx + abs(d['y'] - ch['y']))
        row = {'channel': ch['name'], 'dir': ch['dir'], 'x': ch['x'], 'y': ch['y'], 'zone': zone(ch['x'], page['width'])}
        if best:
            row.update(device=best[1]['name'], what=best[1]['what'], distance=round(best[2]))
        caption = [p for p in phrases if abs(p['x'] + p.get('w', 0) / 2 - ch['x']) <= reach
                   and page['height'] * 0.10 < p['y'] < page['height'] * 0.82
                   and (border is None or (p['y'] < border) == (ch['y'] < border))]
        if caption:
            row['caption'] = ' '.join(p['text'] for p in sorted(caption, key=lambda p: p['y']))[:90]
        out.append(row)
    for row in out:  # the module drawn nearest to the channel (a sheet may hold two)
        # …and of the right kind: an input is not on a module of outputs (TM3DQ…), an output — not on TM3DI…
        wrong = 'DQ' if row['dir'] == 'in' else 'DI'
        fit = [m for m in c['modules'] if wrong not in m['name']] or c['modules']
        near = min(fit, key=lambda m: abs(m['y'] - row['y']) + abs(m['x'] - row['x']) / 4, default=None)
        row['module'] = near['name'] if near else ''
    return out


# ----------------------------------------------------------------------------- the cache of cards
def cache_file(cache_dir: str, digest: str) -> str:
    return os.path.join(cache_dir, f'{digest[:32]}.json')


def load(path: str, cache_dir: str = '') -> dict:
    """{'file', 'sha256', 'pages': [...]} — read once per content of the file; next time from `cache_dir`."""
    if not os.path.isfile(path):
        raise DrawError(f'нет файла: {path}')
    if not path.lower().endswith('.pdf'):
        raise DrawError('нужен PDF: чертёж DWG / DXF сначала сохраните в PDF (или дайте его инструменту cad)')
    digest = sha256(path)
    if cache_dir:
        try:
            with open(cache_file(cache_dir, digest), encoding='utf-8') as f:
                data = json.load(f)
            if data.get('version') == CACHE_VERSION and data.get('sha256') == digest:
                data['file'] = path
                return data
        except (OSError, ValueError):
            pass
    pages = read_pages(path)
    data = {'version': CACHE_VERSION, 'file': path, 'sha256': digest, 'style': channel_style(pages), 'pages': pages}
    if cache_dir:
        try:
            os.makedirs(cache_dir, exist_ok=True)
            tmp = cache_file(cache_dir, digest) + '.tmp'
            with open(tmp, 'w', encoding='utf-8') as f:
                json.dump(data, f, ensure_ascii=False, separators=(',', ':'))
            os.replace(tmp, cache_file(cache_dir, digest))
        except OSError:
            pass  # the cache is a convenience: the answer is the same without it
    return data


def pdfs(folder: str, limit: int = 200) -> list:
    out = []
    for base, dirs, files in os.walk(folder):
        dirs[:] = sorted(d for d in dirs if not d.startswith(('.', '_')))
        for name in sorted(files):
            if name.lower().endswith('.pdf') and not name.startswith(('.', '~$')):
                out.append(os.path.join(base, name))
                if len(out) >= limit:
                    return out
    return out


# ----------------------------------------------------------------------------- questions
def sheets(doc: dict) -> dict:
    """The file sheet by sheet, compact: what kinds of devices each sheet holds and whether it has words at all."""
    rows = []
    for page in doc['pages']:
        c = card(page, doc.get('style', 'iq'))
        kinds = {}
        for d in c['devices']:
            kinds[d['kind']] = kinds.get(d['kind'], 0) + 1
        mech = sorted({d['mechanism'] for d in c['devices'] if d['mechanism']}, key=lambda s: int(s))
        rows.append({'page': c['page'], 'size': c['size'], 'chars': c['chars'], 'scan': c['scan'],
                     'devices': len(c['devices']), 'kinds': dict(sorted(kinds.items(), key=lambda kv: -kv[1])),
                     'mechanisms': mech[:20], 'modules': sorted({m['name'] for m in c['modules']}),
                     'channels': len(c['channels']), 'title': title_of(page)})
    return {'file': doc['file'], 'sha256': doc['sha256'], 'channel_style': doc.get('style', 'iq'), 'pages': len(rows), 'scans': sum(1 for r in rows if r['scan']),
            'sheets': rows}


def title_of(page: dict) -> str:
    """The longest Cyrillic phrases of the title block (the bottom right corner of the frame) — what the sheet is."""
    w, h = page['width'], page['height']
    block = [x for x in lines_of(page) if x['x'] > w * 0.55 and x['y'] > h * 0.82]
    best = sorted((x['text'] for x in block if len(re.findall('[А-Яа-яЁё]', x['text'])) >= 6), key=len, reverse=True)
    return ' / '.join(best[:2])[:160]


def devices(doc: dict, kind: str = '', mechanism: str = '') -> list:
    """Every designator of the file once: where it is drawn (sheets), what it is. `kind` — KM, M, SQ…; `mechanism` —
    the number before the letters («10» of 10KM1)."""
    found = {}
    for page in doc['pages']:
        for d in card(page, doc.get('style', 'iq'))['devices']:
            if kind and d['kind'] != kind.upper():
                continue
            if mechanism and d['mechanism'] != str(mechanism):
                continue
            row = found.setdefault(d['name'], {'name': d['name'], 'mechanism': d['mechanism'], 'kind': d['kind'], 'what': d['what'],
                                               'sheets': [], 'count': 0})
            row['sheets'].append(page['page'])
            row['count'] += d['count']
    return sorted(found.values(), key=lambda r: (int(r['mechanism'] or 0), r['kind'], int(re.sub(r'\D', '', r['name'][-3:]) or 0)))


def mechanisms(doc: dict) -> list:
    """The mechanisms of a scheme by the numbers of their devices, with the kinds of devices each has — the list to
    count the specification against. `drive` — the number has a motor: a number without one is a group of auxiliary
    devices or two labels read as one («14» and «1K8» standing close)."""
    by = {}
    for d in devices(doc):
        if not d['mechanism'] or d['kind'] in ('X', 'XT', 'XS', 'XP'):  # the terminals of a mechanism are not its devices
            continue
        row = by.setdefault(d['mechanism'], {'mechanism': d['mechanism'], 'kinds': {}, 'devices': [], 'sheets': set()})
        row['kinds'][d['kind']] = row['kinds'].get(d['kind'], 0) + 1
        row['devices'].append(d['name'])
        row['sheets'].update(d['sheets'])
    out = []
    for key in sorted(by, key=int):
        row = by[key]
        out.append({'mechanism': key, 'drive': bool(row['kinds'].get('M')),
                    'kinds': row['kinds'], 'devices': row['devices'][:40], 'sheets': sorted(row['sheets'])[:12]})
    return out


def find(doc: dict, query: str, limit: int = 40) -> list:
    """Where the text occurs: [{page, zone, x, y, text, near}] — the phrase it is part of and what is written next to
    it. Case and the Latin / Cyrillic spelling of look-alike letters do not matter."""
    q = query.strip().upper().translate(_LOOKALIKE)
    if not q:
        return []
    out = []
    for page in doc['pages']:
        phrases = lines_of(page)
        for i, ph in enumerate(phrases):
            if q not in ph['text'].upper().translate(_LOOKALIKE):
                continue
            near = [p['text'] for p in phrases if p is not ph and abs(p['y'] - ph['y']) <= 26 and abs(p['x'] - ph['x']) <= 150]
            out.append({'page': page['page'], 'zone': zone(ph['x'], page['width']), 'x': ph['x'], 'y': ph['y'], 'text': ph['text'][:200],
                        'near': [t[:60] for t in near[:8]]})
            if len(out) >= limit:
                return out
    return out


def text(doc: dict, page_no: int, area=None, limit: int = 6000) -> dict:
    """The words of one sheet as lines, top to bottom. `area` — [x0, y0, x1, y1] in points, or a zone 0–9."""
    if not 1 <= page_no <= len(doc['pages']):
        raise DrawError(f"листа {page_no} нет: в файле {len(doc['pages'])}")
    page = doc['pages'][page_no - 1]
    box = None
    if isinstance(area, (int, float)) and not isinstance(area, bool):
        step = page['width'] / 10
        box = (area * step, 0, (area + 1) * step, page['height'])
    elif isinstance(area, (list, tuple)) and len(area) == 4:
        box = tuple(float(v) for v in area)
    rows = {}
    for ph in lines_of(page):
        if box and not (box[0] <= ph['x'] <= box[2] and box[1] <= ph['y'] <= box[3]):
            continue
        rows.setdefault(ph['y'], []).append(ph)
    out, used = [], 0
    for y in sorted(rows):
        line = '  '.join(p['text'] for p in sorted(rows[y], key=lambda p: p['x']))
        if used + len(line) > limit:
            return {'page': page_no, 'size': [page['width'], page['height']], 'lines': out, 'truncated': True,
                    'note': 'лист длиннее лимита: возьмите часть — area: зона 0–9 или [x0, y0, x1, y1]'}
        out.append(line)
        used += len(line) + 1
    return {'page': page_no, 'size': [page['width'], page['height']], 'lines': out, 'truncated': False}


def table(doc: dict, page_no: int) -> list:
    """A sheet that is a table (the specification, the list of equipment of a technological scheme): its lines of text
    cut into cells by the gaps between the words — [[cell, …], …]."""
    if not 1 <= page_no <= len(doc['pages']):
        raise DrawError(f"листа {page_no} нет: в файле {len(doc['pages'])}")
    page = doc['pages'][page_no - 1]
    rows = {}
    for ph in lines_of(page, gap=9.0):
        rows.setdefault(round(ph['y'] / 5), []).append(ph)
    return [[p['text'] for p in sorted(rows[k], key=lambda p: p['x'])] for k in sorted(rows)]


# ----------------------------------------------------------------------------- one pass over the whole project
# Owner 04.12: «ищет 1 тип переменных — прогоняет 60 страниц, потом другой тип — ещё 60, это 50 млн токенов; за раз
# нельзя всё сложить, а потом уточнять?». It can: the schemes of the project are read once here — every sheet, every
# designator, every channel with what stands on it, every model of hardware named on the sheets — and written into the
# project (_work/drawing/scheme.json and a table per file). The agent then answers every question of the
# specification from these files, all kinds of signals at once, and never walks the 60 sheets again.
DIGEST_VERSION = 6
DIGEST_DIR = os.path.join('_work', 'drawing')
DIGEST_FILE = 'scheme.json'
# a model of hardware as the sheets write it: TM241CE40T, TM3DI32K, T60S0T, H40DI, cMT3072XH, ATV320U15N4B …
_PART = re.compile(r'^[A-Z]{1,5}\d[A-Z0-9\-/]{2,16}$')
MAX_PARTS = 300
_CABINET = re.compile(r"\b(?:(CABINET)[ \t\-№:]*(\d+(?:[.-]\d+)*)|"
                      r"(Ш[УКС]|Щ[УС]|ШАУ|ШУН)[ \t\-№:]*(\d{1,2}(?:\.\d)?))\b(?![.-]\d)", re.I)
_LINE = re.compile(r"\b(?:LINE|ЛИНИЯ)[ \t\-№:]*(\d+(?:[.-]\d+)*)\b", re.I)
_SLOT = re.compile(r"\b(?:MODULE|SLOT|МОДУЛЬ|СЛОТ)[ \t\-№:]*(\d+)[ \t:]+([A-Z][A-Z0-9/-]*)\b", re.I)
# A literal Haiwell CPU model can disambiguate sparse X/Y from terminal names.
_HAIWELL = re.compile(r"(?:A[BCHLNT]|[CHNT]|KT)\d{2}[SM][02][RT]", re.I)
_SCHNEIDER = re.compile(r"TM(?:221|241|251|262)[A-Z0-9]+", re.I)


def _labels(page, lines):
    labels = []
    for row in lines:
        if row['x'] <= page['width'] * 0.55 or row['y'] <= page['height'] * 0.82:
            continue
        for kind, pattern in (('cabinet', _CABINET), ('line', _LINE)):
            for match in pattern.finditer(row['text']):
                if kind == 'cabinet':
                    prefix, number = (match[1], match[2]) if match[1] else (match[3], match[4])
                    value = f'{prefix.upper()}-{number}'
                else:
                    value = match[1]
                labels.append(dict(kind=kind, value=value, literal=match[0],
                                   text=row['text'], x=row['x'], y=row['y'], page=page['page']))
    return labels


def _slot_observations(page, lines):
    for row in lines:
        for match in _SLOT.finditer(row['text']):
            slot = int(match[1])
            model = next(_part_tokens(match[2]), None)
            if slot > 0 and model:
                yield dict(slot=slot, model=model, literal=match[0],
                           x=row['x'], y=row['y'], page=page['page'])


def _part_tokens(text):
    for piece in re.split(r'[\s,;()«»"]+', text):
        word = piece.strip(".:").upper().translate(_LOOKALIKE)
        if len(word) >= 5 and _PART.fullmatch(word) and not designator(word):
            yield word



def _parts(doc: dict) -> dict:
    """The words of the file that look like a model of hardware: {model: {'pages': [...], 'count'}} — what the
    controller, its modules, the panel and the drives are, to be resolved against the catalog by plc-kit."""
    found = {}
    for page in doc['pages']:
        for w in page['words']:
            for word in _part_tokens(w['t']):
                row = found.setdefault(word, {'pages': [], 'count': 0, 'locations': []})
                row['count'] += 1
                row['locations'].append({'page': page['page'], 'x': w['x'], 'y': w['y']})
                if page['page'] not in row['pages']:
                    row['pages'].append(page['page'])
    top = sorted(found.items(), key=lambda kv: (-kv[1]['count'], kv[0]))[:MAX_PARTS]
    return dict(sorted(top))


def digest(doc: dict, rel: str = '') -> dict:
    """One pass of provisional sheet, mechanism, channel, and hardware observations."""
    sh = sheets(doc)
    style = doc.get('style', 'iq')
    channels = []
    observations = []
    module_slots = []
    wiring_rows = []
    scope_styles = {}
    contexts = []
    for page in doc['pages']:
        lines = lines_of(page, gap=8)
        labels = _labels(page, lines)
        cabinets = sorted({r['value'] for r in labels if r['kind'] == 'cabinet'})
        line_ids = sorted({r['value'] for r in labels if r['kind'] == 'line'})
        scope = (cabinets[0], tuple(line_ids)) if len(cabinets) == 1 and len(line_ids) <= 1 else None
        anchors = [(style_id, w) for w in page['words']
                   for style_id, pattern in (('xy', _HAIWELL), ('iq', _SCHNEIDER))
                   if pattern.fullmatch(w['t'].strip('():'))]
        if scope:
            scope_styles.setdefault(scope, []).extend((page['page'], style_id, w) for style_id, w in anchors)
        contexts.append((labels, cabinets, line_ids, scope, anchors))
        module_slots.extend(_slot_observations(page, lines))
        module_slots.extend(drawtables.module_slots(page))
        wiring_rows.extend(drawtables.wiring_rows(page))
    fallback = style == 'xy' and not any(c[0] for c in contexts)
    for page, sheet, (labels, cabinets, line_ids, scope, anchors) in zip(doc['pages'], sh['sheets'], contexts):
        # Sparse labels need evidence. Never transfer the convention across an unlabeled sheet,
        # or across a cabinet/line boundary, when the file contains explicit scope labels.
        observed = [(page['page'], style_id, w) for style_id, w in anchors]
        candidates = scope_styles.get(scope, []) if scope else observed
        has_iq = any(_CHANNEL.search(w['t'].strip().upper()) for w in page['words'])
        explicit_styles = {style_id for _, style_id, _ in candidates}
        support = next(iter(candidates), None) if explicit_styles == {'xy'} and not has_iq else None
        if explicit_styles == {'iq'} or len(explicit_styles) > 1:
            page_style = 'iq'
        else:
            page_style = 'xy' if support or (fallback and not has_iq) else channel_style([page])
        if support:
            source_page, _, word = support
            sheet['channel_style_source'] = dict(page=source_page, x=word['x'], y=word['y'], literal=word['t'])
        if labels:
            sheet['title'] = ' / '.join(dict.fromkeys(filter(None, [sheet['title'], *(r['text'] for r in labels)])))
        pcb = card(page, page_style)
        component_refs = []
        for word in page['words']:
            name = word['t'].strip('()').upper().translate(_LOOKALIKE)
            if re.fullmatch(r'A\d{1,3}(?:\.\d{1,3})?', name):
                component_refs.append({'ref': name, 'x': word['x'], 'y': word['y']})
        sheet.update(cabinets=cabinets, lines=line_ids, scope_labels=labels, channel_style=page_style,
                     component_refs=component_refs,
                     channels=len(pcb['channels']), modules=sorted({m['name'] for m in pcb['modules']}))
        for row in channel_map(page, style=page_style):
            channels.append({'page': page['page'], **row})
        for device in pcb['devices']:
            observations.append({'page': page['page'], **device})
    mech = mechanisms(doc)
    return {'file': rel or doc['file'], 'sha256': doc['sha256'], 'kind': 'pdf',
            'title': next((r['title'] for r in sh['sheets'] if r['title']), ''),
            'pages': sh['pages'], 'scans': sh['scans'], 'channel_style': style,
            'sheets': sh['sheets'], 'inventory_status': 'needs_review',
            'devices': observations, 'mechanisms': mech, 'with_drive': sum(1 for m in mech if m['drive']),
            'channels': channels, 'module_slots': module_slots, 'wiring_rows': wiring_rows,
            'mechanism_observations': list(drawtables.mechanism_observations(wiring_rows, doc['sha256'])),
            'with_device': sum(1 for c in channels if c.get('device')),
            'modules': sorted({m for r in sh['sheets'] for m in r['modules']}), 'parts': _parts(doc)}


def _docx_digest(path, rel, digest_of):
    # The two tools live beside one another in the local Hub installation.
    kit = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'doc-kit')
    sys.path.insert(0, kit)
    try:
        import dockit
    except ImportError as exc:
        raise DrawError('для DOCX нужен локальный инструмент doc-kit') from exc
    finally:
        sys.path.remove(kit)
    try:
        blocks, _ = dockit.load(path)
    except (dockit.DocError, OSError, zipfile.BadZipFile, ParseError, RuntimeError, ValueError) as exc:
        raise DrawError(f'DOCX не читается: {exc}') from exc
    references = []
    def collect(text, locator):
        for model in dict.fromkeys(_part_tokens(text)):
            references.append({'model': model, **locator})
    for n, block in enumerate(blocks, 1):
        if block['t'] == 'tbl':
            for row, cells in enumerate(block['rows'], 1):
                for column, cell in enumerate(cells, 1):
                    collect(cell, {'block': n, 'row': row, 'column': column})
        else:
            collect(block.get('text') or '', {'block': n})
    # Prose and BOM mentions alone do not establish installed cabinet hardware.
    return {'file': rel, 'sha256': digest_of, 'kind': 'docx', 'title': '', 'pages': None,
            'scans': None, 'channel_style': '', 'sheets': [], 'mechanisms': [], 'with_drive': 0,
            'channels': [], 'with_device': 0, 'modules': [], 'parts': {}, 'references': references,
            'inventory_status': 'needs_review'}


def _stem(rel: str) -> str:
    """A file name for the tables of one PDF: its path inside materials, the separators made «__»."""
    base = os.path.splitext(rel.replace('\\', '/'))[0]
    return re.sub(r'[^0-9A-Za-zА-Яа-яЁё_.-]+', '_', base.replace('/', '__'))[:120] or 'scheme'


def _tsv(value) -> str:
    return str('' if value is None else value).replace('\t', ' ').replace('\n', ' ')


def write_tables(out_dir: str, item: dict) -> dict:
    """The channels and the mechanisms of one file as tables of one line per row — the form the agent reads once and
    fills the specification from. -> {'channels': path, 'mechanisms': path}"""
    stem = _stem(item['file']) + '-' + hashlib.sha256(item['file'].encode('utf-8')).hexdigest()[:16]
    ch = os.path.join(out_dir, f'{stem}.channels.tsv')
    me = os.path.join(out_dir, f'{stem}.mechanisms.tsv')
    rows = ['лист\tмодуль\tканал\tвход/выход\tустройство\tчто это\tподпись колонки\tdistance\tx\ty']
    for c in sorted(item['channels'], key=lambda c: (c.get('module') or '', c['page'], c['dir'], c['channel'])):
        rows.append('\t'.join(_tsv(c.get(k)) for k in ('page', 'module', 'channel', 'dir', 'device', 'what', 'caption', 'distance', 'x', 'y')))
    _write(ch, '\n'.join(rows) + '\n')
    rows = ['механизм\tпривод\tвиды устройств\tустройства\tлисты']
    for m in item['mechanisms']:
        rows.append('\t'.join([m['mechanism'], 'да' if m['drive'] else 'нет',
                               ', '.join(f'{k}×{v}' for k, v in m['kinds'].items()), ', '.join(m['devices']),
                               ', '.join(str(s) for s in m['sheets'])]))
    _write(me, '\n'.join(rows) + '\n')
    return {'channels': ch, 'mechanisms': me}


def _write(path: str, text: str) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = f'{path}.{os.getpid()}.tmp'
    with open(tmp, 'w', encoding='utf-8', newline='\n') as f:
        f.write(text)
    os.replace(tmp, path)


def _source_paths(project_dir, files):
    paths = []
    if files is not None:
        for filename in files:
            paths.append(os.path.abspath(os.path.join(project_dir, filename)))
    else:
        materials = os.path.join(project_dir, 'materials')
        if os.path.islink(materials):
            raise DrawError('materials не может быть символической ссылкой')
        for folder, dirs, names in os.walk(materials):
            dirs[:] = sorted(d for d in dirs if not d.startswith(('.', '_')))
            for name in sorted(names):
                if not name.startswith(('.', '~$')):
                    paths.append(os.path.join(folder, name))
    return dict.fromkeys(os.path.relpath(p, project_dir).replace(os.sep, '/') for p in paths)


def _snapshot(project_dir, files):
    sources = []
    for rel in _source_paths(project_dir, files):
        path = os.path.join(project_dir, rel)
        try:
            digest_of = None if os.path.islink(path) or not os.path.isfile(path) else sha256(path)
            sources.append({'file': rel, 'sha256': digest_of})
        except OSError:
            sources.append({'file': rel, 'sha256': None})
    return sources


def _saved_digest(project_dir):
    try:
        with open(os.path.join(project_dir, DIGEST_DIR, DIGEST_FILE), encoding='utf-8') as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    if (isinstance(data, dict) and data.get('version') == DIGEST_VERSION
            and isinstance(data.get('files'), list) and isinstance(data.get('sources'), list)):
        return data
    return {}


def read_digest(project_dir: str) -> dict:
    """Return a saved full-project digest only while its source inventory and bytes still match."""
    saved = _saved_digest(project_dir)
    if saved.get('scope') != 'materials':
        return {}
    try:
        return saved if saved['sources'] == _snapshot(project_dir, None) else {}
    except DrawError:
        return {}


def project_digest(project_dir: str, files=None, cache_dir: str = '') -> dict:
    """Read local PDF / DOCX sources, reusing successful extraction only for matching bytes."""
    project_dir = os.path.abspath(project_dir)
    if not os.path.isdir(project_dir):
        raise DrawError(f'нет папки проекта: {project_dir}')
    out_dir = os.path.join(project_dir, DIGEST_DIR)
    cache_dir = cache_dir or os.path.join(out_dir, 'cache')
    sources = _snapshot(project_dir, files)
    before = {x['file']: x for x in _saved_digest(project_dir).get('files', [])}
    result, read, kept, errors = [], [], [], []
    for source in sources:
        rel, digest_of = source['file'], source['sha256']
        path = os.path.join(project_dir, rel)
        old = before.get(rel)
        if old and old.get('sha256') == digest_of:
            item = old
            kept.append(rel)
        else:
            try:
                if digest_of is None:
                    raise DrawError('файл не читается')
                ext = os.path.splitext(rel)[1].lower()
                if ext == '.pdf':
                    item = digest(load(path, cache_dir), rel)
                elif ext == '.docx':
                    item = _docx_digest(path, rel, digest_of)
                else:
                    raise DrawError(f'формат {ext or "(?)"} не поддерживается: нужен PDF или DOCX')
                if item['sha256'] != digest_of or sha256(path) != digest_of:
                    raise DrawError('файл изменился во время чтения, повторите прогон')
            except (DrawError, OSError) as exc:
                errors.append({**source, 'error': str(exc)})
                continue
            read.append(rel)
        if item['kind'] == 'pdf':
            item = {**item, 'tables': {k: os.path.relpath(v, project_dir).replace(os.sep, '/')
                                       for k, v in write_tables(out_dir, item).items()}}
        else:
            item = {**item, 'tables': {}}
        result.append(item)
    data = {'version': DIGEST_VERSION, 'scope': 'materials' if files is None else 'explicit',
            'sources': sources, 'files': result, 'errors': errors}
    _write(os.path.join(out_dir, DIGEST_FILE), json.dumps(data, ensure_ascii=False, separators=(',', ':')))
    return {**data, 'read': read, 'kept': kept}
