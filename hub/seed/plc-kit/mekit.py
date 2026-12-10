"""A Machine Expert project from nothing but the model: TM241 controller and TM3 modules put together by plc-kit.

Machine Expert keeps every device as a binary object made from the Schneider device description. Two devices of one
model differ only in their own GUIDs, the variables on their channels and the name: the rest is the same byte for byte
(checked on Достоево, Родина, Terra). So plc-kit keeps one clean object per model — the «kit» — and builds the device
tree of a new project from it: the controller with its own children (DI, DQ, counters, Ethernet, serial lines,
Plc Logic → Application → Task Configuration) and the modules on the TM3 bus in the order asked, each with fresh GUIDs.
No template and no Machine Expert are needed. Machine Expert itself is still the judge: open and compile the result.

The kit holds no program and no customer data: the program is taken out, the channels are empty, the project
information is blank, the modules are named by their model. It is rebuilt by tools/re/me_kit.py.

    models()                                   -> {'controllers': [...], 'modules': [...]}
    compose(controller, modules, out_file)     -> {'out_file', 'controller', 'modules', 'devices'}
"""
import copy
import os
import re
import uuid

import hwcat
import mearchive as M
import meproject

KIT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'catalog', 'me_kit')
GUID = re.compile(r'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$')
ZERO = '00000000-0000-0000-0000-000000000000'
BUS_ONLY = ('TM3XTRA1', 'TM3XREC1')


class KitError(ValueError):
    pass


def model(m: str) -> str:
    return hwcat.me_order_model(m)


def _order(p, node) -> str:
    try:
        info = p.object(node).get('DefaultDeviceInfo')
        return str(info.get('OrderNumber') or '') if info is not None else ''
    except Exception:
        return ''


def _bus(p):
    c = p.controller()
    bus = [n for n in p.children(c, kind='device') if n.name == 'IO_Bus'] if c is not None else []
    return c, (bus[0] if bus else None)


def kits() -> dict:
    """{controller model: kit file}."""
    out = {}
    if os.path.isdir(KIT_DIR):
        for name in sorted(os.listdir(KIT_DIR)):
            if name.lower().endswith('.project'):
                out[model(os.path.splitext(name)[0])] = os.path.join(KIT_DIR, name)
    return out


def _bus_modules(p) -> list:
    _, bus = _bus(p)
    return p.children(bus, kind='device') if bus else []


def _kit_modules(p) -> dict:
    return {model(_order(p, n)): n for n in _bus_modules(p)}


def expected(m: str) -> int:
    """Discrete channels a TM3 model has by its name (TM3DI32K -> 32, TM3DQ16TK -> 16); 0 when the name says nothing."""
    g = re.match(r'TM3D[IQM](\d+)', model(m))
    return int(g.group(1)) if g else 0


def bool_channels(p, node) -> int:
    rows = [p._channel_row(e, d) for e, d in p._channels(p.object(node))]
    return len({r['channel'] for r in rows if r['type'] == 'BOOL'})


def models() -> dict:
    ctl, mods = list(kits()), set()
    for f in kits().values():
        mods.update(_kit_modules(meproject.MEProject.open(f)))
    return {'controllers': ctl, 'modules': sorted(mods)}


def _regen(value, table):
    """The same object with every GUID value of its own replaced (consistently, through `table`)."""
    if isinstance(value, M.Obj):
        if not value.is_null:
            value.values = [_regen(v, table) for v in value.values]
        return value
    if isinstance(value, M.Coll):
        if isinstance(value.items, list):
            value.items = [_regen(v, table) for v in value.items]
        return value
    if isinstance(value, M.Dict):
        value.items = [[_regen(k, table), _regen(v, table)] for k, v in value.items]
        return value
    if isinstance(value, str) and GUID.match(value) and value != ZERO and value in table:
        return table[value]
    return value


def _own_guids(value, out):
    """GUID values a device object carries for itself (its logical-language GUIDs, IoConfig* GUIDs)."""
    if isinstance(value, M.Obj) and not value.is_null:
        for k, v in zip(value.names, value.values):
            if isinstance(v, str) and GUID.match(v) and v != ZERO and k != 'HostObjectGuid' and (
                    k.startswith('Lm') or k.startswith('IoConfig') or k.endswith('TypeGuid')):
                out.add(v)
            else:
                _own_guids(v, out)
    elif isinstance(value, M.Coll) and isinstance(value.items, list):
        for v in value.items:
            _own_guids(v, out)
    elif isinstance(value, M.Dict):
        for _, v in value.items:
            _own_guids(v, out)
    return out


