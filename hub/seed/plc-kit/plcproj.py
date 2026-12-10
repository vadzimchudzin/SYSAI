"""The `.project` file of Machine Expert / CODESYS V3: read, changed and written here, without the program.

The format was taken from the program itself (EcoStruxure Machine Expert 2.2 = CODESYS 3.5.19.40) and checked on
real projects: every byte of three customer projects is reproduced, and what this module writes is opened and saved
again by the CODESYS engine with the same objects. docs/opo/MACHINE_EXPERT.md has the whole map.

* `mearchive` — the container (the «integrity check» wrapper: AES over a ZIP, the key is in the header), the ZIP, the
  binary archives of the objects and the two shared tables (strings, schemas).
* `meproject` — the objects: programs, blocks, functions, methods, actions, types, variable lists, folders, tasks,
  the channels of the devices, the OPC UA list.
* this module — the file as plc-kit sees it: the same `plcme.Project` model that `.export` and PLCopen XML give
  (so every tool of plc-kit works on a `.project`), and writing a folder of ST files into a project.

A new project is made from a template: a `.project` that already holds the controller, its modules, libraries and
settings (the devices are described by Machine Expert's own device repository, which is not on this computer). Any
finished project of the same controller is a template: `template()` takes the program out of it.
"""
import io as _io
import os
import re
import tempfile
import zipfile

import mearchive
import meproject
import plcme
import plcst

MAGIC_CLOSED = mearchive.CONTAINER_MAGIC
NULL = meproject.NULL
TYPES = {g: k for g, k in meproject.KINDS.items()}
GRAPHIC = {'25e509de-33d4-4447-93f8-c9e4ea381c8b': 'ld', '32d3375e-c010-41e2-9e43-b2fbf4f2b374': 'cfc'}


class ProjectFileError(ValueError):
    pass


def _read(path: str) -> bytes:
    try:
        with open(path, 'rb') as f:
            data = f.read()
    except OSError as exc:
        raise ProjectFileError(f'файл не читается: {exc}') from None
    if data[:16] == MAGIC_CLOSED:
        return data
    if not zipfile.is_zipfile(_io.BytesIO(data)):
        raise ProjectFileError('не файл проекта Machine Expert / CODESYS: ни архив, ни контейнер проекта')
    with zipfile.ZipFile(_io.BytesIO(data)) as z:
        names = z.namelist()
        if mearchive.STRING_TABLE_ENTRY in names:
            return data
        inner = [n for n in names if n.lower().endswith('.project')]
        if not inner:
            raise ProjectFileError('в архиве нет таблицы строк проекта — это не .project')
        return z.read(inner[0])            # .projectarchive: the project with its libraries and devices


def open_project(path: str) -> meproject.MEProject:
    data = _read(str(path))
    try:
        return meproject.MEProject.open(data)
    except (mearchive.FormatError, KeyError, IndexError, zipfile.BadZipFile) as exc:
        raise ProjectFileError(f'файл проекта не разобран: {exc}') from None


def container(path: str) -> str:
    with open(path, 'rb') as f:
        head = f.read(16)
    if head == MAGIC_CLOSED:
        return 'sealed'
    with zipfile.ZipFile(path) as z:
        return 'zip' if mearchive.STRING_TABLE_ENTRY in z.namelist() else 'archive'


def _folder_path(p, n):
    parts, f, seen = [], p.folder_of(n), set()
    while f is not None and f.guid not in seen:
        seen.add(f.guid)
        parts.append(f.name)
        f = p.folder_of(f)
    return '/'.join(reversed(parts))


