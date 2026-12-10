"""The library of Machine Expert templates: ready .project files (programs taken out) that the agent picks by itself.

A template is the controller with its modules, their settings, libraries and tasks, without a program. Machine Expert
keeps the device objects in its own binary form, so plc-kit writes a new .project on top of a template with the same
controller and the same modules on the TM3 bus. The agent does not ask the engineer for one: it looks in the library.

Where the library is (every folder is searched, in this order):
    SYSAI_ME_TEMPLATES          folders of this computer, separated by os.pathsep
    <SYSAI_HOME>/templates/me   the SYSAI folder of this computer (as the window «Агент SYSAI» keeps it)
    <project>/materials         what the engineer put next to the documents of the object
    <project>/_work/templates   what the agent made with plc_project_template (to_library)

Templates are company projects: they live on the computers and on the drive, not in this repository.

    scan(project_dir)                      -> [{file, controller, modules, devices, order_known}]
    pick(controller, modules, project_dir) -> {'match': template | None, 'closest': [...], 'searched': [folders]}
"""
import os
import re
from collections import Counter

import hwcat

BUS_ONLY = ('TM3XTRA1', 'TM3XREC1')
MODULE_N = re.compile(r'^Module_(\d+)$')
_CACHE = {}


def sysai_home() -> str:
    if os.environ.get('SYSAI_HOME'):
        return os.environ['SYSAI_HOME']
    base = os.environ.get('LOCALAPPDATA')
    return os.path.join(base, 'SYSAI') if base else ''


def folders(project_dir: str = '', extra: str = '') -> list:
    out = [x for x in (extra or '').split(os.pathsep) if x]
    out += [x for x in os.environ.get('SYSAI_ME_TEMPLATES', '').split(os.pathsep) if x]
    if sysai_home():
        out.append(os.path.join(sysai_home(), 'templates', 'me'))
    if project_dir:
        out += [os.path.join(project_dir, 'materials'), os.path.join(project_dir, '_work', 'templates')]
    seen, res = set(), []
    for f in out:
        k = os.path.normcase(os.path.abspath(f))
        if k not in seen:
            seen.add(k)
            res.append(f)
    return res


def library_dir(project_dir: str = '') -> str:
    """Where plc_project_template with to_library writes: the first folder of SYSAI_ME_TEMPLATES, else the SYSAI
    folder, else the project."""
    env = [x for x in os.environ.get('SYSAI_ME_TEMPLATES', '').split(os.pathsep) if x]
    if env:
        return env[0]
    if sysai_home():
        return os.path.join(sysai_home(), 'templates', 'me')
    return os.path.join(project_dir, '_work', 'templates') if project_dir else ''


def _order_number(p, node) -> str:
    """Read native identity only; a display name does not establish a hardware model."""
    try:
        info = p.object(node).get('DefaultDeviceInfo')
        return str(info.get('OrderNumber') or '') if info is not None else ''
    except Exception:   # a device object plc-kit cannot read: no model, the template is still listed
        return ''


def describe(path: str) -> dict:
    """Controller model and the modules on its TM3 bus, in bus order (by Module_N; renamed modules keep file order)."""
    import meproject
    st = os.stat(path)
    key = (os.path.abspath(path), st.st_mtime_ns, st.st_size)
    if key in _CACHE:
        return _CACHE[key]
    p = meproject.MEProject.open(path)
    c = p.controller()
    mods, positions, issues = [], set(), []
    order_known = False
    controller = _order_number(p, c) if c is not None else ''
    if not controller:
        issues.append('Не удалось прочитать точный артикул контроллера из OrderNumber')
    if c is not None:
        bus = [n for n in p.children(c, kind='device') if n.name == 'IO_Bus']
        order_known = len(bus) == 1
        if not order_known:
            issues.append('Не найдена единственная шина IO_Bus контроллера')
        for i, n in enumerate(p.children(bus[0], kind='device') if order_known else []):
            m = MODULE_N.fullmatch(n.name)
            pos = int(m.group(1)) if m and len(m.group(1)) <= 9 else 0
            order_known = order_known and pos > 0 and pos not in positions
            positions.add(pos)
            order = _order_number(p, n)
            if not model(order):
                issues.append(f'{n.name}: не удалось прочитать точный артикул из OrderNumber')
            elif model(order) == 'TM3AI4/G':
                issues.append(f'{n.name}: TM3AI4/G — общее обозначение Machine Expert, не точный артикул шкафа')
            mods.append((not pos, pos or i, n.name, order))
    mods.sort()
    got = {'file': path, 'name': os.path.basename(path), 'controller': controller,
           'controller_name': c.name if c is not None else '', 'modules': [m[3] for m in mods],
           'devices': [m[2] for m in mods], 'order_known': order_known, 'identity_issues': issues}
    _CACHE[key] = got
    return got


def scan(project_dir: str = '', extra: str = '') -> list:
    out = []
    for f in folders(project_dir, extra):
        if not os.path.isdir(f):
            continue
        for root, _, files in os.walk(f):
            for name in sorted(files):
                if name.lower().endswith('.project'):
                    try:
                        out.append(describe(os.path.join(root, name)))
                    except Exception as exc:   # one broken file does not hide the rest of the library
                        out.append({'file': os.path.join(root, name), 'name': name, 'error': str(exc)[:200]})
    return out


def model(m: str) -> str:
    """Normalize the recorded Machine Expert order label, not a physical BOM."""
    return hwcat.me_order_model(m)


def _norm(models) -> list:
    return [model(m) for m in models if m and model(m) not in BUS_ONLY]


def pick(controller: str, modules: list, project_dir: str = '', extra: str = '') -> dict:
    """The template with exactly this controller and these modules in this order. Anything else is only «closest»: a
    template with other modules would put other devices on the bus than the cabinet has."""
    want_c, want_m = model(controller), _norm(modules)
    rows, exact, closest = scan(project_dir, extra), None, []
    for t in rows:
        if t.get('error') or model(t['controller']) != want_c:
            continue
        have = _norm(t['modules'])
        if have == want_m and t['order_known'] and not t['identity_issues']:
            if exact is None:
                exact = t
            continue
        need, got = Counter(want_m), Counter(have)
        diff = {'missing': sorted((need - got).elements()), 'extra': sorted((got - need).elements())}
        if t['identity_issues']:
            diff['identity'] = t['identity_issues']
        elif not diff['missing'] and not diff['extra']:
            diff['order'] = ('другой порядок модулей на шине' if t['order_known'] else
                             'позиции Module_N не уникальны или не подтверждены — порядок не известен')
        closest.append({**t, 'diff': diff})
    closest.sort(key=lambda t: len(t['diff']['missing']) + len(t['diff']['extra']))
    return {'match': exact, 'closest': closest[:5], 'searched': folders(project_dir, extra),
            'count': len(rows)}
