# -*- coding: utf-8 -*-
"""The script that runs INSIDE EcoStruxure Machine Expert (or CODESYS): one job, one result.

Machine Expert starts it with its own Python (IronPython 2.7) and gives it the scripting objects as globals:
`projects`, `system`, `online`, `device_repository` and the enumerations (`PouType`, `Severity`, `OnlineChangeOption`…).
The job is a JSON file named by the environment variable SYSAI_ME_JOB; the result is written next to it as
`result.json`. Nothing else is read or written except the files the job names.

The code must stay valid for Python 2.7 and Python 3 alike (the tests run it on a stand-in for Machine Expert).
Every call of the scripting interface that differs between versions of Machine Expert is tried in the documented
forms one after another; what did not work is told in `warnings`, never swallowed.
"""
from __future__ import print_function

import io
import json
import os
import re
import sys
import time
import traceback

try:                                    # the names are globals inside Machine Expert; the import covers module use
    from scriptengine import *          # noqa: F401,F403
except Exception:                       # noqa: BLE001
    pass

WARNINGS = []
BUILD_CATEGORY = '{97F48D64-A2A3-4856-B640-75C046E37EA9}'
# The rules this script answers by. The tool reads the number from this file, the hidden Machine Expert tells the
# number it was started with (listener.json): a program started by an older script is closed and started again, so a
# build is never judged by the rules of yesterday. Raise it when the meaning of a result changes.
JOB_API = 2


class JobError(Exception):
    pass


def g(name):
    """A scripting object by name, or None in a version of Machine Expert that has no such object."""
    return globals().get(name)


def warn(text):
    WARNINGS.append(text)


def text_of(value):
    try:
        return u'%s' % (value,)
    except Exception:                   # noqa: BLE001
        return repr(value)


def name_of(obj):
    try:
        return text_of(obj.get_name(False))
    except Exception:                   # noqa: BLE001
        try:
            return text_of(obj.get_name())
        except Exception:               # noqa: BLE001
            return text_of(getattr(obj, 'name', ''))


def children(obj, recursive=False):
    try:
        return list(obj.get_children(recursive))
    except Exception:                   # noqa: BLE001
        return []


def flag(obj, attr):
    try:
        return bool(getattr(obj, attr, False))
    except Exception:                   # noqa: BLE001
        return False


# ------------------------------------------------------------------------------------------------ the project
def close_all():
    p = g('projects')
    try:
        if p is not None and p.primary:
            p.primary.close()
    except Exception as exc:            # noqa: BLE001
        warn(u'открытый проект не закрылся: %s' % text_of(exc))


def open_project(path):
    if not os.path.isfile(path):
        raise JobError(u'нет файла проекта %s' % path)
    close_all()
    try:
        return g('projects').open(path)
    except Exception as exc:            # noqa: BLE001
        raise JobError(u'Machine Expert не открыл проект %s: %s' % (path, text_of(exc)))


def find_application(proj):
    try:
        app = proj.active_application
        if app is not None:
            return app
    except Exception:                   # noqa: BLE001
        pass
    for obj in children(proj, True):
        if flag(obj, 'is_application'):
            try:
                proj.active_application = obj
            except Exception:           # noqa: BLE001
                pass
            return obj
    raise JobError(u'в проекте нет приложения (Application): добавьте контроллер или возьмите шаблон проекта')


def find_device(proj, app=None):
    """The controller: the device the application sits in, else the first device of the project."""
    obj = app
    for _ in range(8):
        if obj is None:
            break
        if flag(obj, 'is_device'):
            return obj
        obj = getattr(obj, 'parent', None)
    for obj in children(proj, False):
        if flag(obj, 'is_device'):
            return obj
    return None


def version_key(version):
    return [int(x) for x in re.findall(r'\d+', text_of(version))]


def repository_devices(model):
    """Devices of the repository whose name holds `model`: [{'name', 'vendor', 'type', 'id', 'version'}]."""
    repo = g('device_repository')
    if repo is None:
        raise JobError(u'в этой версии Machine Expert скриптам не виден репозиторий устройств')
    found = None
    for call in (lambda: repo.get_all_devices(model), lambda: repo.get_all_devices(name=model),
                 lambda: repo.get_all_devices()):
        try:
            found = list(call())
            break
        except Exception:               # noqa: BLE001
            continue
    if found is None:
        raise JobError(u'репозиторий устройств не отвечает (get_all_devices)')
    out, low = [], text_of(model).lower()
    for d in found:
        try:
            info, did = d.device_info, d.device_id
            name = text_of(info.name)
            order = text_of(getattr(info, 'order_number', '') or '')
            if low and low not in name.lower() and low not in order.lower():
                continue
            out.append({'name': name, 'vendor': text_of(getattr(info, 'vendor', '')), 'type': int(did.type),
                        'id': text_of(did.id), 'version': text_of(did.version), 'order_number': order})
        except Exception:               # noqa: BLE001
            continue
    return out


def models_of(name):
    """The models a name of the repository stands for, lower case: «TM241CE24T/U» is TM241CE24T and TM241CE24U — the
    part after the slash replaces the end of the first (the catalog of plc-kit reads such names the same way)."""
    low = text_of(name).strip().lower()
    parts = [p.strip() for p in low.split('/')]
    out = [low, parts[0]]
    for tail in parts[1:]:
        if tail:
            out.append(parts[0][:max(0, len(parts[0]) - len(tail))] + tail)
    return out


def exact_devices(model):
    """(devices of the repository named exactly `model` — by the name or the order number, the devices whose name
    only looks like it). The repository answers a question by the name, so it is asked up to three times: the model;
    the model without its last letter («TM241CE24U» is kept there as «TM241CE24T/U»); everything — a device may carry
    the model only as its order number. The last question is the whole repository and is asked only on a miss."""
    model = text_of(model).strip()
    low = model.lower()
    seen, exact, near = set(), [], []
    for ask in [model] + ([model[:-1]] if len(model) > 1 else []) + [u'']:
        if exact:
            break
        for d in repository_devices(ask):
            key = (d['name'].lower(), d['type'], d['id'], d['version'])
            if key in seen:
                continue
            seen.add(key)
            if low in models_of(d['name']) or (d['order_number'] and low in models_of(d['order_number'])):
                exact.append(d)
            elif ask:                   # of the whole repository nothing «looks like» the model
                near.append(d)
    return exact, near