def model(p: meproject.MEProject, path: str = '') -> plcme.Project:
    """The project as the model of plc-kit (the one `.export` gives)."""
    out = plcme.Project(source='machine-expert-project')
    out.path = str(path)
    pous = {}
    for n in p.objects():
        if n.kind == 'pou':
            decl, body, lang = p.text(n)
            language = 'st' if lang == 'st' else 'graphic'
            pou = {'name': n.name, 'declaration': decl or '', 'body': (body or '') if language == 'st' else '',
                   'language': language, 'folder': _folder_path(p, n), 'children': []}
            if language != 'st':
                pou['uses'] = p.names_in_drawing(n)
                pou['graphic'] = GRAPHIC.get(lang, 'graphic')
            pou.update({k: v for k, v in plcst.parse_declaration(decl or '').items() if k in ('kind', 'returns', 'extends')})
            pou['kind'] = pou['kind'] or 'program'
            out.pous.append(pou)
            pous[n.guid] = pou
        elif n.kind in ('gvl', 'persistent'):
            out.gvls.append({'name': n.name, 'declaration': p.text(n)[0] or '', 'folder': _folder_path(p, n)})
        elif n.kind == 'type':
            out.types.append({'name': n.name, 'declaration': p.text(n)[0] or '', 'folder': _folder_path(p, n)})
        elif n.kind == 'device':
            parent = p.nodes.get(n.parent)
            out.devices.append({'name': n.name, 'parent': parent.name if parent else ''})
        elif n.kind == 'application':
            out.application = n.name
    for n in p.objects():
        if n.kind in ('method', 'action', 'property') and n.parent in pous:
            decl, body, lang = p.text(n)
            child = {'name': n.name, 'part': n.kind, 'declaration': decl or '',
                     'body': (body or '') if lang == 'st' else ''}
            if n.kind == 'property':      # the value is written in Set and read in Get: both texts belong to it
                for acc in p.children(n):
                    if acc.kind != 'accessor':
                        continue
                    side = 'get' if acc.name.lower() == 'get' else 'set'
                    adecl, abody, alang = p.text(acc)
                    child[f'{side}_declaration'] = adecl or ''
                    child[f'{side}_body'] = (abody or '') if alang == 'st' else ''
            pous[n.parent]['children'].append(child)
    out.tasks = [{'name': t['name'], 'kind': t['kind'], 'priority': t['priority'], 'interval': t['interval'],
                  'pous': t['pous']} for t in p.tasks()]
    c = p.controller()
    out.controller = c.name if c else ''
    out.io_variables = {r['variable'].lower() for r in p.io_channels() if r['variable'] and r['new_variable']}
    published = p.opcua()
    if published:
        lists = list(dict.fromkeys(v.split('.', 1)[0] for v in published if '.' in v))
        out.link = {'kind': 'opcua', 'lists': lists}
    out.name = os.path.splitext(os.path.basename(str(path)))[0] if path else ''
    return out


def load(path: str) -> plcme.Project:
    return model(open_project(path), path)


def probe(path: str) -> dict:
    """What the file is and what it holds: the container, the tree of objects, tasks, channels, the OPC UA list."""
    p = open_project(path)
    kind = container(str(path))
    counts, objects = {}, []
    for n in p.objects():
        k = n.kind if n.kind in meproject.KINDS.values() else 'other'
        counts[k] = counts.get(k, 0) + 1
        if k in ('pou', 'gvl', 'type', 'task', 'device', 'application', 'interface', 'persistent', 'folder'):
            parent = p.nodes.get(n.parent)
            row = {'kind': k, 'name': n.name, 'path': p.path(parent) if parent else ''}
            if k == 'pou':
                row['language'] = 'st' if p.text(n)[2] == 'st' else GRAPHIC.get(p.text(n)[2], 'graphic')
            objects.append(row)
    objects.sort(key=lambda o: (o['kind'], o['path'], o['name']))
    channels = p.io_channels()
    published = p.opcua()
    c = p.controller()
    how = {'sealed': 'с проверкой целостности (так сохраняет Machine Expert)', 'zip': 'открытый архив',
           'archive': 'архив проекта (.projectarchive)'}[kind]
    return {'container': kind, 'counts': counts, 'objects': objects, 'tasks': p.tasks(),
            'controller': c.name if c else '',
            'channels': len(channels), 'channels_with_variables': sum(1 for r in channels if r['variable']),
            'opcua_variables': None if published is None else len(published),
            'note': f'Файл проекта Machine Expert, {how}: читается и пишется без программы. Программа, переменные, '
                    'адреса, теги — теми же инструментами, что для .export (plc_pous, plc_pou, plc_variables, '
                    'plc_hmi_tags, plc_export_st); каналы ввода-вывода — plc_io; новый проект из папки ST — '
                    'plc_project_build. Компиляция и загрузка в контроллер — в Machine Expert (machine-expert).'}


