"""TM3 expansion-bus plan for Machine Expert: the AI agent reads, the code checks.

The agent reads the schematic sheets (Э3) and the specification itself, including scans that cannot be text-extracted.
It writes down a *bus plan*: which controller, which modules in which order on the bus, whether a bus extender
(TM3XTRA1 / TM3XREC1) is fitted, and for every used channel the signal type and the tag. Every module and every channel
carries `evidence` - the document and page where the agent saw it. Nothing here parses the documents.

This module only checks the plan against manufacturer device descriptions (device.xml) and against the controller's
bus limits, and turns it into binding rows of the same form as the digital ones: digital channels BOOL %IX/%QX, analog
channels INT %IW/%QW. Anything missing, unknown or contradictory is returned as a question to the agent / user, never
guessed. The result is always marked `built_from_descriptor_not_ide_checked`; final proof is opening and compiling in ME.
"""
import re
import xml.etree.ElementTree as ET

NS = {'d': 'http://www.3s-software.com/schemas/DeviceDescription-1.0.xsd'}
STATUS = 'built_from_descriptor_not_ide_checked'
_KIND = {'std:BOOL': ('BOOL', 'X'), 'std:BIT': ('BOOL', 'X'), 'std:INT': ('INT', 'W'), 'std:UINT': ('INT', 'W'),
         'std:WORD': ('INT', 'W')}
_CH = re.compile(r'^(I|Q|IW|QW)(\d+)$')
# Schneider M241/M251 user guides: up to 7 local TM3 modules, up to 14 with the TM3XTRA1 + TM3XREC1 transmitter/receiver.
EXTENDERS = {'TM3XTRA1': 'transmitter', 'TM3XREC1': 'receiver'}
DEFAULT_LIMITS = {'local': 7, 'with_extender': 14}


class BusError(ValueError):
    pass


def _norm(model):
    return re.sub(r'[\s/]+', '', str(model or '')).upper().rstrip('G') if model else ''


def descriptor(xml_bytes):
    """A manufacturer device description -> {'model', 'order', 'id', 'version', 'interface', 'channels', 'signal_types'}.
    `channels` - the process-image channels (IW0, I3, Q1 ...) with direction and PLC type; status bytes are left out."""
    root = ET.fromstring(xml_bytes)
    dev = root.find('d:Device', NS)
    if dev is None:
        raise BusError('not a device description: no <Device>')
    info, ident = dev.find('d:DeviceInfo', NS), dev.find('d:DeviceIdentification', NS)
    conn = next((c for c in dev.iter('{%s}Connector' % NS['d']) if c.get('role') == 'child'), None)
    channels = []
    if conn is not None:
        for p in conn.iter('{%s}Parameter' % NS['d']):
            attrs = p.find('d:Attributes', NS)
            direction = attrs.get('channel') if attrs is not None else None
            name = (p.findtext('d:Name', '', NS) or '').strip()
            if direction not in ('input', 'output') or not _CH.match(name) or p.get('type') not in _KIND:
                continue
            plc_type, size = _KIND[p.get('type')]
            channels.append({'channel': name, 'direction': direction, 'plc_type': plc_type, 'size': size,
                             'parameter_id': p.get('ParameterId')})
    types = []
    for et in root.iter('{%s}EnumType' % NS['d']):
        if not et.get('name', '').endswith('.EnumType'):
            continue
        for e in et.findall('d:Enum', NS):
            label = (e.findtext('d:VisibleName', '', NS) or '').strip()
            if label and e.get('identifier') != 'Type_NotUsed':
                types.append(label)
    parents = []
    for c in dev.iter('{%s}Connector' % NS['d']):
        if c.get('role') != 'parent':
            continue
        var, fixed = c.find('d:Var', NS), c.find('d:Fixed', NS)
        top = (var.get('max') or '') if var is not None else ''
        parents.append({'interface': c.get('interface', ''), 'max': int(top) if top.isdigit() else None,
                        'fixed': [{'type': f.get('deviceType', ''), 'id': f.get('deviceId', ''),
                                   'version': f.get('version', '')}
                                  for f in (fixed.iter('{%s}DeviceIdentification' % NS['d'])
                                            if fixed is not None else [])]})
    order = (info.findtext('d:OrderNumber', '', NS) if info is not None else '').strip()
    return {'model': (info.findtext('d:Name', '', NS) if info is not None else '').strip() or order, 'order': order,
            'id': ident.findtext('d:Id', '', NS) if ident is not None else '',
            'version': ident.findtext('d:Version', '', NS) if ident is not None else '',
            'type': ident.findtext('d:Type', '', NS) if ident is not None else '',
            'interface': conn.get('interface') if conn is not None else '', 'channels': channels,
            'signal_types': types, 'parents': parents}


