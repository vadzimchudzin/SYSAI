"""Reference programs: the finished projects of the company taken apart into numbered examples the agent copies.

A reference project is a finished program of a past object — Machine Expert `.project` (ST, LD, CFC) or Haiwell
Happy `.gpc` (LD, read as its instruction list). Every program, block and function of it becomes an example with an
id the engineer can say aloud:

    630-01-LD        the project: the number of the object (ЕФБШ-630.01 → 630-01) and the language most of it is in
    630-01-LD.05     its fifth example (the order of the project tree), e.g. the block of a noria

Each example carries its language (a ST block in an LD project stays ST), its kind, what mechanism it is
(`tags`: noria, conveyor, fan …, by its name) and what it touches (`mentions`, by its text), and its text: ST as written, LD as rungs
(`cond -> coil`, a block call `FB(pin := …, pin => out)`), a Haiwell block as its instructions with the names of
the addresses. The text is for reading and copying the manner, it is not written back into a project.

The projects of customers never go into the repository: they sit on the engineer's PC (SYSAI\\references, or the
folders given), and the library is built next to them (SYSAI\\references\\_library).
"""
import collections
import json
import os
import re

import plcproj

LIBRARY = '_library'
INDEX = 'library.json'
EXT_ME = ('.project', '.projectarchive')
EXT_HW = ('.gpc',)
MAX_TEXT = 60_000

# what a block is about: its name, comments and the first lines of its text are matched against these
TAGS = [
    ('noria', r'nori|нори|elevat'),
    ('conveyor', r'conv|конвей|транспорт|transport|tsc|кцс|ксп|ksp|скребк'),
    ('screw', r'shnek|шнек|screw'),
    ('fan', r'fan|вентил|asp|аспира'),
    ('sluice', r'shluz|sluise|шлюз|затвор'),
    ('gate', r'flap|shib|shb\b|шибер|задвиж|zasl|заслон|клапан|valve|switch|перекид|клин|three_switch|gate'),
    ('separator', r'separ|сепарат|scalper|скальпер|trier|триер|тор\b|top-'),
    ('level', r'level|уров|dvu|ду\b|\bdu\b|silos|силос|бункер'),
    ('dryer', r'burner|горел|сушил|dryer'),
    ('dosing', r'dos|дозат|weight|вес|scale'),
    ('mixer', r'smesit|смесит|mixer|drobil|дробил'),
    ('vfd', r'pch|пч\b|частот|vfd|atv'),
    ('modes', r'mode|режим|cycle|цикл|machine|main'),
    ('route', r'route|маршрут|flow|поток|two_flow'),
    ('alarm', r'alarm|авар|err|muz'),
    ('motohours', r'motohour|моточас|mth'),
    ('io', r'bind|in_out|input|output|вход|выход|io\b|опрос|modbus'),
    ('hmi', r'scada|скада|hmi|панел'),
]
_TAGS = [(t, re.compile(rx, re.I)) for t, rx in TAGS]
# what a block does around the mechanisms, not a kind of mechanism: no block of a style is looked for by these
NOT_A_MECHANISM = frozenset(('modes', 'route', 'alarm', 'motohours', 'io', 'hmi'))
_NUMBER = re.compile(r'(?:ЕФБШ|EFBSH)[\s_-]*(\d{3,4})[.\-_ ](\d{2})', re.I)


class RefsError(Exception):
    pass


class NoLibrary(RefsError):
    """The library was never built on this PC, or nobody said where it lies. That is «no examples here», and the
    places that offer styles take it for an empty list; a library that is there and does not read is a RefsError of
    its own, with the name of the file, and is never taken for an empty one."""


# ----------------------------------------------------------------------------------------------------- where
def home() -> str:
    import plctpl
    return plctpl.sysai_home()


def sources_default() -> list:
    out = [x for x in os.environ.get('SYSAI_REFERENCES', '').split(os.pathsep) if x]
    if home():
        out += [os.path.join(home(), 'references'), os.path.join(home(), 'templates', 'me')]
    return out


def library_dir(path: str = '') -> str:
    if path:
        return path
    srcs = sources_default()
    if not srcs:
        raise NoLibrary('не знаю, где библиотека: назовите library_dir или задайте SYSAI_HOME')
    return os.path.join(srcs[0], LIBRARY)


def number_of(path: str) -> str:
    """The number of the object from the path: «ЕФБШ-630.01-ЛПЗС-Родина» -> «630-01»; '' when it has none."""
    m = _NUMBER.search(str(path).replace('\\', '/'))
    return f'{m.group(1)}-{m.group(2)}' if m else ''


