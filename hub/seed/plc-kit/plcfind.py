"""What the agent has learned about the project from the schemes and from the engineer, kept between passes.

Owner 04.12: «он делает быстрый прогон, узнаёт модель контроллера и все карточки, даёт выбор, запоминает, и потом за
каждый прогон пытается извлечь всё, что можно, кладёт в кэш; если что-то не понятно — обращается и уточняет».

The first pass (drawing-kit `project_digest`) is what a program reads off the PDF. What a model had to work out on
top of it — which device sits on a doubtful channel, how many cabinets one scheme holds, what the engineer answered —
lands here, in `_work/drawing/findings.json`, and is never asked for or read again:
- facts      {key: {value, src, at}}                    — what is known; a key is never silently given another value
- questions  {key: {question, asked_at, answer, answered_at}} — what only the engineer can say; answered once
- checked    {file: [pages]}                            — the sheets already read by hand; not read again

`todo(project_dir, digest)` is the next pass: the doubtful rows of the first pass that no fact covers yet, grouped by
the sheets still to read — the agent reads only those, writes what it found, and the list gets shorter each time.
"""
import json
import os
import time

FILE = os.path.join('_work', 'drawing', 'findings.json')
VERSION = 1
FAR = 60.0           # a caption further than this from its channel (pt) is a guess of the first pass, not a reading
MAX_TODO = 40        # sheets in one answer: the agent works a page of them, the next call gives the rest


class FindError(Exception):
    pass


def path_of(project_dir: str) -> str:
    return os.path.join(project_dir, FILE)


def load(project_dir: str) -> dict:
    try:
        with open(path_of(project_dir), encoding='utf-8') as f:
            data = json.load(f)
    except FileNotFoundError:
        data = {}
    except (OSError, ValueError) as exc:
        raise FindError(f'{FILE} не читается ({exc}): исправьте или удалите файл') from exc
    if not isinstance(data, dict):
        data = {}
    out = {'version': VERSION}
    for k in ('facts', 'questions', 'checked'):
        out[k] = data.get(k) if isinstance(data.get(k), dict) else {}
    return out


def _save(project_dir: str, data: dict) -> None:
    path = path_of(project_dir)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f'{path}.{os.getpid()}.tmp'
    with open(tmp, 'w', encoding='utf-8', newline='\n') as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def _key(x) -> str:
    return str(x or '').strip()


def update(project_dir: str, add=None, ask=None, answer=None, checked=None, replace=False) -> dict:
    """Add to what is known. Nothing is ever dropped: a fact with the same key and another value is a conflict, said
    back and kept as it was, unless `replace` (the engineer corrected it). A question already answered is not asked
    again. -> {'data', 'added', 'same', 'conflicts', 'asked', 'answered', 'checked'}"""
    if not os.path.isdir(project_dir):
        raise FindError(f'нет папки проекта: {project_dir}')
    data = load(project_dir)
    now = time.strftime('%Y-%m-%dT%H:%M:%S')
    rep = {'added': [], 'same': [], 'conflicts': [], 'asked': [], 'answered': [], 'checked': 0}
    for row in add or []:
        if not isinstance(row, dict) or not _key(row.get('key')) or 'value' not in row:
            raise FindError('add — список {key, value, src}: key — что это (channel:<файл>:<модуль>.<канал>, '
                            'cabinets:<файл>, mechanism:<номер>…), value — что найдено, src — где (файл, лист)')
        key, value = _key(row['key']), row['value']
        old = data['facts'].get(key)
        if old is not None and old.get('value') == value:
            rep['same'].append(key)
            continue
        if old is not None and not replace:
            rep['conflicts'].append({'key': key, 'known': old.get('value'), 'known_src': old.get('src', ''),
                                     'new': value, 'new_src': row.get('src', '')})
            continue
        data['facts'][key] = {'value': value, 'src': str(row.get('src') or ''), 'at': now}
        rep['added'].append(key)
    for row in ask or []:
        if not isinstance(row, dict) or not _key(row.get('key')) or not str(row.get('question') or '').strip():
            raise FindError('ask — список {key, question}: вопрос инженеру, ключ — как в add')
        key = _key(row['key'])
        if key in data['facts'] or key in data['questions']:
            continue                       # known, or already asked: never a second card for the same thing
        data['questions'][key] = {'question': str(row['question']).strip(), 'asked_at': now}
        rep['asked'].append(key)
    for row in answer or []:
        if not isinstance(row, dict) or not _key(row.get('key')) or 'answer' not in row:
            raise FindError('answer — список {key, answer}: ответ инженера на вопрос с этим ключом')
        key = _key(row['key'])
        q = data['questions'].setdefault(key, {'question': '', 'asked_at': now})
        q['answer'], q['answered_at'] = row['answer'], now
        data['facts'][key] = {'value': row['answer'], 'src': 'ответ инженера', 'at': now}
        rep['answered'].append(key)
    for row in checked or []:
        if not isinstance(row, dict) or not _key(row.get('file')):
            raise FindError('checked — список {file, pages}: листы, прочитанные вручную')
        pages = data['checked'].setdefault(_key(row['file']), [])
        for p in row.get('pages') or []:
            if isinstance(p, int) and p not in pages:
                pages.append(p)
                rep['checked'] += 1
        pages.sort()
    _save(project_dir, data)
    rep['data'] = data
    return rep