def _save(p: meproject.MEProject, out_file: str, overwrite: bool, sealed=True) -> int:
    if os.path.exists(out_file) and not overwrite:
        raise ProjectFileError(f'файл {out_file} уже есть: назовите другой или overwrite')
    os.makedirs(os.path.dirname(os.path.abspath(out_file)), exist_ok=True)
    data = p.to_bytes(sealed=sealed)
    tmp = out_file + '.tmp'
    with open(tmp, 'wb') as f:
        f.write(data)
    os.replace(tmp, out_file)
    return len(data)


def _verify(back, source) -> list:
    """The written file read back (`back`) against what was asked: the list of differences (empty — all there)."""
    bad = []
    have = {x['name'].lower(): x for x in back.pous}
    for x in source.pous:
        if x.get('language', 'st') != 'st':
            continue
        got = have.get(x['name'].lower())
        if got is None:
            bad.append(f"нет POU {x['name']}")
        elif meproject.MEProject._norm(x['declaration']) != got['declaration'] or meproject.MEProject._norm(x.get('body') or '') != got['body']:
            bad.append(f"текст {x['name']} отличается")
    for kind, mine, theirs in (('списка', source.gvls, back.gvls), ('типа', source.types, back.types)):
        have = {x['name'].lower(): x for x in theirs}
        for x in mine:
            got = have.get(x['name'].lower())
            if got is None or meproject.MEProject._norm(x['declaration']) != got['declaration']:
                bad.append(f"нет или отличается текст {kind} {x['name']}")
    # a file of a subfolder names the folder of its object; a file at the top names none
    shown = {x['name'].lower(): x.get('folder') or '' for x in back.pous + back.gvls + back.types}
    for x in source.pous + source.gvls + source.types:
        want, got = x.get('folder') or '', shown.get(x['name'].lower())
        if want and got is not None and got.lower() != want.lower():
            bad.append(f"{x['name']}: в проекте в папке «{got}», а файл лежит в «{want}»" if got else
                       f"{x['name']}: в проекте вне папок, а файл лежит в «{want}»")
    tasks = {t['name'].lower(): t for t in back.tasks}
    # A controller-less archive can be used as a source/layout container. The
    # documented no-task-configuration warning still covers that case.
    planned_tasks = source.tasks if tasks or back.controller else ()
    for planned in planned_tasks:
        name = planned['name']
        actual = tasks.get(name.lower())
        if actual is None:
            bad.append(f'Task {name}: missing from native project')
            continue
        kind = planned.get('kind') or 'Cyclic'
        interval = planned.get('interval')
        priority = planned.get('priority')
        if (actual['kind'] != kind or
                (interval and meproject.MEProject._interval(actual['interval']) != meproject.MEProject._interval(interval)) or
                (priority not in (None, '') and str(actual['priority']) != str(priority)) or
                [x.lower() for x in actual['pous']] != [x.lower() for x in planned.get('pous') or []]):
            bad.append(f'Task {name}: native kind, period, priority, or program order differs from plan')
    return bad


def shown_in_folders(model) -> dict:
    """{folder «A/B»: the objects of the program shown in it}. An object outside folders is in no row."""
    out = {}
    for x in model.pous + model.gvls + model.types:
        if x.get('folder'):
            out.setdefault(x['folder'], []).append(x['name'])
    return {folder: sorted(out[folder], key=_natural) for folder in sorted(out, key=_natural)}