def title_of(path: str) -> str:
    """The name of the object people say: the folder «ЕФБШ-630.01-ЛПЗС-Родина» -> «ЛПЗС-Родина»; else the file name."""
    parts = str(path).replace('\\', '/').split('/')
    for d in reversed(parts[:-1]):
        m = _NUMBER.search(d)
        if m:
            rest = d[m.end():].strip(' -_.')
            if rest:
                return rest
    return os.path.splitext(parts[-1])[0]


def tags_of(*texts) -> list:
    blob = ' '.join(str(t or '') for t in texts)[:4000]
    return [t for t, rx in _TAGS if rx.search(blob)]


# ----------------------------------------------------------------------------------------------------- LD as text
def _v(t, br=None) -> str:
    """One node of the meld tree -> text. Nothing is refused: what the text cannot say is marked, not dropped.
    `br` — {VarId: text} of the branches the network defines: a coil hanging on a branch reads its condition."""
    br = br if br is not None else {}
    if t is None:
        return ''
    if not isinstance(t, tuple):
        return str(t)
    k = t[0]
    if k == 'var':
        return t[1]
    if k == 'not':
        return f'NOT {t[1]}'
    if k == 'const':
        return 'TRUE' if t[1] else 'FALSE'
    if k == 'edge':
        import meld
        bits = t[2]
        kind = 'R_EDGE' if bits & meld.RISING else 'F_EDGE'
        s = f'{kind}({t[1]})'
        return f'NOT {s}' if bits & meld.NEG else s
    if k == 'rail':
        return br.get(t[1], '')
    if k in ('and', 'or'):
        joiner = ' AND ' if k == 'and' else ' OR '
        parts = []
        for x in t[1]:
            s = _v(x, br)
            if not s:
                continue
            parts.append(f'({s})' if isinstance(x, tuple) and x[0] in ('and', 'or') and x[0] != k else s)
        return joiner.join(parts)
    if k == 'box':
        return _box(t[1], br)
    return '(* элемент схемы *)'


def _box(s: dict, br) -> str:
    args = []
    pins = s.get('pins') or ()
    for i, x in enumerate(s.get('inputs') or ()):
        body = _v(x, br)
        if not body:
            continue
        pin = pins[i] if i < len(pins) else ''
        args.append(f'{pin} := {body}' if pin else body)
    named, plain = [], []
    out_pins = s.get('out_pins') or ()
    for i, o in enumerate(s.get('outputs') or ()):
        if not o:
            continue
        pin = out_pins[i] if i < len(out_pins) else ''
        (named if pin else plain).append(f'{pin} => {o}' if pin else o)
    call = f"{s.get('instance') or s.get('type') or '?'}({', '.join(args + named)})"
    return f"{', '.join(plain)} := {call}" if plain else call


def ld_text(body) -> str:
    """An LD body of a .project -> rungs as text: `(* comment *)`, `cond -> coil` and block calls."""
    import meld
    lines = []
    nets = body.get('NetworkList') if body is not None else None
    for net in (nets if nets is not None else []):
        try:
            items = [x for x in (net.get('NetworkItems') or []) if not getattr(x, 'is_null', True)]
        except TypeError:
            items = []
        comment = ' '.join(str(net.get('Comment') or '').split())
        if comment:
            lines.append(f'(* {comment} *)')
        off = '(* отключена *) ' if net.get('OutCommented') else ''
        br = {}
        for it in items:          # a branch of the network: the coils after it hang on its condition
            if it.type_guid == meld.T_BRANCH:
                br[it.get('VarId')] = _v(meld._tree(it.get('Input')), br)
        wrote = False
        for it in items:
            if it.type_guid == meld.T_ASSIGN:
                ops = []
                try:
                    ops = [x for x in it.get('OutputItems')['OutputItems'] if not getattr(x, 'is_null', True)]
                except Exception:
                    pass
                coils = []
                for o in ops:
                    # set / reset / negation sit on the assignment or on the coil itself (Родина keeps them there)
                    bits = meld._bits(it) | meld._bits(o)
                    prefix = ''
                    if bits & meld.JUMP:
                        prefix = '(JMP) '
                    elif bits & meld.RETURN:
                        prefix = '(RET) '
                    elif bits & meld.SET:
                        prefix = '(R) ' if bits & meld.NEG else '(S) '
                    elif bits & meld.NEG:
                        prefix = '(N) '
                    name = meld._operand_text(o)
                    if name or prefix:
                        coils.append((prefix + name).strip())
                coils = ', '.join(coils)
                rv = it.get('RValue')
                tree = meld._tree(rv)
                cond = _v(tree, br)
                lines.append(f'{off}{cond} -> {coils}' if cond else f'{off}-> {coils}')
                wrote = True
            elif it.type_guid == meld.T_BOX:
                lines.append(off + _v(meld._tree(it), br))
                wrote = True
        if not wrote and not comment:
            lines.append('->')
    return '\n'.join(lines)