def facts(project_dir: str) -> dict:
    """{key: value} — for the code that builds on what is known (plcunits.from_digest)."""
    try:
        return {k: v.get('value') for k, v in load(project_dir)['facts'].items()}
    except FindError:
        return {}


def open_questions(data: dict) -> list:
    return [{'key': k, 'question': q.get('question', '')} for k, q in data['questions'].items() if 'answer' not in q]


def channel_key(file: str, row: dict) -> str:
    return f"channel:{file}:{row.get('module') or ''}.{row.get('channel') or ''}"


def doubtful(row: dict) -> str:
    """Why the first pass is not sure of a channel ('' when it is)."""
    if not row.get('device'):
        return 'нет устройства'
    d = row.get('distance')
    if isinstance(d, (int, float)) and d > FAR:
        return 'подпись далеко'
    return ''


def todo(project_dir: str, dig: dict) -> dict:
    """The next pass: the doubtful channels of the first pass that no fact covers, on the sheets not read by hand yet.
    -> {'sheets': [{file, page, rows: [{key, module, channel, why}]}], 'rows', 'done', 'questions'}"""
    data = load(project_dir)
    known, checked = data['facts'], data['checked']
    sheets, done, total = {}, 0, 0
    for f in dig.get('files') or []:
        for row in f.get('channels') or []:
            why = doubtful(row)
            if not why:
                continue
            total += 1
            key = channel_key(f['file'], row)
            if key in known or row.get('page') in checked.get(f['file'], []):
                done += 1
                continue
            sheets.setdefault((f['file'], row.get('page')), []).append(
                {'key': key, 'module': row.get('module') or '', 'channel': row.get('channel') or '', 'why': why})
    order = sorted(sheets.items(), key=lambda kv: (-len(kv[1]), kv[0][0], kv[0][1] or 0))
    return {'sheets': [{'file': f, 'page': p, 'rows': rows} for (f, p), rows in order[:MAX_TODO]],
            'sheets_left': len(order), 'rows': total - done, 'done': done, 'doubtful': total,
            'questions': open_questions(data)}


def text(rep: dict) -> str:
    lines = []
    left = rep.get('sheets_left', 0)
    if rep.get('doubtful') is not None:
        lines.append(f"Сомнительных каналов в первом прогоне: {rep['doubtful']}, уже выяснено: {rep['done']}, "
                     f"осталось: {rep['rows']} на {left} лист(ах).")
    for s in rep.get('sheets') or []:
        lines.append(f"  {s['file']} лист {s['page']}: " + ', '.join(f"{r['module']}.{r['channel']} ({r['why']})" for r in s['rows'][:8])
                     + (' …' if len(s['rows']) > 8 else ''))
    if left > len(rep.get('sheets') or []):
        lines.append(f"  … ещё листов: {left - len(rep['sheets'])} — следующий вызов покажет их.")
    for q in rep.get('questions') or []:
        lines.append(f"? [{q['key']}] {q['question']}")
    return '\n'.join(lines)
