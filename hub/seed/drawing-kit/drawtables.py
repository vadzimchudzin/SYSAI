"""Read explicit PLC blocks and ruled I/O schedules, not nearby schematic text.

Coordinates are PDF points from the top left. A row must occupy a printed grid
and a module model must be inside a ruled block with a uniquely printed ref.
"""
import re
from collections import Counter, defaultdict

_REF = re.compile(r'A(\d{1,3})(?:\.(\d{1,3}))?(?:-A(\d{1,3})\.(\d{1,3}))?')
_MODEL = re.compile(r'TM3(?:DI|DQ|AI|AQ|AM|DM)\d+[A-Z0-9]*')
_PIN = re.compile(r'[IQ]\d{1,3}|[AB]\([IQ]\d{1,3}[+-]\)')
HAIWELL_CPU = re.compile(r'(?:A[BCHLNT]|[CHNT]|KT)\d{2}[SM][02][RT]', re.I)
_IQ_CPU = re.compile(r'TM24[01][A-Z0-9]+', re.I)
_HAIWELL_PIN = re.compile(r'(AI|AQ|X|Y)[0-9]{1,3}', re.I | re.ASCII)
_HAIWELL_GROUPS = {'AI': 'ai', 'AQ': 'ao', 'X': 'di', 'Y': 'do'}
_WIRE = re.compile(r'[A-Z0-9]+(?:[-./][A-Z0-9]+)*')
_LATIN = str.maketrans('АВЕКМНОРСТУХ', 'ABEKMHOPCTYX')


def _norm(word):
    return word.upper().translate(_LATIN).replace('−', '-').replace('–', '-')


def _has_pins(words):
    return any(_PIN.fullmatch(_norm(w['t'])) or _HAIWELL_PIN.fullmatch(w['t']) for w in words)


def rules(pdf, height, words, raw):
    if not (_has_pins(words) or any(_MODEL.fullmatch(_norm(w['t'])) for w in words)):
        return []
    result = set()
    for obj in pdf.get_objects(filter=[raw.FPDF_PAGEOBJ_PATH]):
        # Straight strokes in a CAD export are individual two/three-segment paths.
        if raw.FPDFPath_CountSegments(obj.raw) not in (2, 3):
            continue
        left, bottom, right, top = obj.get_bounds()
        xlen, ylen = right - left, top - bottom
        if (xlen >= 25 and ylen <= 4) or (ylen >= 25 and xlen <= 4):
            result.add(tuple(round(v, 2) for v in (left, height - top, right, height - bottom)))
    return sorted(result)


def _strokes(page):
    horizontal, vertical = [], []
    for x0, y0, x1, y1 in page.get('rules', []):
        if x1-x0 > y1-y0:
            horizontal.append((x0, x1, (y0+y1)/2))
        else:
            vertical.append(((x0+x1)/2, y0, y1))
    return horizontal, vertical


def _inside(words, x0, x1, y0, y1):
    return [w for w in words if x0 < w['x'] + w['w']/2 < x1 and y0 < w['y'] + w['h']/2 < y1]


def _cell(words):
    return ' '.join(w['t'] for w in sorted(words, key=lambda w: (round(w['y']/4), w['x'])))


def _boundary_span(horizontal, x0, x1):
    return sorted({y for l, r, y in horizontal if abs(l-x0) < 3 and abs(r-x1) < 3})


def _refs(words):
    return [(w, m) for w in words if (m := _REF.fullmatch(_norm(w['t'])))]


def module_slots(page):
    horizontal, vertical = _strokes(page)
    if not horizontal:
        return
    words = page['words']
    refs = _refs(words)
    for word in words:
        model = _norm(word['t'])
        if not _MODEL.fullmatch(model):
            continue
        x, y = word['x'], word['y'] + word['h']/2
        spans = {(l, r) for l, r, line in horizontal if l < x < x + word['w'] < r and 0 < y-line < 120}
        candidates = {}
        for l, r in spans:
            levels = _boundary_span(horizontal, l, r)
            if len(levels) < 2 or min(levels) >= y or max(levels) <= y:
                continue
            # Match the reference printed over the bounded block, not another label on the page.
            top, bottom = min(levels), max(levels)
            if not all(any(abs(v-b) < 3 and y0 < top+3 and y1 >= y for v, y0, y1 in vertical) for b in (l, r)):
                continue
            named = [(w, m) for w, m in refs if m[2] and l-3 <= w['x'] < r and
                     0 <= top-w['y']-w['h'] < 28]
            if len(named) == 1:
                ref, match = named[0]
                candidates[(ref['x'], ref['y'])] = (ref, match, [l, top, r, bottom])
        if len(candidates) != 1:
            continue
        source, match, box = next(iter(candidates.values()))
        owner = 'A' + match[1]
        start, end = int(match[2]), int(match[4] or match[2])
        if match[3] not in (None, match[1]) or not 0 < start <= end <= 99 or end - start > 32:
            continue
        for number in range(start, end+1):
            yield dict(owner=owner, ref=f'{owner}.{number}', slot=number, model=model,
                       page=page['page'], x=source['x'], y=source['y'],
                       literal=f"{source['t']} {word['t']}", model_x=word['x'], model_y=word['y'],
                       model_literal=word['t'], ref_literal=source['t'], block=box, association='ruled_block')