# ----------------------------------------------------------------------------------------------------- readers
def read_me(path: str) -> dict:
    """A Machine Expert project -> {name, controller, examples: [...]}, in the order of its tree."""
    import meld
    p = plcproj.open_project(path)
    folders = {}
    examples = []
    for n in p.objects():
        if n.kind != 'pou':
            continue
        decl, body, lang = p.text(n)
        o = p.object(n)
        impl = o.get('Implementation')
        language = 'ST' if lang == 'st' else ('LD' if lang == meld.T_LD else
                                              {'32d3375e-c010-41e2-9e43-b2fbf4f2b374': 'CFC'}.get(lang, 'FBD'))
        if language == 'ST':
            text = body or ''
        elif language == 'LD':
            try:
                text = ld_text(impl)
            except Exception as exc:  # a body this reader does not know: the names it uses still say what it does
                text = f'(* лестница не прочитана: {exc} *)\n' + ', '.join(p.names_in_drawing(n))
        else:
            text = f'(* {language}: рисунок, текстом не читается; что в нём: *)\n' + ', '.join(p.names_in_drawing(n))
        import plcst
        kind = plcst.parse_declaration(decl or '').get('kind') or 'program'
        folders[n.name] = plcproj._folder_path(p, n)
        examples.append({'name': n.name, 'kind': kind, 'language': language, 'folder': folders[n.name] or '',
                         'declaration': (decl or '').strip(), 'text': text})
    try:   # the model of the controller («TM241CE40T/U»), not the name the engineer gave the device
        import plctpl
        model = plctpl.describe(path)['controller']
    except Exception:
        model = ''
    c = p.controller()
    return {'controller': model or (c.name if c else ''), 'examples': examples}


def _haiwell():
    import importlib.util
    here = os.path.dirname(os.path.abspath(__file__))
    kit = os.path.join(os.path.dirname(here), 'haiwell-happy')
    import sys
    if kit not in sys.path:
        sys.path.append(kit)   # gpcprog imports its own siblings (gpcops, gpc)
    spec = importlib.util.spec_from_file_location('gpcprog_for_refs', os.path.join(kit, 'gpcprog.py'))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def read_haiwell(path: str) -> dict:
    """A Haiwell Happy project -> blocks as instructions, an address followed by its name (`// Нория 4 пуск`)."""
    g = _haiwell().read(path)
    names = g.get('comments') or {}
    addr = re.compile(r'\b([XYMVTCS][M]?\d+)\b')
    examples = []
    for b in g.get('blocks') or []:
        lines = []
        for i, net in enumerate(b.get('networks') or [], 1):
            lines.append(f'// сеть {i}')
            for ins in net:
                used = [a for a in addr.findall(ins) if names.get(a)]
                note = '; '.join(f'{a} {names[a]}' for a in dict.fromkeys(used))
                lines.append(ins + (f'    // {note}' if note and '//' not in ins else ''))
        examples.append({'name': b.get('name') or '?', 'kind': b.get('kind') or 'main', 'language': 'LD',
                         'folder': '', 'declaration': '', 'text': '\n'.join(lines)})
    mods = g.get('modules') or []
    return {'controller': (mods[0].get('name') if mods and isinstance(mods[0], dict) else '') or '',
            'examples': examples}


# ----------------------------------------------------------------------------------------------------- library
def _files(sources) -> list:
    out = []
    for s in sources:
        if os.path.isfile(s):
            out.append(s)
            continue
        for root, dirs, files in os.walk(s):
            dirs[:] = [d for d in dirs if d != LIBRARY and not d.startswith('.')]
            for f in sorted(files):
                if f.lower().endswith(EXT_ME + EXT_HW):
                    out.append(os.path.join(root, f))
    return out


def _slug(text: str) -> str:
    return re.sub(r'[^\w.-]+', '_', str(text), flags=re.UNICODE).strip('_')[:60] or 'x'


