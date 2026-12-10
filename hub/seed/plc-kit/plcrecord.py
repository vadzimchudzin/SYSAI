"""The record of a clean build, read: is the compilation of a cabinet confirmed for its project file as it lies now.

    plc/Elevator-PLC1.project.build.json
    {"file": "Elevator-PLC1.project", "sha256": "9c1e…", "at": "2026-12-08T14:20:11+03:00", "source": "me_build",
     "verdict": "clean", "errors": 0, "warnings": 3}

The record is a file next to the project file of the cabinet. It is written by the one who saw the build end: the tool
`machine-expert` (me_build, me_create, me_update — source `me_build`) or the window of the agent when the engineer
presses «Скомпилировалось» (source `engineer`). Nothing in plc-kit writes it, and `plc_stage_update` has no argument
that could: the stage «Компиляция» is closed by a record, not by a word.

The record is compared with the bytes of the file (sha256). A file changed after the record is not a compiled one,
whatever `pipeline.json` says.

This guards against closing the stage by a word, not against forgery: an agent with access to the files can write
such a file by hand. The skill forbids that outright.
"""
import hashlib
import json
import os
import re

SUFFIX = '.build.json'
# who wrote the record, as the window and the answers of the tools call it
SOURCES = {'me_build': 'проверил инструмент', 'engineer': 'подтвердил инженер'}
# The project file of a cabinet by the program its controller is made in (the same as FORMATS of lib/apps.js).
FORMATS = {'machine_expert': ('.project',), 'haiwell_happy': ('.gpc',)}
TITLES = {'machine_expert': 'Machine Expert', 'haiwell_happy': 'Haiwell Happy'}
EXAMPLES = {'machine_expert': 'plc/<имя>-{id}.project', 'haiwell_happy': 'hawell/{id}/<имя>.gpc'}
# The file of a cabinet is found by the rule the window already puts the compile cards by (lib/apps.js unitFiles and
# unitsEnvironment; tests/test_plc_build_evidence.py compares): the folders the window does not look into, three
# levels below the project, and the program of a controller by its model when plc_units wrote none.
# `_package` holds a copy of the project file made for the customer (plc_package): it is not the file of a cabinet.
SKIP_DIRS = ('_work', 'materials', '.sysai', '.git', 'node_modules', '_package')
DEPTH = 3
HAIWELL = r'haiwell|hawell|^(T|C|H|AT)\d{2}S'
SCHNEIDER = r'schneider|tm2|tm5|m2\d\d|m5\d\d|machine expert'


class RecordError(ValueError):
    """The project file of the cabinet is not found: there is none, or several fit."""


def sha256_of(path: str) -> str:
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def program_of(unit: dict) -> str:
    """'machine_expert' | 'haiwell_happy' | '' — the program the controller of the cabinet is made in."""
    program = str((unit or {}).get('program') or '')
    if program in FORMATS:
        return program
    controller = str((unit or {}).get('controller') or '')
    if re.search(HAIWELL, controller, re.I):
        return 'haiwell_happy'
    if re.search(SCHNEIDER, controller, re.I):
        return 'machine_expert'
    return ''


def files(project_dir: str) -> list:
    """The project files of controllers in the folder of the project: [(program, 'plc/Line-PLC1.project'), …]."""
    out = []

    def walk(base: str, depth: int) -> None:
        try:
            names = sorted(os.listdir(base))
        except OSError:
            return
        for name in names:
            full = os.path.join(base, name)
            if os.path.isdir(full):
                if depth > 0 and name.lower() not in SKIP_DIRS:
                    walk(full, depth - 1)
                continue
            for program, exts in FORMATS.items():
                if name.lower().endswith(exts):
                    out.append((program, os.path.relpath(full, project_dir).replace(os.sep, '/')))
    walk(project_dir, DEPTH)
    return out


def _token(uid: str):
    """The id of a cabinet as a word of its own in a path: PLC1 does not find PLC10."""
    return re.compile(r'(^|[^A-Za-z0-9])' + re.escape(uid) + r'(?![A-Za-z0-9])', re.I)