def _read_back(out_file: str, source, *, reopened=None) -> dict:
    """The written file as it reads: {'verify': how it differs from what was asked, 'folders': what it shows where}."""
    import meld
    import meldtyped
    import plcld

    if reopened is None:
        reopened = open_project(out_file)
    back = model(reopened, out_file)
    bad = _verify(back, source)
    typed = [x for x in source.pous if x.get('language') == 'ld' and meldtyped.is_typed(x.get('ladder'))]
    if typed:
        nodes = {n.name.lower(): n for n in reopened.objects() if n.kind == 'pou'}
        for x in typed:
            node = nodes.get(x['name'].lower())
            if node is None or reopened.text(node) != (meproject.MEProject._norm(x['declaration']), None, meld.T_LD):
                bad.append(f"{x['name']}: expected native LD POU and matching declaration")
                continue
            actual = reopened.object(node)['Implementation']
            expected, _, _ = meld.build(plcld.parse(x['ladder']))
            if meldtyped.native_signature(actual) != meldtyped.native_signature(expected):
                bad.append(f"{x['name']}: typed LD network, order, or pin data differs after native readback")
    return {'verify': bad, 'folders': shown_in_folders(back)}


IO_MODES = ('keep', 'drop_undeclared', 'clear')


def _declared(source, app: str) -> dict:
    """{how a channel may name a variable, lower case: its type} for the program of `source`."""
    names = {}
    for v in source.variables():
        if v['scope_kind'] == 'gvl':
            names[v['name'].lower()] = v['type']
            names[f"{v['scope']}.{v['name']}".lower()] = v['type']
        elif v['scope_kind'] == 'program':
            names[f"{v['scope']}.{v['name']}".lower()] = v['type']
    for key, typ in list(names.items()):
        if app:
            names[f'{app}.{key}'.lower()] = typ
    return names


def io_report(p: meproject.MEProject, source) -> dict:
    """The channels against the program: a channel that names a variable the program does not declare stops the
    build in Machine Expert (a template keeps the variables of the program taken out of it). -> {'bound', 'free',
    'undeclared': [{device, channel, variable}], 'duplicates': [{variable, channels}], 'types': [...]}."""
    apps = p.applications()
    names = _declared(source, apps[0].name if apps else '')
    rep = {'bound': 0, 'free': 0, 'undeclared': [], 'duplicates': [], 'types': []}
    used = {}
    for r in p.io_channels():
        var = r['variable']
        if not var:
            rep['free'] += 1
            continue
        rep['bound'] += 1
        where = f"{r['device']}.{r['channel']}"
        used.setdefault(var.lower(), [var]).append(where)
        if r['new_variable']:
            continue                              # the mapping declares the variable itself
        typ = names.get(var.lower())
        if typ is None:
            rep['undeclared'].append({'device': r['device'], 'channel': r['channel'], 'id': r['id'], 'variable': var})
            continue
        have, want = plcst.BITS.get(plcst.base_type(typ).upper()), plcst.BITS.get(str(r['type'] or '').upper())
        if have and want and (have == 1) != (want == 1):
            rep['types'].append({'device': r['device'], 'channel': r['channel'], 'variable': var, 'channel_type': r['type'],
                                 'variable_type': typ})
    rep['duplicates'] = [{'variable': ch[0], 'channels': ch[1:]} for ch in used.values() if len(ch) > 2]
    return rep


def _clean_io(p: meproject.MEProject, source, mode: str) -> list:
    """Take variables off channels before the file is written: `clear` — every one, `drop_undeclared` — those the
    program does not declare. -> what was taken off."""
    if mode == 'keep':
        return []
    rows = [r for r in p.io_channels() if r['variable']] if mode == 'clear' else io_report(p, source)['undeclared']
    for r in rows:
        p.set_io(r['device'], r['id'], '')
    return [f"{r['device']}.{r['channel']} ← {r['variable']}" for r in rows]


class AbsentDevices(ProjectFileError):
    """The io map puts variables on devices the project does not hold. `absent` — {device: [channels]}."""

    def __init__(self, absent: dict):
        self.absent = absent
        super().__init__(absent_text(absent))