def add_controller(proj, model, device_name):
    """The controller named exactly as the repository of Machine Expert names it (the name or the order number). A
    piece of a name is not taken for a model and nothing is picked out of several devices: the engineer would get a
    project for a controller nobody named. Several versions of one device are one device — the newest goes in."""
    exact, near = exact_devices(model)
    # a controller is a device of type 4096 (PLC); others (modules, fieldbus) are not put at the top of a project
    plcs = [d for d in exact if d['type'] == 4096] or exact
    if not plcs:
        names = sorted(set(d['name'] for d in near))
        raise JobError(u'контроллера «%s» нет в репозитории устройств Machine Expert под этим именем%s. Назовите '
                       u'модель точно (me_devices) или дайте шаблон проекта (template_file)' %
                       (model, (u'; похожие: ' + u', '.join(names[:20])) if names else u''))
    kinds = {}
    for d in plcs:
        kinds.setdefault((d['name'].lower(), d['type'], d['id']), []).append(d)
    if len(kinds) > 1:
        rows = sorted(u'%s (идентификатор %s)' % (v[0]['name'], v[0]['id']) for v in kinds.values())
        raise JobError(u'под именем «%s» в репозитории Machine Expert несколько устройств: %s. Какое из них нужно, '
                       u'скрипт не выбирает: дайте шаблон проекта (template_file) с нужным контроллером' %
                       (model, u'; '.join(rows)))
    versions = sorted(list(kinds.values())[0], key=lambda d: version_key(d['version']))
    d = versions[-1]
    try:
        proj.add(device_name, d['type'], d['id'], d['version'])
    except Exception as exc:            # noqa: BLE001
        raise JobError(u'контроллер %s %s не добавился в проект: %s' % (d['name'], d['version'], text_of(exc)))
    return d


def add_modules(proj, modules):
    """TM3 modules on the IO_Bus of the controller, in the order of the bus, named Module_1, Module_2 … — the names
    Machine Expert gives them itself and plc_channels writes in the specification. The modules go in whole or the job
    fails: no bus, a module the bus refused, a bus that holds something else after the adding — each is an error with
    the model named. A project with a part of its modules reads as a finished one and is not."""
    if not modules:
        return []
    said = u', '.join(m['model'] for m in modules)
    ctrl = find_device(proj)
    bus = None
    for obj in children(ctrl, True) if ctrl is not None else []:
        if name_of(obj) == 'IO_Bus':
            bus = obj
            break
    if bus is None:
        raise JobError(u'у контроллера %s нет шины IO_Bus: модули TM3 (%s) не поставить. Проект не создан: возьмите '
                       u'шаблон проекта (template_file), где модули уже стоят' %
                       (name_of(ctrl) if ctrl is not None else u'', said))
    want, far, tra, rec, n = [], [], None, None, 0
    for m in modules:
        if m.get('role') == 'extender':
            name = m.get('name') or u'TM3XTRA1'
            try:
                bus.add(name, int(m['type']), m['id'], m['version'])
            except Exception as exc:    # noqa: BLE001
                raise JobError(u'удлинитель шины %s (%s) не встал на IO_Bus: %s. Проект не создан' %
                               (name, m['model'], text_of(exc)))
            want.append(name)
            tra = next((o for o in children(bus, False) if name_of(o) == name), None)
            rec = receiver_of(tra, m.get('receiver') or {})
            if rec is None:
                raise JobError(u'под удлинителем %s Machine Expert не создал приёмник %s (%s): удалённые модули не '
                               u'поставить. Проект не создан' %
                               (name, (m.get('receiver') or {}).get('model', u'TM3XREC1'),
                                (m.get('receiver') or {}).get('id', u'')))
            continue
        n += 1
        name = u'Module_%d' % n
        host = bus
        if m.get('parent'):
            if rec is None:
                raise JobError(u'модуль %s (%s) стоит за удлинителем, а удлинителя в списке перед ним нет. Проект не '
                               u'создан' % (name, m['model']))
            host = rec
        try:
            host.add(name, int(m['type']), m['id'], m['version'])
        except Exception as exc:        # noqa: BLE001
            raise JobError(u'модуль %s (%s) не встал на %s: %s. Проект не создан' %
                           (name, m['model'], u'шину IO_Bus' if host is bus else u'приёмник ' + name_of(rec),
                            text_of(exc)))
        (far if host is rec else want).append(name)
    have = [name_of(o) for o in children(bus, False)]
    if have != want:
        raise JobError(u'на шине IO_Bus после добавления стоит не то, что названо (%s): нужно %s, стоит %s. Проект не '
                       u'создан' % (said, u', '.join(want), u', '.join(have) or u'ничего'))
    if tra is not None:
        under = children(tra, False)
        if len(under) != 1 or under[0] is not rec and name_of(under[0]) != name_of(rec):
            raise JobError(u'под удлинителем %s стоит не один приёмник: %s. Проект не создан' %
                           (name_of(tra), u', '.join(name_of(o) for o in under) or u'ничего'))
        got = [name_of(o) for o in children(rec, False)]
        if got != far:
            raise JobError(u'на приёмнике %s после добавления стоит не то, что названо: нужно %s, стоит %s. Проект '
                           u'не создан' % (name_of(rec), u', '.join(far) or u'ничего', u', '.join(got) or u'ничего'))
    out, k = [], 0
    for m in modules:
        if m.get('role') == 'extender':
            out.append(u'%s (%s + %s)' % (m.get('name') or u'TM3XTRA1', m['model'],
                                          (m.get('receiver') or {}).get('model', u'TM3XREC1')))
        else:
            k += 1
            out.append(u'Module_%d (%s%s)' % (k, m['model'], u', за удлинителем' if m.get('parent') else u''))
    return out


def receiver_of(tra, want):
    """The receiver Machine Expert put under the transmitter by itself (it is <Fixed> in TM3XTRA1.xml). It is found
    by its device identification, not by a name: the name is the IDE's to give."""
    if tra is None:
        return None
    for o in children(tra, False):
        try:
            ident = o.get_device_identification()
        except Exception:               # noqa: BLE001
            continue
        if text_of(getattr(ident, 'id', u'')).lower() == text_of(want.get('id', u'')).lower() and \
                text_of(getattr(ident, 'type', u'')) == text_of(want.get('type', u'')):
            return o
    return None