def _extender(desc, q):
    """The extender as the device descriptions lay it out (TM3XTRA1.xml / TM3XREC1.xml of ME V2.2): IO_Bus has a
    'Remote IO' connector for one TM3XTRA1; the transmitter has a parent connector with TM3XREC1 *fixed* in it
    (Machine Expert creates the receiver itself); the receiver has a parent connector for up to 7 remote modules."""
    tra, rec = desc.get('TM3XTRA1'), desc.get('TM3XREC1')
    if tra is None or rec is None:
        q.append('extender: the manufacturer device descriptions of TM3XTRA1 and TM3XREC1 (device.xml) are needed - '
                 'the device-tree layout is taken from them, not assumed')
        return None
    if not any(f['id'] == rec['id'] and f['type'] == rec['type'] for p in tra.get('parents', []) for f in p['fixed']):
        q.append('extender: the TM3XTRA1 description does not show TM3XREC1 fixed under the transmitter')
        return None
    down = next((p for p in rec.get('parents', []) if not p['fixed']), None)
    if down is None:
        q.append('extender: the TM3XREC1 description has no connector for remote modules')
        return None
    ident = lambda d: {'model': d['model'], 'type': d['type'], 'id': d['id'], 'version': d['version']}  # noqa: E731
    return {'transmitter': ident(tra), 'receiver': ident(rec), 'remote_max': down['max'],
            'remote_interface': down['interface']}


def _sig(s):
    s = str(s or '').lower().replace(' ', '').replace('ма', 'ma').replace('в', 'v').replace('+-', '-').replace('±', '-')
    s = s.replace('...', '-').replace('..', '-').replace('–', '-').replace('—', '-')
    return s.replace('-+', '-')


def check(plan, descriptors, limits=None):
    """Check an agent's bus plan. -> {'status', 'modules', 'bindings', 'questions'}; `questions` empty means ready.

    plan = {'controller': 'TM241CE40R', 'extender': {'model': 'TM3XTRA1', 'evidence': ...} | None,
            'modules': [{'position': 1, 'model': 'TM3AI4', 'evidence': 'Э3 лист 64', 'segment': 'local'|'remote',
                         'channels': [{'channel': 'IW0', 'tag': 'PT1_Pressure', 'signal': '4-20 mA',
                                       'evidence': 'Э3 лист 64, таблица'}]}]}
    descriptors = {normalized or plain model: descriptor(...)}"""
    limits = dict(DEFAULT_LIMITS, **(limits or {}))
    desc = {_norm(k): v for k, v in descriptors.items()}
    for v in descriptors.values():
        desc.setdefault(_norm(v.get('order') or v.get('model')), v)
    q, modules, bindings = [], [], []
    mods = list(plan.get('modules') or [])
    ext = plan.get('extender') or None
    if ext and _norm(ext.get('model')) not in {_norm(k) for k in EXTENDERS}:
        q.append(f"extender {ext.get('model')!r} is not a known TM3 bus extender ({', '.join(EXTENDERS)})")
    if ext and not ext.get('evidence'):
        q.append('extender has no evidence (document and page of the specification)')
    layout = _extender(desc, q) if ext and _norm(ext.get('model')) in {_norm(k) for k in EXTENDERS} else None
    positions = [m.get('position') for m in mods]
    if positions != list(range(1, len(mods) + 1)):
        q.append(f'module positions must be 1..{len(mods)} in bus order, got {positions}')
    if len(mods) > limits['local'] and not ext:
        q.append(f"{len(mods)} TM3 modules exceed the local limit {limits['local']}: the specification must show a "
                 'bus extender (TM3XTRA1 + TM3XREC1) - find it in the documents or ask')
    if len(mods) > limits['with_extender']:
        q.append(f"{len(mods)} TM3 modules exceed the limit {limits['with_extender']} even with an extender")
    tags = {}
    for m in mods:
        where = f"module {m.get('position')} {m.get('model')}"
        if not m.get('evidence'):
            q.append(f'{where}: no evidence (document and page)')
        d = desc.get(_norm(m.get('model')))
        if d is None:
            q.append(f'{where}: no manufacturer device description for this model - add its device.xml')
            continue
        segment = m.get('segment') or ('remote' if ext and m.get('position', 0) > limits['local'] else 'local')
        if segment == 'remote' and not ext:
            q.append(f'{where}: placed after an extender, but the plan has no extender')
        if segment == 'local' and isinstance(m.get('position'), int) and m['position'] > limits['local']:
            q.append(f"{where}: position {m['position']} is beyond the local limit {limits['local']} - must be remote")
        known = {c['channel'].upper(): c for c in d['channels']}
        allowed = {_sig(t) for t in d['signal_types']}
        modules.append({'position': m.get('position'), 'model': d['model'], 'order': d['order'], 'id': d['id'],
                        'type': d.get('type', ''),
                        'version': d['version'], 'interface': d['interface'], 'segment': segment,
                        'evidence': m.get('evidence'), 'status': STATUS})
        for c in m.get('channels') or []:
            cw = f"{where} {c.get('channel')}"
            ch = known.get(str(c.get('channel') or '').upper())
            if ch is None:
                q.append(f"{cw}: the device description has no such channel ({', '.join(known) or 'none'})")
                continue
            if not c.get('evidence'):
                q.append(f'{cw}: no evidence (table under the schematic sheet)')
            tag = str(c.get('tag') or '').strip()
            if not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', tag):
                q.append(f'{cw}: tag {tag!r} is not a valid IEC identifier')
            elif tag.upper() in tags:
                q.append(f'{cw}: tag {tag} is already on {tags[tag.upper()]}')
            else:
                tags[tag.upper()] = cw
            signal = c.get('signal')
            if ch['plc_type'] == 'INT':
                if not signal:
                    q.append(f'{cw}: analog channel without a signal type - read it from the table under the sheet')
                elif allowed and _sig(signal) not in allowed:
                    q.append(f"{cw}: signal {signal!r} is not offered by {d['model']} ({', '.join(d['signal_types'])})")
            bindings.append({'module': m.get('position'), 'model': d['model'], 'channel': ch['channel'],
                             'direction': ch['direction'], 'plc_type': ch['plc_type'],
                             'area': ('%I' if ch['direction'] == 'input' else '%Q') + ch['size'],
                             'tag': tag, 'signal': signal, 'evidence': c.get('evidence'), 'status': STATUS})
    segs = [m['segment'] for m in sorted(modules, key=lambda m: m['position'] or 0)]
    if 'remote' in segs and 'local' in segs[segs.index('remote'):]:
        q.append(f'local modules must come before the extender, remote ones after it - got {segs}')
    if segs.count('local') > limits['local']:
        q.append(f"{segs.count('local')} local modules exceed the local limit {limits['local']}")
    if layout and layout['remote_max'] is not None and segs.count('remote') > layout['remote_max']:
        q.append(f"{segs.count('remote')} remote modules exceed the {layout['remote_max']} the TM3XREC1 "
                 'description allows')
    return {'status': STATUS, 'controller': plan.get('controller'), 'extender': ext, 'extender_layout': layout,
            'modules': modules, 'bindings': bindings, 'questions': q, 'ready': not q}