def _natural(name: str) -> list:
    """Module_2 before Module_10."""
    return [int(x) if x.isdigit() else x.lower() for x in re.split(r'(\d+)', name)]


def absent_text(absent: dict, limit: int = 12) -> str:
    """Which devices are not in the project and which channels wait for them — one line for all of them."""
    parts = [f"{dev}: {', '.join(chs[:limit])}" + (f' … ещё {len(chs) - limit}' if len(chs) > limit else '')
             for dev, chs in absent.items()]
    return (f"в проекте нет устройств, на каналы которых карта каналов (io_map.json) ставит переменные: "
            f"{'; '.join(parts)} — каналов {sum(len(c) for c in absent.values())}")


def absent_devices(p: meproject.MEProject, io_map) -> dict:
    """{device: [channels]} of the io map whose device the project does not hold, in the order of the bus. A project
    written without them keeps part of the signals off the channels, and building it again changes nothing (owner
    07.12: 4 variables of 12, the agent rebuilt the cabinet in a circle) — so it is not written at all."""
    have = set()
    for n in p.nodes.values():
        if n.kind == 'device':
            have.update((n.name.lower(), n.guid))
    out = {}
    for c in io_map or []:
        if str(c['device']).lower() not in have:
            out.setdefault(str(c['device']), []).append(str(c['channel']))
    return {dev: sorted(out[dev], key=_natural) for dev in sorted(out, key=_natural)}


def _bind(p: meproject.MEProject, io_map) -> dict:
    """Put the generated variables on the channels. -> {'bound': [...], 'failed': [...]}. A device the project does
    not hold stops the build before anything is written (AbsentDevices); a channel a device of the project does not
    have is reported in `failed` — the device kit may hold a part of the channels of a model."""
    absent = absent_devices(p, io_map)
    if absent:
        raise AbsentDevices(absent)
    bound, failed = [], []
    for c in io_map or []:
        try:
            p.set_io(str(c['device']), str(c['channel']), str(c['variable']))
            bound.append(f"{c['device']}.{c['channel']} ← {c['variable']}")
        except meproject.ProjectError as exc:
            failed.append(f"{c['device']}.{c['channel']} ← {c['variable']}: {exc}")
    return {'bound': bound, 'failed': failed}


def _reviewed_bindings(native, source, rows, directions):
    """Resolve exact reviewed physical claims without mutating the native project."""
    apps = native.applications()
    if len(apps) != 1:
        raise ProjectFileError('Reviewed I/O requires exactly one Machine Expert application')
    if not rows or len(rows) != len(directions):
        raise ProjectFileError('Reviewed I/O requires nonempty source-proven bindings')
    gvl_direction = {'contractinputs': 'input', 'contractoutputs': 'output'}
    symbols = {}
    for var in source.variables():
        if var['scope_kind'] == 'gvl':
            symbols.setdefault(f"{var['scope']}.{var['name']}".lower(), []).append(var)
    controller = native.controller()
    if controller is None:
        raise ProjectFileError('Reviewed I/O requires a native controller')
    root = native.path(controller)
    channels = native.io_channels()
    seen = set()
    bindings, expected = [], {}
    for row, direction in zip(rows, directions):
        name = row['variable'].lower()
        declarations = symbols.get(name, [])
        choices = [c for c in channels if c['device'].lower() == row['device'].lower() and
                   row['channel'].lower() in (c['channel'].lower(), c['id'].lower())]
        if len(choices) != 1:
            raise ProjectFileError(f"Missing or ambiguous reviewed I/O channel: {row['device']}.{row['channel']}")
        c = choices[0]
        device = row['device']
        parent = f'{root}/IO_Bus' if re.fullmatch(r'Module_[1-9][0-9]*', device, re.IGNORECASE) else root
        if ((device.lower() not in ('di', 'dq') and parent == root) or
                c['path'].lower() != f'{parent}/{device}'.lower()):
            raise ProjectFileError(f'Reviewed native I/O channel is outside the approved controller or module slot: {row!r}')
        if (direction not in ('input', 'output') or c['direction'] != direction or
                str(c['type']).upper() != 'BOOL' or len(declarations) != 1 or
                str(declarations[0]['type']).upper() != 'BOOL' or
                gvl_direction.get(declarations[0]['scope'].lower()) != direction):
            raise ProjectFileError(f'Expected a declared BOOL and matching reviewed I/O direction: {row!r}')
        key = (c['path'], c['id'])
        if key in expected or name in seen:
            raise ProjectFileError(f'Duplicate reviewed I/O channel or variable: {row!r}')
        seen.add(name)
        var = declarations[0]
        qualified = f"{apps[0].name}.{var['scope']}.{var['name']}"
        bindings.append(dict(row, variable=qualified))
        expected[key] = (qualified, False)
    return bindings, expected