_PLC_TOKEN = re.compile(r'(?<![A-Za-z0-9])PLC[0-9]+(?![A-Za-z0-9])', re.I)


def _foreign_id(path, uid, known=()):
    ids = {x.casefold() for x in _PLC_TOKEN.findall(path)}
    ids.update(x.casefold() for x in known if x and _token(x).search(path))
    return bool(ids - {uid.casefold()}) if uid else len(ids) > 1


def unit_file(project_dir: str, facts: dict, unit: str = '') -> str:
    """The project file of the cabinet `unit` (of the project when it has one controller), relative to the project.

    Several cabinets: among the files of the cabinet's program — the one with the id of the cabinet as a word of its
    own in the path (`plc/<имя>-PLC1.project`, `hawell/PLC2/<имя>.gpc`). One cabinet: the file the fact `project_file`
    names, and without the fact the only file of the format. No file or several fitting — RecordError with the list.
    """
    units = [u for u in facts.get('units') or [] if isinstance(u, dict)]
    ids = [str(u.get('id') or '').casefold() for u in units]
    if len(units) > 1 and any(not uid for uid in ids):
        raise RecordError('не указан идентификатор шкафа')
    if len(ids) != len(set(ids)):
        raise RecordError('идентификаторы шкафов повторяются')
    if len(units) > 1:
        u = next((x for x in units if str(x.get('id') or '').lower() == str(unit).lower()), None)
        if u is None:
            raise RecordError(f'в проекте нет шкафа «{unit}»: шкафы — ' + ', '.join(str(x.get('id')) for x in units))
        uid = str(u['id'])
        program = program_of(u)
        if not program:
            raise RecordError(f'у шкафа {uid} не определена среда программы (контроллер «{u.get("controller") or "не назван"}»): '
                              'файл его проекта искать не по чему')
        token = _token(uid)
        found = [rel for p, rel in files(project_dir) if p == program and token.search(rel)]
        exts = ' или '.join(FORMATS[program])
        if not found:
            raise RecordError(f'в папке проекта нет файла проекта шкафа {uid}: это файл {exts} ({TITLES[program]}), в пути '
                              f'которого стоит «{uid}» — например {EXAMPLES[program].format(id=uid)}')
        if len(found) > 1:
            raise RecordError(f'файлов проекта шкафа {uid} несколько: ' + ', '.join(found) + ' — у шкафа один файл проекта')
        if _foreign_id(found[0], uid, ids):
            raise RecordError(f'путь проекта шкафа {uid} указывает также на другой шкаф: {found[0]}')
        return found[0]
    named = str(facts.get('project_file') or '').strip()
    if named:
        full = named if os.path.isabs(named) else os.path.join(project_dir, named)
        expected = program_of(units[0] if units else {'controller': facts.get('controller')})
        allowed = FORMATS[expected] if expected else tuple(x for xs in FORMATS.values() for x in xs)
        root, target = os.path.realpath(project_dir), os.path.realpath(full)
        try:
            inside = os.path.commonpath([root, target]) == root
        except ValueError:
            inside = False
        if not inside or not full.lower().endswith(allowed) or not target.lower().endswith(allowed):
            raise RecordError(f'project_file не соответствует папке или формату проекта контроллера: {named}')
        uid = str(units[0].get('id') or '') if units else ''
        if _foreign_id(named, uid) or _foreign_id(os.path.relpath(target, root), uid):
            raise RecordError(f'project_file указывает на другой шкаф, а не {uid}: {named}')
        if not os.path.isfile(full):
            raise RecordError(f'факт project_file называет «{named}», а такого файла нет')
        rel = os.path.relpath(full, project_dir)
        return named if rel.startswith('..') or os.path.isabs(rel) else rel.replace(os.sep, '/')
    program = program_of(units[0] if units else {'controller': facts.get('controller')})
    found = [rel for p, rel in files(project_dir) if not program or p == program]
    exts = ' или '.join(FORMATS[program]) if program else '.project или .gpc'
    if not found:
        raise RecordError(f'в папке проекта нет файла проекта контроллера ({exts})')
    uid = str(units[0].get('id') or '') if units else ''
    if uid:
        found = [rel for rel in found if not _foreign_id(rel, uid)]
        matched = [rel for rel in found if _token(uid).search(rel)]
        found = matched or found
    if not found or (len(found) == 1 and _foreign_id(found[0], uid)):
        raise RecordError('нет однозначного файла проекта контроллера')
    if len(found) > 1:
        raise RecordError('файлов проекта контроллера несколько: ' + ', '.join(found)
                          + ' — назовите нужный фактом project_file')
    return found[0]