# ------------------------------------------------------------------------------------------------ the channels
def attr(obj, name):
    try:
        return getattr(obj, name, None)
    except Exception:                   # noqa: BLE001
        return None


def listed(value):
    try:
        return list(value) if value is not None else []
    except Exception:                   # noqa: BLE001
        return []


def mappable(dev):
    """The values of a device that carry a variable — the rows of its «I/O mapping» tab: every parameter of a
    connector of the device (and, in versions that keep them there, of `device_parameters`) and their sub-elements
    that have an `io_mapping`. The bits of a status word (I0 … under IW0) are sub-elements of it."""
    found = []

    def walk(value, depth):
        if depth > 8:
            return
        if attr(value, 'io_mapping') is not None:
            found.append(value)
        for sub in listed(attr(value, 'sub_elements')):
            walk(sub, depth + 1)
    connectors = listed(attr(dev, 'connectors'))
    if not connectors:
        try:
            connectors = list(dev.get_connectors())
        except Exception:               # noqa: BLE001
            connectors = []
    for con in connectors:
        for p in listed(attr(con, 'host_parameters')):
            walk(p, 0)
    if not found:                       # the same parameters are not read twice: device_parameters only on a miss
        for p in listed(attr(dev, 'device_parameters')):
            walk(p, 0)
    return found


def channel_names(value):
    names = []
    for key in ('visible_name', 'identifier', 'id'):
        v = attr(value, key)
        if v is not None and text_of(v).strip():
            names.append(text_of(v).strip())
    return names


def direction_of(value):
    """'in', 'out' or '' when the version of Machine Expert does not tell the kind of the channel."""
    kind = text_of(attr(value, 'channel_type') or '').lower()
    if 'output' in kind:
        return 'out'
    if 'input' in kind:
        return 'in'
    return ''


def pick_channel(dev_name, values, channel, direction):
    """The one row of the I/O mapping named `channel`: by its name on the screen (I0, Q3, IW0), else by its
    identifier (Bit0). Several rows of one name are narrowed to the rows of the direction asked; still several is
    an error — a variable written on a channel nobody chose is a wire to the wrong terminal."""
    low = channel.lower()
    hits = [v for v in values if (channel_names(v)[:1] or [u''])[0].lower() == low]
    if not hits:
        hits = [v for v in values if low in [n.lower() for n in channel_names(v)[1:]]]
    if len(hits) > 1 and direction:
        hits = [v for v in hits if direction_of(v) in ('', direction)] or hits
    if not hits:
        raise JobError(u'у устройства %s нет канала %s (в окне привязок входов-выходов такой строки нет)' %
                       (dev_name, channel))
    if len(hits) > 1:
        raise JobError(u'у устройства %s несколько каналов с именем %s: какой из них привязать, скрипт не выбирает'
                       % (dev_name, channel))
    hit = hits[0]
    kind = direction_of(hit)
    if direction and kind and kind != direction:
        raise JobError(u'канал %s.%s — %s, а переменная для него — %s' %
                       (dev_name, channel, u'выход' if kind == 'out' else u'вход',
                        u'выхода' if direction == 'out' else u'входа'))
    return hit


def map_io(proj, app, rows):
    """The variables of the program onto the channels of the controller and its modules: for every row
    {device, channel, variable[, direction]} the I/O mapping of the channel gets «Application.<variable>» as an
    existing variable — the way the projects of the company bind them (Application.x0_0 on DI.I0). Each one is read
    back. A device, a channel or a mapping that is not there, or a variable that did not stay, fails the job: a
    project with a part of its inputs on the wrong wires (or on none) reads as a finished one and is not."""
    if not rows:
        return {'mapped': [], 'replaced': []}
    ctrl = find_device(proj, app)
    if ctrl is None:
        raise JobError(u'в проекте нет контроллера: каналы входов-выходов привязывать не к чему')
    app_name = name_of(app) or u'Application'
    by_name = {}
    for obj in children(ctrl, True):
        by_name.setdefault(name_of(obj).lower(), []).append(obj)
    cache, mapped, replaced, existing = {}, [], [], []
    for row in rows:
        dev_name, channel, variable = row['device'], row['channel'], row['variable']
        direction = row.get('direction') or ''
        key = dev_name.lower()
        if key not in cache:
            objs = by_name.get(key, [])
            devs = [o for o in objs if flag(o, 'is_device')] or objs
            if not devs:
                raise JobError(u'у контроллера %s нет устройства %s: переменная %s не привязана. Назовите устройство, '
                               u'как оно названо в дереве проекта (DI, DQ, Module_1 …)' %
                               (name_of(ctrl), dev_name, variable))
            if len(devs) > 1:
                raise JobError(u'в проекте несколько устройств с именем %s: какое привязать, скрипт не выбирает' %
                               dev_name)
            cache[key] = (devs[0], mappable(devs[0]))
        dev, values = cache[key]
        if not values:
            raise JobError(u'у устройства %s скриптам этой версии Machine Expert не видно ни одного канала '
                           u'(connectors / host_parameters / io_mapping): привязки не записаны' % dev_name)
        hit = pick_channel(dev_name, values, channel, direction)
        full = variable if variable.lower().startswith(app_name.lower() + u'.') else u'%s.%s' % (app_name, variable)
        io_map = hit.io_mapping
        was = text_of(attr(io_map, 'variable') or u'')
        if hasattr(io_map, 'maps_to_existing_variable'):
            try:
                io_map.maps_to_existing_variable = True
            except Exception as exc:    # noqa: BLE001
                raise JobError(u'канал %s.%s не переключился на существующую переменную: %s' %
                               (dev_name, channel, text_of(exc)))
            existing.append(True)
        try:
            io_map.variable = full
        except Exception as exc:        # noqa: BLE001
            raise JobError(u'на канал %s.%s не записалась переменная %s: %s' % (dev_name, channel, full, text_of(exc)))
        now = text_of(attr(io_map, 'variable') or u'')
        if now != full:
            raise JobError(u'на канале %s.%s после записи стоит «%s», а не %s: привязка не сохранилась' %
                           (dev_name, channel, now, full))
        if hasattr(io_map, 'maps_to_existing_variable') and not flag(io_map, 'maps_to_existing_variable'):
            raise JobError(u'канал %s.%s создаёт новую переменную вместо привязки к %s' % (dev_name, channel, full))
        mapped.append(u'%s.%s = %s' % (dev_name, channel, full))
        if was and was != full:
            replaced.append(u'%s.%s: было %s' % (dev_name, channel, was))
    if not existing:
        warn(u'у этой версии Machine Expert в скриптах нет maps_to_existing_variable: проверьте в окне привязок, '
             u'что каналы привязаны к существующим переменным (не «создать новую»)')
    return {'mapped': mapped, 'replaced': replaced}