def _commit_reviewed(native, out, overwrite, source, expected):
    """Validate the serialized native archive before publishing it at the requested path."""
    parent = os.path.dirname(os.path.abspath(out))
    if os.path.lexists(out) and not overwrite:
        raise ProjectFileError(f'файл {out} уже есть: назовите другой или overwrite')
    data = native.to_bytes(sealed=True)
    with tempfile.TemporaryDirectory(prefix='.reviewed-', dir=parent if os.path.isdir(parent) else None) as stage:
        staged = os.path.join(stage, 'validated.project')
        with open(staged, 'wb') as stream:
            stream.write(data)
        reopened = open_project(staged)
        readback = _read_back(staged, source, reopened=reopened)
        held = [((c['path'], c['id']), (c['variable'], c['new_variable']))
                for c in reopened.io_channels() if c['variable']]
        if readback['verify']:
            raise ProjectFileError(f"Reviewed native readback differs: {readback['verify']}")
        if len(held) != len(expected) or dict(held) != expected:
            raise ProjectFileError('Reviewed I/O bindings did not survive native readback exactly')
        os.makedirs(parent, exist_ok=True)
        # If the output directory did not exist, validation used the system temp
        # directory. Publish from a sibling file to keep rename on one filesystem.
        with tempfile.NamedTemporaryFile(dir=parent, prefix='.reviewed-', delete=False) as stream:
            tmp = stream.name
            try:
                stream.write(data)
                stream.close()
                if overwrite:
                    os.replace(tmp, out)
                else:
                    os.link(tmp, out)
            finally:
                if os.path.lexists(tmp):
                    os.unlink(tmp)
    return len(data), readback


def _finish_build(native, source, out, overwrite, rep, io_map, expected):
    rep['io_bind'] = _bind(native, io_map)
    rep['io'] = io_report(native, source)
    if expected is None:
        rep['bytes'] = _save(native, out, overwrite)
        rep.update(_read_back(out, source))
    else:
        if rep['io_bind']['failed']:
            raise ProjectFileError(f"Reviewed I/O binding failed: {rep['io_bind']['failed']}")
        rep['bytes'], back = _commit_reviewed(native, out, overwrite, source, expected)
        rep.update(back)
    rep['out_file'] = out
    return rep


def verify_template_hardware(template_file: str, declared: str, *, reviewed=False) -> None:
    """Reject a template that cannot be verified against the declared hardware."""
    if not declared.strip():
        return
    import hwcat
    import plctpl
    found = hwcat.find_controller(declared)
    cpu = found.get('cpu')
    if not cpu or cpu.get('vendor') != 'Schneider Electric' or found['unknown'] or found['problems']:
        raise ProjectFileError(f'Не удалось сверить заявленный состав шаблона: {declared}')
    have = plctpl.describe(template_file)
    expected = [plctpl.model(m['model']) for m in found['modules']]
    actual = [plctpl.model(m) for m in have['modules']]
    if (not have['order_known'] or plctpl.model(have['controller']) != plctpl.model(cpu['model'])
            or actual != expected or (reviewed and
                [name.lower() for name in have['devices']] != [f'module_{n}' for n in range(1, len(expected) + 1)])):
        raise ProjectFileError(f'Состав шаблона не совпадает: нужно {declared}; найдено {have["controller"]} {actual}')


