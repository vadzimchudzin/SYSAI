"""The channels of a controller by its model, with no project file: the names Machine Expert gives the inputs and outputs
of a Modicon M241 and its TM3 modules, and the X / Y addresses Haiwell Happy gives a Haiwell processor and its modules.

The specification (`project.spec.json`) names a channel «Устройство.Канал». Before there is a template the agent does not
have to guess these names: they follow from the controller and its modules, the way the programs themselves name them.

    Machine Expert (seen in four projects of the company — Достоево, Родина, Terra, Бугры):
        the inputs of the processor    DI.I0 … DI.I23        (TM241CE40T: 24 inputs)
        the outputs of the processor   DQ.Q0 … DQ.Q15
        the modules on the TM3 bus     Module_1, Module_2 … by their place on the bus: Module_1.I0 … Module_1.I31,
                                       Module_4.Q0 … — the name Machine Expert gives a module when it is added
        analog channels                Module_N.IW0 (input), Module_N.QW0 (output) — not yet seen in a project
    Haiwell Happy: X inputs, Y outputs, decimal; every module starts its X and its Y at the next multiple of 8 after the
        previous one (T60S0T: X0 … X35, then H40DI from X40) — the rule of gpchw.plan, checked on ЕФБШ-600.01.

An engineer can rename a module in Machine Expert (IN1, OUT2 in Бугры): then the template is the truth and `plc_io` on it
shows the names. Without a template this list is the truth.

    channels("TM241CE40T + 2×TM3DI32K + TM3DQ16T") -> {ok, vendor, program, controller, devices, rows, problems, …}
"""
import re

import hwcat

BUS_ONLY = ('TM3XTRA1', 'TM3XREC1')     # the two ends of the bus expansion: a place on the bus, no channels
ADDRESS = re.compile(r'%?([IQ])([XBWD])?(\d+)(?:\.(\d+))?$', re.I)
VENDOR = re.compile(r'^\s*(?:haiwell|schneider(?:\s+electric)?|modicon)\s+', re.I)


class ChannelError(ValueError):
    pass


def _range(prefix: str, n: int, first: int = 0) -> list:
    return [f'{prefix}{i}' for i in range(first, first + int(n or 0))]


def _schneider(found: dict) -> dict:
    cpu, devices, problems = found['cpu'], [], list(found['problems'])
    devices.append({'device': 'DI', 'model': cpu['model'], 'inputs': _range('I', cpu.get('di')), 'outputs': []})
    devices.append({'device': 'DQ', 'model': cpu['model'], 'inputs': [], 'outputs': _range('Q', cpu.get('do'))})
    for slot, m in enumerate(found['modules'], 1):
        model = m['model']
        name = f'Module_{slot}'
        if model in BUS_ONLY or model.startswith('TM3BC'):
            if model == 'TM3XTRA1':
                problems.append('с TM3XTRA1 / TM3XREC1 номера Module_N после них не сверены с проектом Machine Expert — '
                                'после сборки сверьте plc_io')
            continue
        kind = m.get('kind') or ''
        row = {'device': name, 'model': model, 'slot': slot,
               'inputs': _range('I', m.get('di')), 'outputs': _range('Q', m.get('do'))}
        if m.get('ai') or m.get('ao'):
            row['inputs'] += _range('IW', m.get('ai'))
            row['outputs'] += _range('QW', m.get('ao'))
            row['unverified'] = 'имена аналоговых каналов (IW, QW) не сверены с проектом Machine Expert — проверьте plc_io'
        if kind in ('safety', 'counter') or not (row['inputs'] or row['outputs']):
            problems.append(f'{name} ({model}): модуль {kind or "без каналов"} — каналы этого модуля здесь не перечислены, '
                            'их привязывает инженер в Machine Expert')
        devices.append(row)
    return {'program': 'machine_expert', 'devices': devices, 'problems': problems,
            'format': 'Устройство.Канал: DI.I0, DQ.Q3, Module_1.I12 (Module_N — N-й модуль на шине TM3 по порядку)',
            'example': 'DI.I0'}