# ------------------------------------------------------------------------------------------------ objects and text
def set_text(doc, text):
    for call in (lambda: doc.replace(new_text=text), lambda: doc.replace(text)):
        try:
            call()
            return
        except TypeError:
            continue
    raise JobError(u'текст объекта не записался (ScriptTextDocument.replace)')


def create_object(app, item):
    name, what, kind = item['name'], item['what'], item.get('kind')
    pou_type = g('PouType')
    if what == 'gvl':
        return app.create_gvl(name)
    if what == 'type':
        return app.create_dut(name)
    if kind == 'function':
        ret = item.get('returns') or 'BOOL'
        for call in (lambda: app.create_pou(name, pou_type.Function, None, ret), lambda: app.create_function(name, ret)):
            try:
                return call()
            except (TypeError, AttributeError):
                continue
    elif kind == 'function_block':
        for call in (lambda: app.create_pou(name, pou_type.FunctionBlock), lambda: app.create_function_block(name)):
            try:
                return call()
            except (TypeError, AttributeError):
                continue
    else:
        for call in (lambda: app.create_pou(name, pou_type.Program), lambda: app.create_program(name)):
            try:
                return call()
            except (TypeError, AttributeError):
                continue
    raise JobError(u'объект %s не создался: в этой версии Machine Expert другой вызов создания POU' % name)


def apply_objects(app, objects):
    """Write the objects of the ST folder into the application: new ones are created, those already there get the
    new text. -> {'created': [...], 'updated': [...], 'same': [...], 'extra': names in the application that the
    folder does not have}."""
    have = {}
    for obj in children(app, True):
        if flag(obj, 'has_textual_declaration') and not flag(obj, 'is_task'):
            have.setdefault(name_of(obj).lower(), obj)
    created, updated, same = [], [], []
    for item in objects:
        low = item['name'].lower()
        obj = have.get(low)
        fresh = obj is None
        if fresh:
            try:
                obj = create_object(app, item)
            except JobError:
                raise
            except Exception as exc:    # noqa: BLE001
                raise JobError(u'объект %s не создался: %s' % (item['name'], text_of(exc)))
        changed = fresh
        decl = item['declaration'].replace('\r\n', '\n')
        try:
            if text_of(obj.textual_declaration.text).replace('\r\n', '\n').strip() != decl.strip():
                set_text(obj.textual_declaration, decl)
                changed = True
        except AttributeError:
            raise JobError(u'у объекта %s нет текстового объявления (графический язык?)' % item['name'])
        if item['what'] == 'pou':
            body = (item.get('body') or '').replace('\r\n', '\n')
            if not flag(obj, 'has_textual_implementation'):
                raise JobError(u'объект %s в проекте написан не на ST: текст в него не записать' % item['name'])
            if text_of(obj.textual_implementation.text).replace('\r\n', '\n').strip() != body.strip():
                set_text(obj.textual_implementation, body)
                changed = True
        (created if fresh else updated if changed else same).append(item['name'])
        have[low] = obj
    wanted = set(i['name'].lower() for i in objects)
    extra = sorted(name_of(o) for k, o in have.items() if k not in wanted and getattr(o, 'parent', None) is not None
                   and not flag(getattr(o, 'parent', None), 'has_textual_declaration'))
    return {'created': created, 'updated': updated, 'same': same, 'extra': extra}


def split_interval(value):
    m = re.search(r'(\d+(?:\.\d+)?)\s*(us|ms|s)?', text_of(value).lower().replace('t#', ''))
    if not m:
        return '20', 'ms'
    return m.group(1), m.group(2) or 'ms'


def apply_tasks(app, tasks):
    if not tasks:
        return []
    config = None
    for obj in children(app, True):
        if flag(obj, 'is_task_configuration'):
            config = obj
            break
    if config is None:
        try:
            config = app.create_task_configuration()
        except Exception as exc:        # noqa: BLE001
            warn(u'конфигурация задач не создалась: %s — задайте задачи в Machine Expert' % text_of(exc))
            return []
    have = dict((name_of(t).lower(), t) for t in children(config, False) if flag(t, 'is_task'))
    done = []
    for t in tasks:
        name = t['name']
        task = have.get(name.lower())
        try:
            if task is None:
                task = config.create_task(name)
            kind = g('KindOfTask')
            if kind is not None:
                task.kind_of_task = kind.Cyclic
            number, unit = split_interval(t.get('interval'))
            task.interval = number
            task.interval_unit = unit
            if t.get('priority') not in (None, ''):
                task.priority = text_of(t['priority'])
            current = []
            for x in list(task.pous):
                current.append(text_of(getattr(x, 'name', x)))
            wanted = [text_of(p) for p in t.get('pous') or []]
            if [c.lower() for c in current] != [w.lower() for w in wanted]:
                for c in current:
                    task.pous.remove(c)
                for w in wanted:
                    task.pous.add(w)
            done.append(name)
        except Exception as exc:        # noqa: BLE001
            warn(u'задача %s не настроилась: %s — проверьте «Конфигурацию задач»' % (name, text_of(exc)))
    return done


def ensure_symbols(app):
    """The symbol configuration with OPC UA support: what the OPC UA server of the controller publishes."""
    for obj in children(app, True):
        if flag(obj, 'is_symbol_config'):
            return 'есть'
    for call in (lambda: app.create_symbol_config(True, True, None), lambda: app.create_symbol_config(True, True)):
        try:
            call()
            return 'создана'
        except Exception as exc:        # noqa: BLE001
            last = exc
    warn(u'«Конфигурация символов» не создалась (%s): добавьте её в Machine Expert к Application и включите OPC UA'
         % text_of(last))
    return ''