def _headers(words):
    return ''.join(w['t'].lower() for w in sorted(words, key=lambda w: w['x']))


def _schedule_title(words, refs, l, r, top, header_end):
    # Device labels are printed either above their grid, or next to its top-left
    # corner. A CPU's single shared heading covers its input and output grids.
    named = [(w, m) for w, m in refs if not m[3] and (
        l-3 <= w['x'] < r and 0 <= top-w['y']-w['h'] < 32 or
        m[2] and -3 <= l-w['x']-w['w'] < 18 and top-13 < w['y'] < header_end)]
    if len(named) == 1:
        w, m = named[0]
        models = [v for v in words if l <= v['x'] < r and abs(v['y']-w['y']) <= 6
                  and (HAIWELL_CPU.fullmatch(v['t']) or _IQ_CPU.fullmatch(_norm(v['t'])))]
        return w, m, len(models) == 1 and bool(HAIWELL_CPU.fullmatch(models[0]['t']))
    title_refs = [(w, m) for w, m in refs if top-110 < w['y'] < top-40 and 0 < w['x']]
    if not named and len(title_refs) == 1 and not title_refs[0][1][2]:
        w, m = title_refs[0]
        # Shared CPU heading must be printed above both tables and contain a CPU model.
        if top-110 < w['y'] < top-40 and any(_IQ_CPU.fullmatch(_norm(v['t']))
                                              for v in words if w['y'] <= v['y'] < top-35):
            return w, m, False
    return None


def _schedules(page):
    horizontal, vertical = _strokes(page)
    words = page['words']
    refs = _refs(words)
    if not refs:
        return
    for left, right, top in horizontal:
        if not 125 <= right-left <= page['width']*.93:
            continue
        ends = [y for y in _boundary_span(horizontal, left, right) if 18 <= y-top <= 40]
        if not ends:
            continue
        header_end = min(ends)
        bounds = sorted({x for x, y0, y1 in vertical if left+9 < x < right-9 and
                         y0 <= top+3 and y1 >= header_end-1})
        if len(bounds) < 2:
            continue
        pcol, wcol = bounds[:2]
        pin_header = _headers(_inside(words, left, pcol, top, header_end))
        wire_header = _headers(_inside(words, pcol, wcol, top, header_end))
        if pin_header not in ('пин', 'pin') or wire_header not in ('провод', 'поводр', 'провдо', 'wire'):
            continue
        anchor = _schedule_title(words, refs, left, right, top, header_end)
        if not anchor:
            continue
        # The first divider runs continuously down the schedule; do not read
        # divider-like strokes from another table or drawing on the same page.
        bottoms = [y1 for x, y0, y1 in vertical if x == pcol and y0 <= top+3]
        bottom = max(bottoms)
        for y0, y1 in sorted((y0, y1) for x, y0, y1 in vertical if abs(x-pcol) < .5):
            if y0 <= bottom+1:
                bottom = max(bottom, y1)
        if bottom > header_end+25:
            yield left, right, top, header_end, bottom, bounds, anchor


def cell_cuts(page):
    """Column boundaries used to separate CAD glyphs fused across a gridline."""
    return [(top, bottom, x) for _, _, top, _, bottom, bounds, _ in _schedules(page) for x in bounds]


def bounds_key(bounds):
    return ','.join(f'{x:.3f}' for x in bounds)


def _caption_order(raw, bounded):
    # Do not let bounded extraction introduce adjacent-cell text or replace
    # letters/numbers that were not observed in this cell.
    def glyphs(text):
        return Counter(c for c in text if not c.isspace())
    return bounded if bounded and glyphs(raw) == glyphs(bounded) else raw