def _clean_channels(obj):
    for v in _walk(obj):
        if isinstance(v, M.Obj) and not v.is_null and 'Variable' in v and isinstance(v['Variable'], str):
            v['Variable'] = ''


def _walk(v):
    yield v
    if isinstance(v, M.Obj) and not v.is_null:
        for x in v.values:
            yield from _walk(x)
    elif isinstance(v, M.Coll) and isinstance(v.items, list):
        for x in v.items:
            yield from _walk(x)
    elif isinstance(v, M.Dict):
        for _, x in v.items:
            yield from _walk(x)


def add_module(p, bus, src_project, src_node, name) -> meproject.Node:
    """Put a copy of a module object of `src_project` on the bus of `p` with new GUIDs and the name `name`."""
    c = p.node(bus).parent
    obj = copy.deepcopy(src_project.object(src_node))
    table = {g: str(uuid.uuid4()) for g in _own_guids(obj, set())}
    obj = _regen(obj, table)
    if 'HostObjectGuid' in obj:
        obj['HostObjectGuid'] = c
    _clean_channels(obj)
    meta = copy.deepcopy(src_project.a.load(src_node.guid + '.meta'))
    meta['Guid'] = str(uuid.uuid4())
    meta['ParentGuid'] = p.node(bus).guid
    meta['Name'] = name
    meta['Timestamp'] = p._next_stamp()
    props = meta.get('Properties')
    if isinstance(props, M.Dict):
        for _, pv in props.items:
            if isinstance(pv, M.Obj) and not pv.is_null and 'InitialModuleName' in pv:
                pv['InitialModuleName'] = name
    return p._put(meta, obj)


def compose(controller: str, modules: list, out_file: str, overwrite=False) -> dict:
    """A new .project: the controller of the kit with these modules on its bus, in this order, and no program."""
    ctl = model(controller)
    kit = kits().get(ctl)
    if not kit:
        raise KitError(f'{controller}: объектов этого контроллера в наборе нет (есть: {", ".join(kits()) or "—"}) — '
                       'нужен проект Machine Expert с ним (plc_project_template to_library) или me_create')
    p = meproject.MEProject.open(kit)
    have = _kit_modules(p)
    want = [model(m) for m in modules if model(m) not in BUS_ONLY]
    missing = sorted({m for m in want if m not in have})
    if missing:
        if set(missing) & {'TM3AI4', 'TM3AI4G', 'TM3AI4/G', 'TM3AI4/AI4G'}:
            raise KitError(
                f'модулей {", ".join(missing)} в наборе нет — нужен исходный .project Machine Expert '
                'с реальным модулем на IO_Bus и проверенными настройками аналоговых каналов. '
                'Физический артикул подтверждается отдельно: TM3AI4/G — общая метка Machine Expert. '
                'Описание устройства и цифровой модуль не заменяют нативный объект.'
            )
        raise KitError(f'модулей {", ".join(missing)} в наборе нет (есть: {", ".join(sorted(have))}) — нужен проект '
                       'Machine Expert с ними (tools/re/me_kit.py пополнит набор)')
    if os.path.exists(out_file) and not overwrite:
        raise KitError(f'{out_file} уже есть — overwrite')
    src = meproject.MEProject.open(kit)
    src_mods = _kit_modules(src)
    _, bus = _bus(p)
    for n in list(p.children(bus, kind='device')):
        p.remove(n)
    names = []
    for i, m in enumerate(want, 1):
        add_module(p, bus, src, src_mods[m], f'Module_{i}')
        names.append(f'Module_{i}')
    os.makedirs(os.path.dirname(os.path.abspath(out_file)), exist_ok=True)
    p.save(out_file)
    partial = [f'{m}: {bool_channels(src, src_mods[m])} из {expected(m)}' for m in sorted(set(want))
               if expected(m) and bool_channels(src, src_mods[m]) < expected(m)]
    return {'out_file': out_file, 'controller': ctl, 'modules': want, 'devices': names, 'partial': partial}