# ------------------------------------------------------------------------------------------------ build and messages
def severity_name(sev):
    """error | warning | info — or '' for a severity this script does not know. Such a message is not taken for
    «not an error»: the build that holds it is not confirmed (see `build`)."""
    s = text_of(sev).lower()
    for key, name in (('fatal', 'error'), ('error', 'error'), ('warn', 'warning'), ('info', 'info'), ('text', 'info')):
        if key in s:
            return name
    return {1: 'error', 2: 'error', 4: 'warning', 8: 'info', 16: 'info'}.get(sev if isinstance(sev, int) else -1, '')


def line_of(position_text):
    m = re.search(r'(\d+)', position_text or '')
    return int(m.group(1)) if m else None


def part_of(position_text):
    low = (position_text or '').lower()
    return 'declaration' if ('decl' in low or u'объяв' in low) else 'body' if ('impl' in low or u'реализ' in low) else ''


def clear_messages():
    """-> '' or why the messages of the builds before were not cleared. Old messages can only add errors to the
    build that follows, never hide one, so this is told and does not decide the verdict."""
    system = g('system')
    try:
        for cat in list(system.get_message_categories(True)):
            system.clear_messages(cat)
    except Exception as exc:            # noqa: BLE001
        return u'сообщения прошлых сборок не очищены (%s): в списке могут быть старые' % text_of(exc)
    return u''


def is_build_category(cat):
    return text_of(cat).strip('{}').lower() == BUILD_CATEGORY.strip('{}').lower()


def category_name(cat):
    return u'Build' if is_build_category(cat) else text_of(cat)


def collect_messages():
    """(the messages, what was not read, how many categories were read). A list of categories or a category that
    did not read is named and never passes for «no messages». The build category is read in any case: when the list
    does not name it (or did not read), it is asked for by its own identifier — a build is called clean only by
    someone who has read where its errors would be."""
    system = g('system')
    out, seen, unread, read = [], set(), [], 0
    try:
        cats = list(system.get_message_categories(True))
    except Exception as exc:            # noqa: BLE001
        unread.append(u'список категорий сообщений не прочитан (%s)' % text_of(exc))
        cats = []
    if not any(is_build_category(c) for c in cats):
        cats.append(BUILD_CATEGORY)
    for cat in cats:
        try:
            msgs = list(system.get_message_objects(cat))
        except Exception as exc:        # noqa: BLE001
            unread.append(u'сообщения категории «%s» не прочитаны (%s)' % (category_name(cat), text_of(exc)))
            continue
        read += 1
        for m in msgs:
            level = severity_name(getattr(m, 'severity', ''))
            obj = getattr(m, 'object', None)
            pos = text_of(getattr(m, 'position_text', '') or '')
            row = {'level': level, 'text': text_of(getattr(m, 'text', '')), 'object': name_of(obj) if obj is not None else '',
                   'where': pos, 'line': line_of(pos), 'part': part_of(pos),
                   'code': (text_of(getattr(m, 'prefix', '') or '') + text_of(getattr(m, 'number', '') or '')).strip()}
            key = (row['level'], row['text'], row['object'], row['where'])
            if key not in seen:
                seen.add(key)
                out.append(row)
    return out, unread, read


def build(app, code=False):
    """Compile and say one of three things, never two:

        clean         the call of the build came back, the list of categories and every category were read, no
                      message is an error and no message has a severity this script does not know;
        errors        at least one error was read (whatever else went wrong: an error seen is an error);
        unconfirmed   anything else — the build threw, messages were not read, a severity is unknown. `reason`
                      says which. It is not «no errors»: nobody saw the build end.

    `ok` is `verdict == 'clean'`, so every place that reads `ok` is as strict as the verdict."""
    notes, why = [], []
    stale = clear_messages()
    if stale:
        notes.append(stale)
    try:
        if code:
            app.generate_code()
        else:
            app.build()
    except Exception as exc:            # noqa: BLE001
        why.append(u'компиляция прервалась: %s' % text_of(exc))
    msgs, unread, read = collect_messages()
    why += unread
    errors = [m for m in msgs if m['level'] == 'error']
    warnings = [m for m in msgs if m['level'] == 'warning']
    odd = [m for m in msgs if not m['level']]
    if odd:
        why.append(u'у сообщений (%d) важность, которой скрипт не знает: «%s»' % (len(odd), odd[0]['text'][:200]))
    verdict = 'errors' if errors else 'unconfirmed' if why else 'clean'
    return {'verdict': verdict, 'ok': verdict == 'clean', 'reason': u'; '.join(why) if verdict == 'unconfirmed' else u'',
            'errors': errors[:300], 'warnings': warnings[:300], 'notes': notes + why,
            'counts': {'error': len(errors), 'warning': len(warnings)},
            'read': {'categories': read, 'messages': len(msgs)}}


# ------------------------------------------------------------------------------------------------ jobs
def job_devices(job):
    rows = repository_devices(job.get('filter') or '')
    rows.sort(key=lambda d: (d['name'].lower(), version_key(d['version'])))
    return {'count': len(rows), 'devices': rows[:400]}


def stage_of(out_file):
    """(the folder, the file) where a new project is put together before it takes the place of `out_file`: a folder
    of its own next to it, the file under its own name — Machine Expert names a project by its file. The window of
    the agent and the package of the project skip `.sysai`, so a half-made project is never shown as a cabinet's."""
    folder = os.path.join(os.path.dirname(out_file), '.sysai', 'new')
    return folder, os.path.join(folder, os.path.basename(out_file))


def clear_stage(folder):
    """Remove what a job left in the staging folder: the project and the files Machine Expert keeps next to it. What
    does not go stays for the next job to remove — nothing reads this folder, and `job_apply` checks the one file
    that matters before it starts."""
    if not os.path.isdir(folder):
        return
    for name in os.listdir(folder):
        try:
            os.remove(os.path.join(folder, name))
        except OSError:
            pass
    for path in (folder, os.path.dirname(folder)):          # .sysai goes too when this job was all it held
        try:
            os.rmdir(path)
        except OSError:
            break