def check(path: str) -> dict:
    """What the record next to the project file `path` says about the file as it lies now.

    {'state': 'fresh' | 'missing' | 'broken' | 'not_clean' | 'other' | 'stale', 'record': the record when it reads}
    fresh — the record is of a clean build of exactly these bytes.
    """
    try:
        with open(path + SUFFIX, encoding='utf-8-sig') as f:
            rec = json.load(f)
    except FileNotFoundError:
        return {'state': 'missing', 'record': None}
    except (OSError, ValueError):
        return {'state': 'broken', 'record': None}
    if not isinstance(rec, dict) or not isinstance(rec.get('sha256'), str) or not re.fullmatch(r'[0-9a-fA-F]{64}', rec['sha256'].strip()) or not isinstance(rec.get('source'), str) or rec.get('source') not in SOURCES:
        return {'state': 'broken', 'record': None}
    if rec.get('verdict') != 'clean':
        return {'state': 'not_clean', 'record': rec}
    if str(rec.get('file') or '').lower() != os.path.basename(path).lower():
        return {'state': 'other', 'record': rec}
    try:
        now = sha256_of(path)
    except OSError:
        return {'state': 'stale', 'record': rec}
    return {'state': 'fresh' if now == rec['sha256'].strip().lower() else 'stale', 'record': rec}


# why a build without a fresh record is not a confirmed one: (said in a refusal, said next to the stage)
REASONS = {
    'missing': ('у файла «{file}» нет записи о чистой сборке ({file}' + SUFFIX + '): её пишет me_build после сборки без '
                'ошибок или окно по кнопке инженера «Скомпилировалось»', 'нет записи о чистой сборке'),
    'broken': ('запись о сборке «{file}' + SUFFIX + '» не читается: соберите проект заново (me_build) или пусть инженер '
               'нажмёт «Скомпилировалось»', 'запись о сборке не читается'),
    'not_clean': ('запись о сборке «{file}' + SUFFIX + '» — не о чистой сборке', 'сборка не была чистой'),
    'other': ('запись «{file}' + SUFFIX + '» сделана для другого файла, а не для «{file}»', 'запись о сборке — другого файла'),
    'stale': ('файл проекта «{file}» изменён после компиляции: запись о сборке сделана для другого содержимого — '
              'скомпилируйте его заново', 'файл проекта изменён после компиляции'),
}


def evidence(project_dir: str, facts: dict, unit: str = '') -> dict:
    """Is the compilation of the cabinet confirmed: {'unit', 'file', 'state', 'fresh', 'reason', 'short'} and, for a
    fresh record, who wrote it and when ('source', 'source_title', 'at'). state `no_file` — the file is not found."""
    out = {'unit': unit, 'file': '', 'state': 'no_file', 'fresh': False, 'reason': '', 'short': 'нет файла проекта'}
    try:
        rel = unit_file(project_dir, facts, unit)
    except RecordError as exc:
        out['reason'] = str(exc)
        return out
    out['file'] = rel
    got = check(rel if os.path.isabs(rel) else os.path.join(project_dir, rel))
    out['state'] = got['state']
    if got['state'] == 'fresh':
        rec = got['record']
        out.update(fresh=True, short='', source=rec['source'], source_title=SOURCES[rec['source']], at=str(rec.get('at') or ''))
        return out
    full, short = REASONS[got['state']]
    out.update(reason=full.format(file=rel), short=short)
    return out


def shown(ev: dict) -> dict:
    """The evidence as a stage carries it in the answer of plc_stage_update."""
    if ev['fresh']:
        return {k: ev[k] for k in ('state', 'file', 'source', 'source_title', 'at')}
    return {'state': ev['state'], 'file': ev['file'], 'reason': ev['reason']}