def me_create_inputs(result, gvl='IO'):
    """A ready check() result -> what the machine-expert `me_create` job takes: `modules` (bus order, from the
    device descriptions: model, type, id, version) and `io_map` rows ({device: Module_N, channel, variable,
    direction}). Machine Expert itself puts the modules in and reads every binding back, then compiles.

    With an extender the list is: the local modules, then {'role': 'extender'} - TM3XTRA1 on IO_Bus with the fixed
    TM3XREC1 the job finds under it by its identification - then the remote modules with parent 'receiver'. The I/O
    modules are named Module_1..N across both segments, in bus order, so io_map stays the same either way."""
    if not result.get('ready'):
        raise BusError('the bus plan has open questions: ' + '; '.join(result.get('questions') or []))
    layout = result.get('extender_layout')
    if result.get('extender') and not layout:
        raise BusError('the bus plan has an extender but no layout from the TM3XTRA1/TM3XREC1 device descriptions')
    modules, placed = [], False
    for m in sorted(result['modules'], key=lambda m: m['position']):
        if not (m['type'] and m['id'] and m['version']):
            raise BusError(f"{m['model']}: the device description lacks type/id/version")
        if m['segment'] == 'remote' and not placed:
            modules.append(dict(layout['transmitter'], role='extender', receiver=layout['receiver']))
            placed = True
        item = {'model': m['model'], 'type': m['type'], 'id': m['id'], 'version': m['version']}
        if m['segment'] == 'remote':
            item['parent'] = 'receiver'
        modules.append(item)
    if layout and not placed:
        modules.append(dict(layout['transmitter'], role='extender', receiver=layout['receiver']))
    io_map = [{'device': f"Module_{b['module']}", 'channel': b['channel'],
               'variable': f"{gvl}.{b['tag']}" if gvl else b['tag'], 'direction': b['direction'],
               'plc_type': b['plc_type'], 'status': STATUS} for b in result['bindings']]
    return {'modules': modules, 'io_map': io_map, 'status': STATUS}