def swap_in(staged, out_file):
    """The finished project takes the place of the old file. The old file is moved aside first and comes back when
    the new one does not get there: after a failure `out_file` is what it was, byte for byte. It waits next to
    `out_file`, not in the staging folder: that folder is emptied when the job ends, whatever its end was."""
    aside = out_file + '.sysai-old'
    had = os.path.exists(out_file)
    try:
        if os.path.exists(aside):
            os.remove(aside)
        if had:
            os.rename(out_file, aside)
    except OSError as exc:
        raise JobError(u'прежний файл %s не освободился (открыт в Machine Expert?): %s. Он остался как был' %
                       (out_file, text_of(exc)))
    try:
        os.rename(staged, out_file)
    except OSError as exc:
        if had:
            try:
                os.rename(aside, out_file)
            except OSError as back:
                raise JobError(u'новый проект не встал на место %s (%s), и прежний файл не вернулся (%s): он лежит в %s'
                               % (out_file, text_of(exc), text_of(back), aside))
        raise JobError(u'новый проект не встал на место %s: %s.%s' %
                       (out_file, text_of(exc), u' Прежний файл остался как был' if had else u''))
    if had:
        try:
            os.remove(aside)
        except OSError as exc:
            warn(u'копия прежнего файла не удалилась: %s (%s)' % (aside, text_of(exc)))


def job_apply(job):
    """`create` (a new project from a template or from a controller model) and `update` (an existing project):
    write the ST objects, the tasks and the symbol configuration, save, build.

    A new project is put together in a file of its own (`stage_of`) and takes the place of `out_file` only when it
    is whole: the controller found, every module on the bus, the objects written, the file saved. Until then the
    file that was there is not touched. Compiler errors do not stop it — they are what `me_update` then works on."""
    out_file = job['file']
    if job['action'] != 'create':
        return put_in(open_project(out_file), job, out_file, u'')
    if os.path.exists(out_file) and not job.get('overwrite'):
        raise JobError(u'файл %s уже есть: назовите другой или overwrite' % out_file)
    folder = os.path.dirname(out_file)
    if folder and not os.path.isdir(folder):
        os.makedirs(folder)
    close_all()
    stage, staged = stage_of(out_file)
    clear_stage(stage)
    if os.path.exists(staged):
        raise JobError(u'недособранный проект прошлого раза не удаляется: %s. Закройте его в Machine Expert' % staged)
    if not os.path.isdir(stage):
        os.makedirs(stage)
    whole = False
    try:
        if job.get('template_file'):
            proj = open_project(job['template_file'])
            try:
                proj.save_as(staged)
            except Exception as exc:    # noqa: BLE001
                raise JobError(u'шаблон %s не сохранился новым проектом: %s' % (job['template_file'], text_of(exc)))
            created_from = u'шаблон %s' % job['template_file']
        else:
            try:
                proj = g('projects').create(staged, True)
            except Exception as exc:    # noqa: BLE001
                raise JobError(u'Machine Expert не создал проект: %s' % text_of(exc))
            d = add_controller(proj, job.get('controller') or '', job.get('device_name') or 'MyController')
            created_from = u'контроллер %s, версия %s' % (d['name'], d['version'])
            added = add_modules(proj, job.get('modules') or [])
            if added:
                created_from += u'; модули: ' + u', '.join(added)
        result = put_in(proj, job, out_file, created_from)
        close_all()                     # an open project holds its file: it would not move
        swap_in(staged, out_file)
        whole = True
    finally:                            # `finally`, not `except: raise` — Python 2 would re-raise the wrong error
        if not whole:
            close_all()
        clear_stage(stage)
    return result


def put_in(proj, job, out_file, created_from):
    """The objects, the tasks, the I/O mapping of the channels and the symbol configuration into the open project;
    save; build."""
    app = find_application(proj)
    result = {'file': out_file, 'from': created_from, 'application': name_of(app)}
    dev = find_device(proj, app)
    result['controller'] = name_of(dev) if dev is not None else ''
    result['objects'] = apply_objects(app, job.get('objects') or [])
    result['tasks'] = apply_tasks(app, job.get('tasks') or [])
    if job.get('io_map'):
        try:
            result['io'] = map_io(proj, app, job['io_map'])
        except JobError as exc:         # the project is not saved: the file stays as it was
            raise JobError(u'%s. %s' % (text_of(exc), u'Проект не создан' if job['action'] == 'create' else
                                        u'Проект не изменён: файл не сохранён'))
    if (job.get('link') or {}).get('kind') == 'opcua':
        result['symbols'] = ensure_symbols(app)
    proj.save()
    result['build'] = build(app, bool(job.get('code')))
    return result


def job_build(job):
    proj = open_project(job['file'])
    app = find_application(proj)
    return {'file': job['file'], 'application': name_of(app), 'build': build(app, bool(job.get('code')))}


def task_rows(app):
    rows = []
    for obj in children(app, True):
        if not flag(obj, 'is_task'):
            continue
        row = {'name': name_of(obj)}
        for key in ('interval', 'interval_unit', 'priority'):
            try:
                row[key] = text_of(getattr(obj, key))
            except Exception:           # noqa: BLE001
                row[key] = ''
        try:
            row['pous'] = [text_of(getattr(x, 'name', x)) for x in list(obj.pous)]
        except Exception:               # noqa: BLE001
            row['pous'] = []
        rows.append(row)
    return rows