def wiring_rows(page):
    horizontal, _ = _strokes(page)
    words = page.get('table_words', page['words'])
    seen = set()
    for left, right, top, header_end, bottom, bounds, anchor in _schedules(page):
        pcol, wcol = bounds[:2]
        ref, match, haiwell = anchor
        owner = 'A' + match[1]
        device = owner + ('.' + match[2] if match[2] else '')
        # Read row boundaries from strokes that cross both the pin and wire cells.
        # Analog schedules may merge the comment cell over two separate pin rows.
        levels = {}
        for l, r, y in horizontal:
            if header_end < y <= bottom+2 and l <= wcol and r >= left:
                levels.setdefault(round(y, 1), []).append((l, r))
        edges = [header_end]
        for y, spans in sorted(levels.items()):
            stop = left+3
            for l, r in sorted(spans):
                if l <= stop:
                    stop = max(stop, r+2)
            if stop >= wcol:
                edges.append(y)
        if len(edges) < 3:
            continue
        cols = [wcol, *bounds[2:], right]
        # The comment may be a merged cell across analog +/- terminals. Trust
        # only the ruled cell edges, not vertical proximity or a shared pin name.
        comment_right = cols[1]
        comment_edges = sorted({header_end, *(y for l, r, y in horizontal
                                if header_end < y <= bottom+2 and l <= wcol+2 and r >= comment_right-2)})
        headers = [_headers(_inside(page['words'], a, b, top, header_end)) for a, b in zip(cols, cols[1:])]
        for y0, y1 in zip(edges, edges[1:]):
            if not 9 <= y1-y0 <= 42:
                continue
            pins = _inside(words, left, pcol, y0, y1)
            wires = _inside(words, pcol, wcol, y0, y1)
            if len(pins) != 1 or len(wires) != 1:
                continue
            pin, wire = pins[0], wires[0]
            channel = _norm(pin['t'])
            xy = _HAIWELL_PIN.fullmatch(pin['t']) if haiwell else None
            if not (xy or (not haiwell and _PIN.fullmatch(channel))) or not _WIRE.fullmatch(_norm(wire['t'])):
                continue
            key = (pin['x'], pin['y'])
            if key in seen:
                continue
            seen.add(key)
            analog = '(' in channel
            group = (_HAIWELL_GROUPS[xy[1].upper()] if xy else
                     ('a' if analog else 'd') + ('i' if 'I' in channel else 'o'))
            cells = [_cell(_inside(words, a, b, y0, y1)) for a, b in zip(cols, cols[1:])]
            caption, caption_bounds = cells[0], [wcol, y0, comment_right, y1]
            if analog:
                merged = [(a, b) for a, b in zip(comment_edges, comment_edges[1:])
                          if a <= y0+0.2 and b >= y1-0.2 and b-a <= 80]
                if len(merged) == 1:
                    a, b = merged[0]
                    caption = _cell(_inside(words, wcol, comment_right, a, b))
                    caption_bounds = [wcol, a, comment_right, b]
            caption = _caption_order(caption, page.get('bounded_captions', {}).get(bounds_key(caption_bounds), ''))
            yield dict(owner=owner, device=device, pin=pin['t'], channel=channel,
                       wire=wire['t'], drawing_wire=wire['t'], group=group,
                       page=page['page'], x=pin['x'], y=pin['y'], wire_x=wire['x'], wire_y=wire['y'],
                       ref_x=ref['x'], ref_y=ref['y'], ref_literal=ref['t'], row=[left, y0, right, y1],
                       literal=' '.join(filter(None, (pin['t'], wire['t'], caption, *cells[1:]))),
                       caption=caption, caption_bounds=caption_bounds, association='printed_table',
                       explicit_reserve=caption.strip().casefold() in ('резерв', 'reserve'),
                       connected_element=next((c for h, c in zip(headers, cells) if h in ('подкл.элемент', 'элементподкл.', 'connectedelement')), ''),
                       sheet_reference=next((c for h, c in zip(headers, cells) if h in ('лист', 'sheet')), ''),
                       cells=cells)