def create(source, template_file: str, out_file: str, overwrite=False, keep_program=False, io_mode='keep',
           io_map=None, *, reviewed_directions=None) -> dict:
    """A new `.project`: the template (controller, modules, libraries, settings) with the program of `source` (the
    model of a folder of ST files). With `keep_program` what the template holds stays and is matched by name.
    `io_mode` — what to do with the variables the template keeps on its channels (IO_MODES)."""
    if io_mode not in IO_MODES:
        raise ProjectFileError(f"io: {io_mode} — нужно одно из {', '.join(IO_MODES)}")
    p = open_project(template_file)
    absent = absent_devices(p, io_map)
    if absent:
        raise AbsentDevices(absent)
    verify_template_hardware(template_file, str(getattr(source, 'controller', '') or ''),
                             reviewed=reviewed_directions is not None)
    expected = None
    if reviewed_directions is not None:
        io_map, expected = _reviewed_bindings(p, source, io_map, reviewed_directions)
    try:
        rep = p.apply(source, clean=not keep_program)
        rep['io_removed'] = _clean_io(p, source, io_mode)
    except meproject.ProjectError as exc:
        raise ProjectFileError(str(exc)) from None
    _finish_build(p, source, out_file, overwrite, rep, io_map, expected)
    c = p.controller()
    rep['controller'] = c.name if c else ''
    return rep


def update(file: str, source, out_file: str = '', io_map=None, *, reviewed_directions=None) -> dict:
    """Write the changed ST files into an existing project (objects are matched by name; nothing is removed)."""
    p = open_project(file)
    expected = None
    if reviewed_directions is not None:
        verify_template_hardware(file, source.controller, reviewed=True)
        io_map, expected = _reviewed_bindings(p, source, io_map, reviewed_directions)
    try:
        rep = p.apply(source, clean=False)
    except meproject.ProjectError as exc:
        raise ProjectFileError(str(exc)) from None
    rep['io_removed'] = []
    return _finish_build(p, source, out_file or file, True, rep, io_map, expected)


def template(file: str, out_file: str, overwrite=False, clear_io=False) -> dict:
    """A template from a finished project: the program is taken out, the controller with its modules stays. The
    channels keep the variables of the program taken out unless `clear_io`."""
    p = open_project(file)
    removed = p.strip_program()
    cleared = 0
    if clear_io:
        try:
            for r in [r for r in p.io_channels() if r['variable']]:
                p.set_io(r['device'], r['id'], '')
                cleared += 1
        except meproject.ProjectError as exc:
            raise ProjectFileError(str(exc)) from None
    size = _save(p, out_file, overwrite)
    c = p.controller()
    channels = p.io_channels()
    return {'out_file': out_file, 'bytes': size, 'removed': removed, 'controller': c.name if c else '',
            'devices': [n.name for n in p.objects() if n.kind == 'device'], 'tasks': [t['name'] for t in p.tasks()],
            'channels': len(channels), 'channels_with_variables': sum(1 for r in channels if r['variable']),
            'io_cleared': cleared}


def io(path: str) -> list:
    return open_project(path).io_channels()


def set_io(file: str, changes: list, out_file: str = '') -> dict:
    """Put variables on channels: [{'device', 'channel', 'variable'}]."""
    p = open_project(file)
    done = []
    try:
        for c in changes:
            was = p.set_io(str(c['device']), str(c['channel']), str(c.get('variable') or ''))
            done.append({'device': was['device'], 'channel': was['channel'], 'was': was['variable'],
                         'now': str(c.get('variable') or '') or None})
    except meproject.ProjectError as exc:
        raise ProjectFileError(str(exc)) from None
    out = out_file or file
    return {'out_file': out, 'bytes': _save(p, out, True), 'changed': done}