def job_export(job):
    proj = open_project(job['file'])
    app = find_application(proj)
    dev = find_device(proj, app)
    result = {'file': job['file'], 'application': name_of(app), 'controller': name_of(dev) if dev is not None else ''}
    if job.get('format') == 'plcopen':
        out = job['out_file']
        folder = os.path.dirname(out)
        if folder and not os.path.isdir(folder):
            os.makedirs(folder)
        done = False
        for call in (lambda: proj.export_xml([app], None, out, True, True, True),
                     lambda: app.export_xml(None, out, True, True, True),
                     lambda: app.export_xml(path=out, recursive=True)):
            try:
                call()
                done = True
                break
            except Exception as exc:    # noqa: BLE001
                last = exc
        if not done:
            raise JobError(u'экспорт PLCopen XML не удался: %s' % text_of(last))
        result['out_file'] = out
        return result
    # the folder of ST files, read straight from the objects
    out_dir = job['out_dir']
    if not os.path.isdir(out_dir):
        os.makedirs(out_dir)
    written, skipped = [], []
    for obj in children(app, True):
        if not flag(obj, 'has_textual_declaration') or flag(obj, 'is_task'):
            continue
        parent = getattr(obj, 'parent', None)
        if parent is not None and flag(parent, 'has_textual_declaration'):
            skipped.append(u'%s.%s (метод, действие или свойство)' % (name_of(parent), name_of(obj)))
            continue
        name = name_of(obj)
        decl = text_of(obj.textual_declaration.text).replace('\r\n', '\n').rstrip('\n')
        text = decl
        first = re.search(r'\b(PROGRAM|FUNCTION_BLOCK|FUNCTION)\b', decl, re.I)
        if first:
            if flag(obj, 'has_textual_implementation'):
                text += '\n\n' + text_of(obj.textual_implementation.text).replace('\r\n', '\n').rstrip('\n')
            else:
                text += u'\n\n// Графический язык (LD / FBD / CFC): кода текстом нет.'
                skipped.append(u'%s (графический язык: записано только объявление)' % name)
        if not re.match(r'^[A-Za-z_][A-Za-z0-9_]*$', name):
            skipped.append(u'%s (имя не годится для файла)' % name)
            continue
        with io.open(os.path.join(out_dir, name + '.st'), 'w', encoding='utf-8', newline='\n') as f:
            f.write(text + u'\n')
        written.append(name + '.st')
    tasks = []
    for t in task_rows(app):
        tasks.append({'name': t['name'], 'interval': (t['interval'] + t['interval_unit']) if t['interval'] else '20ms',
                      'priority': t['priority'] or '15', 'pous': t['pous']})
    meta = {'name': os.path.splitext(os.path.basename(job['file']))[0], 'controller': result['controller'],
            'source': 'machine-expert-project', 'tasks': tasks}
    with io.open(os.path.join(out_dir, 'project.json'), 'w', encoding='utf-8', newline='\n') as f:
        f.write(text_of(json.dumps(meta, ensure_ascii=False, indent=2)) + u'\n')
    result.update({'out_dir': out_dir, 'files': written, 'skipped': skipped, 'tasks': tasks})
    return result


def gateway(name):
    online = g('online')
    try:
        gws = list(online.gateways)
    except Exception as exc:            # noqa: BLE001
        raise JobError(u'шлюзы связи не видны скрипту: %s' % text_of(exc))
    if name:
        gws = [x for x in gws if text_of(x.name).lower() == name.lower()]
    if not gws:
        raise JobError(u'нет шлюза связи%s: в Machine Expert должен быть шлюз (Gateway)' % (u' «%s»' % name if name else u''))
    return gws[0]


def job_scan(job):
    gw = gateway(job.get('gateway') or '')
    try:
        targets = list(gw.perform_network_scan())
    except Exception as exc:            # noqa: BLE001
        raise JobError(u'поиск контроллеров в сети не удался: %s' % text_of(exc))
    rows = []
    for t in targets:
        rows.append({'name': text_of(getattr(t, 'device_name', '')), 'type': text_of(getattr(t, 'type_name', '')),
                     'vendor': text_of(getattr(t, 'vendor_name', '')), 'address': text_of(getattr(t, 'address', ''))})
    return {'gateway': text_of(gw.name), 'count': len(rows), 'controllers': rows}


def set_target(dev, job):
    """Point the controller of the project at the real one: by the address, the node name or the IP address."""
    address, node, ip = job.get('address') or '', job.get('node') or '', job.get('ip') or ''
    if not (address or node or ip):
        return u'как записано в проекте'
    tried = []
    if (ip or node) and hasattr(dev, 'set_communication_address'):         # Machine Expert's own call
        try:
            dev.set_communication_address(ip or node)
            return u'set_communication_address(%s)' % (ip or node)
        except Exception as exc:        # noqa: BLE001
            tried.append(u'set_communication_address: %s' % text_of(exc))
    gw = gateway(job.get('gateway') or '')
    if address:
        try:
            dev.set_gateway_and_address(gw, address)
            return u'шлюз %s, адрес %s' % (text_of(gw.name), address)
        except Exception as exc:        # noqa: BLE001
            tried.append(u'set_gateway_and_address: %s' % text_of(exc))
    if node:
        try:
            dev.set_gateway_and_device_name(text_of(gw.name), node)
            return u'шлюз %s, имя узла %s' % (text_of(gw.name), node)
        except Exception as exc:        # noqa: BLE001
            tried.append(u'set_gateway_and_device_name: %s' % text_of(exc))
    if ip:
        try:
            value = ip
            try:
                from System.Net import IPAddress      # noqa: PLC0415 — only inside Machine Expert (.NET)
                value = IPAddress.Parse(ip)
            except ImportError:
                pass
            dev.set_gateway_and_ip_address(text_of(gw.name), value)
            return u'шлюз %s, IP %s' % (text_of(gw.name), ip)
        except Exception as exc:        # noqa: BLE001
            tried.append(u'set_gateway_and_ip_address: %s' % text_of(exc))
    raise JobError(u'адрес контроллера не задался: ' + u'; '.join(tried))