_POSITION = re.compile(r'\(\s*(?:поз\.|pos\.)\s*([^()]*)\)', re.I)
_POSITION_MARK = re.compile(r'\b(?:поз\.|pos\.)', re.I)
_POSITION_ID = re.compile(r'[0-9]{1,9}')
_RESERVE = re.compile(r'\b(?:резерв\w*|reserve\w*|spare)\b', re.I)
_FAMILIES = {
    'conveyor': r'конвейер\w*|conveyors?',
    'elevator': r'нори[яюие]\w*|bucket elevator',
    'gate': r'шибер\w*|slide gate',
    'crusher': r'дробил[к]\w*|crushers?',
    'hopper': r'бункер\w*|hoppers?',
    'silo': r'силос\w*|silos?',
    'scalper': r'скальператор\w*|scalpers?',
}
_ROLES = {
    'emergency_stop': r'аварийн\w*\s*стоп|emergency stop',
    'local_stop': r'местн\w*\s*стоп|local stop',
    'local_start': r'местн\w*\s*пуск|local start',
    'motor_protection': r'защита двигателя|motor protection',
    'drive_fault': r'авария пч|drive fault',
    'mode_selection': r'авт\.\s*/\s*ручн\.?(?!\w)|auto/manual',
    'enable_command': r'включить|enable command',
    'current_measurement': r'ток дробилки|current measurement',
    'drive_reset': r'сброс аварии пч|drive reset',
    'speed_monitor': r'дкс|speed monitor',
    'open_command': r'открыть|open command',
    'close_command': r'закрыть|close command',
    'open_feedback': r'открыт[ао]?|open feedback',
    'close_feedback': r'закрыт[ао]?|closed feedback',
}


def _unique_label(patterns, text):
    matches = [(key, m[0]) for key, pattern in patterns.items()
               if (m := re.search(rf'(?<!\w)(?:{pattern})(?!\w)', text, re.I))]
    return matches[0] if len(matches) == 1 else ('', '')


def mechanism_observations(rows, sha256):
    """A position and a PLC signal are joined only inside a recognized printed row.

    Element refs and sheet/zone links are evidence, not globally unique keys.
    Separate observations are returned for repeated positions on different rows.
    """
    signals = defaultdict(set)
    for row in rows:
        if row.get('association') != 'printed_table':
            continue
        signals[(row['owner'], row['device'], row['channel'])].add((
            _norm(row['wire']), _norm(row['caption']), _norm(row.get('connected_element', ''))))
    for row in rows:
        if row.get('association') != 'printed_table':
            continue
        caption = row['caption']
        if row.get('explicit_reserve') or _RESERVE.search(caption):
            continue
        refs = [match[1].strip() for match in _POSITION.finditer(caption)]
        malformed = len(refs) != len(_POSITION_MARK.findall(caption))
        positions = list(dict.fromkeys(p for p in refs if _POSITION_ID.fullmatch(p)))
        key = (row['owner'], row['device'], row['channel'])
        if len(signals[key]) > 1:
            status = 'conflicting_signal'
        elif malformed or any(not _POSITION_ID.fullmatch(p) for p in refs) or len(positions) > 1:
            status = 'ambiguous_position'
        elif not positions:
            status = 'unidentified_position'
        else:
            status = 'explicit_position'
        # Quotes around a button label are a print convention. Do not reconstruct
        # scrambled text or infer family from a mechanism in a nearby row.
        text = re.sub(r'["«»]', ' ', caption)
        text = ' '.join(text.split())
        family, family_literal = _unique_label(_FAMILIES, text)
        role, role_literal = _unique_label(_ROLES, text)
        variant = ''
        if family == 'elevator':
            if re.search(r'\b(?:z[- ]образн\w*\s+нори\w*|нори\w*\s+z[- ]образн\w*)\b', text, re.I):
                variant = 'z'
            elif re.search(r'\b(?:обычн\w*\s+нори\w*|нори\w*\s+обычн\w*)\b', text, re.I):
                variant = 'ordinary'
        yield dict(position=positions[0] if status == 'explicit_position' else '',
                   position_literals=refs, status=status, owner=row['owner'],
                   device=row['device'], pin=row['pin'], channel=row['channel'], group=row['group'],
                   wire=row['wire'], connected_element=row.get('connected_element', ''),
                   sheet_reference=row.get('sheet_reference', ''), caption=caption,
                   caption_bounds=row.get('caption_bounds'),
                   family=family, family_literal=family_literal, role=role, role_literal=role_literal,
                   variant=variant, page=row['page'], x=row['x'], y=row['y'], row=row['row'],
                   literal=row['literal'], sha256=sha256)