def _haiwell(found: dict) -> dict:
    devices, x, y, problems = [], 0, 0, list(found['problems'])
    for n, m in enumerate([found['cpu']] + found['modules']):
        di, do = int(m.get('di') or 0), int(m.get('do') or 0)
        row = {'device': 'PLC' if n == 0 else f'M{n}', 'model': m['model'], 'slot': n,
               'inputs': _range('X', di, x), 'outputs': _range('Y', do, y)}
        if m.get('ai') or m.get('ao'):
            row['analog'] = {'ai': int(m.get('ai') or 0), 'ao': int(m.get('ao') or 0)}
            problems.append(f"{m['model']}: аналоговые каналы Haiwell — регистры, а не X/Y; в спецификации оставьте канал "
                            'пустым и назовите модуль в src')
        x = (x + di + 7) // 8 * 8 if di else x
        y = (y + do + 7) // 8 * 8 if do else y
        devices.append(row)
    return {'program': 'haiwell_happy', 'devices': devices, 'problems': problems,
            'format': 'адрес Haiwell: X0, Y3 (можно PLC.X0); «!X5» — нормально замкнутый контакт',
            'example': 'X0'}


def channels(config: str) -> dict:
    """The channels of a controller and its modules named in `config` («TM241CE40T + 2×TM3DI32K + TM3DQ16T»).

    -> {'ok', 'vendor', 'program', 'controller', 'modules', 'devices': [{device, model, inputs, outputs}], 'rows':
       [{device, channel, direction, spec}], 'counts', 'format', 'example', 'problems'}"""
    text = VENDOR.sub('', str(config or '').strip())
    if not text:
        raise ChannelError('назовите контроллер и модули: «TM241CE40T + 2×TM3DI32K + TM3DQ16T» или «T60S0T + H40DI»')
    found = hwcat.find_controller(text)
    cpu = found['cpu']
    if not cpu:
        raise ChannelError('; '.join(found['problems']) or f'контроллера в «{text}» нет в каталоге')
    if cpu['vendor'] == 'Haiwell':
        got = _haiwell(found)
    elif str(cpu.get('family') or '').startswith('M221'):
        raise ChannelError(f"{cpu['model']} (M221) делается в Machine Expert Basic — этот проект её не собирает")
    else:
        got = _schneider(found)
    rows = []
    for d in got['devices']:
        for side, direction in (('inputs', 'input'), ('outputs', 'output')):
            for ch in d[side]:
                spec = ch if got['program'] == 'haiwell_happy' else f"{d['device']}.{ch}"
                rows.append({'device': d['device'], 'channel': ch, 'direction': direction, 'spec': spec})
    counts = {'inputs': sum(1 for r in rows if r['direction'] == 'input'),
              'outputs': sum(1 for r in rows if r['direction'] == 'output')}
    return {'ok': not got['problems'], 'vendor': cpu['vendor'], 'program': got['program'], 'controller': cpu['model'],
            'modules': [m['model'] for m in found['modules']], 'devices': got['devices'], 'rows': rows,
            'counts': counts, 'format': got['format'], 'example': got['example'], 'problems': got['problems']}


def known(config: str):
    """{'program', 'rows', 'modules'} for the check of a specification, or None when the controller is not in the catalog."""
    try:
        got = channels(config)
    except ChannelError:
        return None
    return got


def is_address(channel: str) -> bool:
    """«%IX1.14», «IX0.3», «%QW2» — an IEC address, not the name of a channel."""
    return bool(ADDRESS.match(str(channel or '').strip()))


def text(got: dict, limit: int = 12) -> str:
    """The answer in a few lines: device by device, the first and the last channel."""
    lines = [f"{got['controller']}" + (f" + {', '.join(got['modules'])}" if got['modules'] else '')
             + f" — {'Machine Expert' if got['program'] == 'machine_expert' else 'Haiwell Happy'}: "
             f"входов {got['counts']['inputs']}, выходов {got['counts']['outputs']}.", f"Как писать в спецификации: {got['format']}."]
    for d in got['devices'][:limit]:
        parts = []
        for side, ru in (('inputs', 'входы'), ('outputs', 'выходы')):
            names = d[side]
            if names:
                first = names[0] if got['program'] == 'haiwell_happy' else f"{d['device']}.{names[0]}"
                last = names[-1] if got['program'] == 'haiwell_happy' else f"{d['device']}.{names[-1]}"
                parts.append(f"{ru} {first} … {last} ({len(names)})")
        lines.append(f"— {d['device']} ({d['model']}): " + ('; '.join(parts) or 'каналов нет'))
    lines += [f'Внимание: {p}' for p in got['problems']]
    return '\n'.join(lines)