def job_online(job):
    proj = open_project(job['file'])
    app = find_application(proj)
    dev = find_device(proj, app)
    if dev is None:
        raise JobError(u'в проекте нет контроллера')
    result = {'file': job['file'], 'application': name_of(app), 'controller': name_of(dev)}
    simulation = bool(job.get('simulation'))
    try:
        dev.set_simulation_mode(simulation)
    except Exception as exc:            # noqa: BLE001
        if simulation:
            raise JobError(u'режим симуляции не включился: %s' % text_of(exc))
    result['target'] = u'симуляция' if simulation else set_target(dev, job)
    download = bool(job.get('download')) or simulation
    if download:
        b = build(app)
        result['build'] = b
        if b['verdict'] != 'clean':     # errors — and a build nobody saw end: neither goes into a controller
            result['logged_in'] = False
            result['note'] = (u'проект не компилируется: в контроллер не загружен' if b['verdict'] == 'errors' else
                              u'компиляция не подтверждена (%s): в контроллер не загружен' % b['reason'])
            return result
    online = g('online')
    if job.get('user'):
        try:
            online.set_default_credentials(job['user'], job.get('password') or '')
        except Exception as exc:        # noqa: BLE001
            warn(u'учётные данные не заданы: %s' % text_of(exc))
    option = g('OnlineChangeOption')
    oa = online.create_online_application(app)
    try:
        try:
            oa.login(option.Try if download else option.Keep, False)
        except Exception as exc:        # noqa: BLE001
            raise JobError(u'вход в контроллер не удался (%s): %s' % (result['target'], text_of(exc)))
        result['logged_in'] = True
        result['downloaded'] = download
        if job.get('start'):
            try:
                oa.start()
            except Exception as exc:    # noqa: BLE001
                warn(u'приложение не запустилось: %s' % text_of(exc))
        if job.get('stop'):
            try:
                oa.stop()
            except Exception as exc:    # noqa: BLE001
                warn(u'приложение не остановилось: %s' % text_of(exc))
        written = {}
        for expr, value in sorted((job.get('write') or {}).items()):
            try:
                oa.set_prepared_value(expr, text_of(value))
                written[expr] = {'ok': True, 'value': text_of(value)}
            except Exception as exc:    # noqa: BLE001
                written[expr] = {'ok': False, 'error': text_of(exc)}
        if written:
            try:
                oa.write_prepared_values()
            except Exception as exc:    # noqa: BLE001
                for expr in written:
                    if written[expr]['ok']:
                        written[expr] = {'ok': False, 'error': text_of(exc)}
            result['written'] = written
        if job.get('read'):
            try:
                g('system').delay(int(job.get('delay_ms') or 300))
            except Exception:           # noqa: BLE001
                pass
            values = {}
            for expr in job['read']:
                try:
                    values[expr] = {'ok': True, 'value': text_of(oa.read_value(expr))}
                except Exception as exc:    # noqa: BLE001
                    values[expr] = {'ok': False, 'error': text_of(exc)}
            result['values'] = values
        try:
            result['state'] = text_of(oa.application_state)
        except Exception:               # noqa: BLE001
            result['state'] = ''
    finally:
        try:
            oa.logout()
        except Exception:               # noqa: BLE001
            pass
        if simulation:
            try:
                dev.set_simulation_mode(False)
            except Exception:           # noqa: BLE001
                pass
    return result


JOBS = {'devices': job_devices, 'create': job_apply, 'update': job_apply, 'build': job_build, 'export': job_export,
        'scan': job_scan, 'online': job_online}


def main():
    listen_dir = os.environ.get('SYSAI_ME_LISTEN') or ''
    if listen_dir:
        return listen(listen_dir)
    job_file = os.environ.get('SYSAI_ME_JOB') or ''
    if not job_file or not os.path.isfile(job_file):
        print('SYSAI_ME_JOB is not set: this script is started by the tool machine-expert')
        return 2
    return do_job(job_file)


def _write_json(path, data):
    tmp = path + '.tmp'
    with io.open(tmp, 'w', encoding='utf-8') as f:
        f.write(text_of(json.dumps(data, ensure_ascii=False)))
    if os.path.exists(path):
        os.remove(path)
    os.rename(tmp, path)


def listen(folder):
    """The hidden Machine Expert that stays open: started once, it takes the jobs the tool drops into `inbox` (a
    ticket — a file with the path of job.json) one after another, so the program is not opened and closed for every
    compilation. It tells it is alive in `listener.json` (beat every second); a file `stop` or no job for
    SYSAI_ME_IDLE seconds (4 h by default) closes it. The engineer sees no window: the program was started without one."""
    inbox = os.path.join(folder, 'inbox')
    if not os.path.isdir(inbox):
        os.makedirs(inbox)
    try:
        idle = float(os.environ.get('SYSAI_ME_IDLE') or 14400)
    except ValueError:
        idle = 14400.0
    beat_file = os.path.join(folder, 'listener.json')
    started = time.time()
    last_job, done, current = time.time(), 0, ''
    stop = os.path.join(folder, 'stop')
    while True:
        _write_json(beat_file, {'pid': os.getpid(), 'started': started, 'beat': time.time(), 'jobs': done,
                                'job': current, 'api': JOB_API})
        if os.path.exists(stop):
            break
        tickets = sorted(n for n in os.listdir(inbox) if n.endswith('.ticket'))
        if not tickets:
            if time.time() - last_job > idle:
                break
            time.sleep(0.5)
            continue
        ticket = os.path.join(inbox, tickets[0])
        try:
            with io.open(ticket, encoding='utf-8') as f:
                job_file = f.read().strip()
            os.remove(ticket)
        except (IOError, OSError):
            time.sleep(0.2)
            continue
        current = job_file
        _write_json(beat_file, {'pid': os.getpid(), 'started': started, 'beat': time.time(), 'jobs': done,
                                'job': current, 'api': JOB_API})
        del WARNINGS[:]
        if os.path.isfile(job_file):
            do_job(job_file)
        done, current, last_job = done + 1, '', time.time()
    try:
        os.remove(beat_file)
    except OSError:
        pass
    try:
        os.remove(stop)
    except OSError:
        pass
    return 0


def do_job(job_file):
    result_file = os.path.join(os.path.dirname(job_file), 'result.json')
    out = {'ok': False}
    try:
        with io.open(job_file, encoding='utf-8') as f:
            job = json.load(f)
        system = g('system')
        if system is None or g('projects') is None:
            raise JobError(u'скрипт запущен не в Machine Expert: нет объектов projects и system')
        handling = g('PromptHandling')
        if handling is not None:
            try:
                system.prompt_handling = getattr(handling, 'None')      # answer the prompts by default, never wait
            except Exception:           # noqa: BLE001
                pass
        action = job.get('action')
        if action not in JOBS:
            raise JobError(u'нет действия %s' % text_of(action))
        out = {'ok': True, 'action': action, 'result': JOBS[action](job)}
        try:
            out['version'] = text_of(getattr(system, 'executable_filename', '') or '')
        except Exception:               # noqa: BLE001
            pass
    except JobError as exc:
        out = {'ok': False, 'error': text_of(exc)}
    except Exception as exc:            # noqa: BLE001 — everything goes into the result: nobody watches the console
        out = {'ok': False, 'error': u'%s: %s' % (type(exc).__name__, text_of(exc)), 'trace': traceback.format_exc()[-3000:]}
    out['warnings'] = list(WARNINGS)
    out['api'] = JOB_API
    close_all()
    _write_json(result_file, out)
    return 0 if out.get('ok') else 1


if __name__ == '__main__' or g('projects') is not None:
    CODE = main()
    try:
        g('system').exit(CODE)          # close Machine Expert started for this job
    except AttributeError:
        pass