def build(sources=None, library: str = '', numbers=None) -> dict:
    """Take every reference project of `sources` (files or folders) apart into the library.
    `numbers` — {file name or project name: «630-01»} for projects whose path has no object number.
    -> {library, projects: [{id, file, language, examples, tags}], skipped: [...]}"""
    numbers = {str(k).lower(): str(v) for k, v in (numbers or {}).items()}
    sources = list(sources or sources_default())
    if not sources:
        raise RefsError('нет папок с проектами: положите их в SYSAI\\references или назовите sources')
    lib = library_dir(library)
    os.makedirs(lib, exist_ok=True)
    seen, projects, skipped, used_ids = set(), [], [], set()
    for f in _files(sources):
        key = (os.path.basename(f).lower(), os.path.getsize(f))
        if key in seen:
            skipped.append({'file': f, 'why': 'тот же проект уже взят'})
            continue
        seen.add(key)
        try:
            got = read_haiwell(f) if f.lower().endswith(EXT_HW) else read_me(f)
        except Exception as exc:   # one broken project does not stop the others
            skipped.append({'file': f, 'why': str(exc)[:300]})
            continue
        if not got['examples']:
            skipped.append({'file': f, 'why': 'в проекте нет программ'})
            continue
        base = os.path.splitext(os.path.basename(f))[0]
        num = numbers.get(os.path.basename(f).lower()) or numbers.get(base.lower()) or number_of(f) or _slug(base)
        langs = collections.Counter(e['language'] for e in got['examples'] if e['language'] in ('LD', 'ST'))
        language = langs.most_common(1)[0][0] if langs else 'LD'
        pid = f'{num}-{language}'
        n = 2
        while pid in used_ids:
            pid = f'{num}-{language}-{n}'
            n += 1
        used_ids.add(pid)
        folder = os.path.join(lib, pid)
        os.makedirs(folder, exist_ok=True)
        for old in os.listdir(folder):
            if old.endswith('.txt'):
                os.remove(os.path.join(folder, old))
        rows = []
        for i, e in enumerate(got['examples'], 1):
            eid = f'{pid}.{i:02d}'
            tags = tags_of(e['name'], e['folder'])                 # what the block is: by its name
            mentions = [t for t in tags_of(e['text'][:3000]) if t not in tags]   # what it touches: by its text
            text = e['text'][:MAX_TEXT]
            fn = f'{i:02d}_{_slug(e["name"])}.txt'
            with open(os.path.join(folder, fn), 'w', encoding='utf-8', newline='\n') as fh:
                fh.write(f'(* {eid} · {e["name"]} · {e["kind"]} · {e["language"]} · {base} *)\n')
                if e['declaration']:
                    fh.write(e['declaration'] + '\n')
                fh.write(text + '\n')
            rows.append({'id': eid, 'name': e['name'], 'kind': e['kind'], 'language': e['language'],
                         'folder': e['folder'], 'tags': tags, 'mentions': mentions, 'lines': text.count('\n') + 1, 'file': f'{pid}/{fn}'})
        projects.append({'id': pid, 'number': num, 'name': title_of(f), 'file': f, 'controller': got['controller'],
                         'program': 'haiwell_happy' if f.lower().endswith(EXT_HW) else 'machine_expert',
                         'language': language, 'languages': dict(langs), 'examples': rows,
                         'numbered': bool(numbers.get(os.path.basename(f).lower()) or numbers.get(base.lower())
                                          or number_of(f))})
    index = {'mark': 'sysai-refs', 'projects': projects, 'skipped': skipped}
    with open(os.path.join(lib, INDEX), 'w', encoding='utf-8', newline='\n') as fh:
        json.dump(index, fh, ensure_ascii=False, indent=1)
        fh.write('\n')
    return {'library': lib, **index}


def load(library: str = '') -> dict:
    lib = library_dir(library)
    path = os.path.join(lib, INDEX)
    if not os.path.isfile(path):
        raise NoLibrary(f'библиотеки образцов нет ({path}): сначала plc_refs_build')
    try:
        with open(path, encoding='utf-8') as fh:
            data = json.load(fh)
    except OSError as exc:
        raise RefsError(f'библиотека образцов не читается ({path}): {exc}') from None
    except ValueError:
        raise RefsError(f'библиотека образцов повреждена ({path}): это не JSON. Постройте её заново — '
                        f'plc_refs_build') from None
    if not isinstance(data, dict) or not isinstance(data.get('projects'), list):
        raise RefsError(f'библиотека образцов повреждена ({path}): в ней нет списка проектов. Постройте её заново — '
                        f'plc_refs_build')
    data['library'] = lib
    return data


def program_of(p: dict) -> str:
    """The program a reference project is made in: machine_expert or haiwell_happy."""
    return p.get('program') or ('haiwell_happy' if str(p.get('file', '')).lower().endswith(EXT_HW) else 'machine_expert')


def _family(model: str) -> str:
    """TM241CE40R -> tm241, T60S0T -> t, AT16S0T -> at: the series a project and a new controller share."""
    m = re.match(r'([A-Za-z]+\d{3})|([A-Za-z]+)', str(model or '').strip())
    return (m.group(1) or m.group(2) or '').lower() if m else ''


def styles(program: str = '', controller: str = '', language: str = '', library: str = '') -> list:
    """The reference projects a new program can be written like: a card each in the field «Стиль» of the window.
    Only projects of the same program (a Haiwell project is no style for Machine Expert); the recommended one — the
    same series of controller, then the language of the new program, then the most examples. No library — []; a
    library that does not read is an error, not an empty menu."""
    try:
        data = load(library)
    except NoLibrary:
        return []
    fam, lang = _family(controller), str(language or '').upper()
    rows = []
    for p in data['projects']:
        if program and program_of(p) != program:
            continue
        rows.append({'id': p['id'], 'name': p['name'], 'controller': p.get('controller') or '',
                     'language': p.get('language') or '', 'examples': len(p['examples']),
                     'mechanisms': [t for t, _ in collections.Counter(
                         t for e in p['examples'] for t in e['tags'] if t not in ('modes', 'alarm', 'io', 'hmi')
                     ).most_common(4)],
                     'same_controller': bool(fam) and _family(p.get('controller')) == fam,
                     'numbered': bool(p.get('numbered'))})
    rows.sort(key=lambda r: (-r['same_controller'], -(bool(lang) and r['language'] == lang), -r['numbered'],
                             -r['examples'], r['id']))
    if rows and (rows[0]['same_controller'] or len(rows) == 1):
        rows[0]['recommended'] = True
    return rows


def find(mechanism: str = '', query: str = '', language: str = '', library: str = '', limit: int = 20,
         style: str = '') -> list:
    """Examples about a mechanism (a tag or a word: «нория», «noria»), the language of the new program first;
    `style` — the reference project chosen as the style of the project: its examples come before all others."""
    data = load(library)
    want = set(tags_of(mechanism)) | ({mechanism.lower()} if mechanism.lower() in dict(TAGS) else set())
    q = str(query or '').lower().split()
    out = []
    for p in data['projects']:
        for e in p['examples']:
            score = 0
            if want:
                hit = want & set(e['tags'])
                touch = want & set(e.get('mentions') or [])
                if not hit and not touch:
                    continue
                # a block named after the mechanism first, the one that only mentions it after
                score += 10 * len(hit) + 3 * len(touch) - len(e['tags'])
            if q:
                hay = f"{e['name']} {e['folder']} {p['name']}".lower()
                k = sum(1 for w in q if w in hay)
                if not k and not want:
                    continue
                score += 5 * k
            if language and e['language'] == language.upper():
                score += 4
            if e['kind'] == 'function_block':
                score += 2                                   # the class of a mechanism, not its instances
            if style and p['id'].lower() == style.lower():
                score += 20                                  # the style chosen for the project leads
            out.append({**e, 'project': p['id'], 'project_name': p['name'], 'score': score})
    out.sort(key=lambda r: (-r['score'], r['id']))
    per, res = collections.Counter(), []
    for r in out:              # one object repeats a block per mechanism (Нория 4, Нория 7 …): two of it are enough
        if per[r['project']] < 2:
            per[r['project']] += 1
            res.append(r)
    return res[:max(1, int(limit))]


def project(project_id: str, library: str = '') -> dict:
    """A reference project of the library by its number («630-01-LD»); {} when the library has no such project."""
    want = str(project_id or '').strip().lower()
    if not want:
        return {}
    return next((p for p in load(library)['projects'] if str(p.get('id') or '').lower() == want), {})


def show(example_id: str, library: str = '') -> dict:
    data = load(library)
    for p in data['projects']:
        for e in p['examples']:
            if e['id'].lower() == str(example_id).strip().lower():
                with open(os.path.join(data['library'], e['file']), encoding='utf-8') as fh:
                    return {**e, 'project': p['id'], 'project_name': p['name'], 'text': fh.read()}
    raise RefsError(f'образца {example_id} нет: plc_refs_find покажет, какие есть')
