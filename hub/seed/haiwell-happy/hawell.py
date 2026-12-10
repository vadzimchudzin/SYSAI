"""Проект Haiwell Happy: программа из спецификации — сразу файлом `.gpc`, который открывает Haiwell Happy.

`.gpc` разобран (docs/opo/HAIWELL_GPC_FORMAT.md): контейнер из секций блоками по 64 байта с CRC-16/MODBUS, программа —
поток инструкций (коды из Instruction_EN.lst самой среды), раскладка сетей и подписи — zlib. Чтение и запись — gpc.py
(контейнер) и gpcprog.py (программа). Низкоуровневый формат ранее проверяли в Haiwell Happy V2.2.13;
обратное чтение сгенерированной схемы не заменяет компиляцию в IDE.

    спецификация проекта (plc_spec) →  hawell_export
        hawell/<проект>.gpc  — проект Haiwell Happy: программа, подписи адресов, заголовки сетей
        hawell/program.il    — та же программа списком инструкций, с комментариями (для чтения и диффа)
        hawell/program.ld.txt— лестница текстом, чтобы сверять глазами
        hawell/io.csv        — таблица «сигнал → адрес X/Y/M/T/V»
        hawell/comments.txt  — подписи компонентов (они же уже лежат в .gpc)
        hawell/README.txt    — что сделать в Haiwell Happy

Адресация — Haiwell: X (входы), Y (выходы), M (внутренние реле), T (таймеры), C (счётчики), V (регистры), номера
десятичные. Адреса выдаются детерминированно (по порядку механизмов и сигналов в спецификации), поэтому повторный
экспорт того же проекта даёт тот же файл — его видно в диффе.
"""
import csv
from decimal import Decimal, InvalidOperation
import io
import json
import math
import os
import pathlib
import re
import sys
import importlib.util


def _sibling(name: str):
    """gpc.py / gpcprog.py from this folder by path: no sys.path change, so other kits' server.py stay theirs."""
    key = f"haiwell_happy_{name}"
    if key not in sys.modules:
        spec = importlib.util.spec_from_file_location(key, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                                                        f"{name}.py"))
        mod = importlib.util.module_from_spec(spec)
        sys.modules[key] = mod
        spec.loader.exec_module(mod)
    return sys.modules[key]


gpc = _sibling("gpc")
gpcprog = _sibling("gpcprog")
gpchw = _sibling("gpchw")

MAGIC = b"\xb0\xb0HaiWell"
LANGUAGE = "LD"
FOLDER = "hawell"
IL_MAX_BYTES = 1_000_000

# Инструкции, которые этот инструмент пишет (все — из руководства Haiwell Happy, «Instruction set»).
INSTRUCTIONS = ("LD", "LDI", "AND", "ANI", "OR", "ORI", "ORB", "ANB", "ANDB", "OUT", "SET", "RST", "TON", "TOF", "END")
GPC_SUFFIX = ".gpc"


class HawellError(ValueError):
    pass


def _path(path) -> pathlib.Path:
    p = pathlib.Path(str(path))
    if not p.is_file():
        raise HawellError(f"нет файла: {p}")
    return p


# ---------------------------------------------------------------------------------------------------- .gpc: чтение
def _entropy(body: bytes) -> float:
    counts = {}
    for b in body[:65536]:
        counts[b] = counts.get(b, 0) + 1
    total = sum(counts.values()) or 1
    return round(-sum((n / total) * math.log2(n / total) for n in counts.values()), 2)


def info(path) -> dict:
    """Что в файле: формат, проект, блоки программы со списком инструкций по сетям, подписи адресов."""
    p = _path(path)
    data = p.read_bytes()
    base = {"path": str(p), "size": len(data), "magic": data[:len(MAGIC)] == MAGIC, "head": data[:16].hex(),
            "environment": "Haiwell Happy", "language": LANGUAGE}
    if not base["magic"]:
        return {**base, "decoded": False, "entropy": _entropy(data),
                "note": "это не файл Haiwell Happy: нет заголовка b0 b0 HaiWell"}
    try:
        g = gpc.loads(data)
        prog = gpcprog.read(data)
    except (gpc.GpcError, gpcprog.ProgramError) as exc:
        return {**base, "decoded": False, "note": f"файл Haiwell не разобран: {exc}"}
    blocks = [{"name": b["name"], "kind": b.get("kind", "main"), "params": b.get("params", []),
               "networks": len(b["networks"]), "program": b["networks"],
               "network_comments": b.get("network_comments", {})} for b in prog["blocks"]]
    modules = prog.get("modules", [])
    return {**base, "decoded": True, "version": g.version, "project": prog["project"],
            "controller": modules[0]["name"] if modules else "",
            "modules": [{k: m[k] for k in ("name", "description", "di", "first_x", "do", "first_y", "ai", "aq")}
                        for m in modules],
            "blocks": blocks, "networks": sum(b["networks"] for b in blocks),
            "comments": prog["comments"], "network_comments": prog.get("network_comments", {}),
            "complete": prog["complete"],
            "note": ("программа прочитана целиком" if prog["complete"] and blocks else
                     "контейнер и подписи прочитаны, программа — не вся: "
                     + (prog.get("problem") or "сети, которые не разобраны, помечены строкой «// opcode …»"))}


def check(path) -> dict:
    """Что не так с файлом — по строке на находку."""
    one = info(path)
    issues = []
    if not one["magic"]:
        issues.append({"level": "error", "text": "нет заголовка «b0 b0 HaiWell» — это не проект Haiwell Happy"})
    elif not one["decoded"]:
        issues.append({"level": "error", "text": one["note"]})
    else:
        if not one["blocks"]:
            issues.append({"level": "warning", "text": "список блоков программы не прочитан (старый формат раскладки)"})
        if not one["complete"]:
            issues.append({"level": "info", "text": one["note"]})
        for b in one["blocks"]:
            for n, net in enumerate(b["program"], 1):
                if not any(x.split()[0] in ("OUT", "SET", "RST", "TON", "TOF", "TP", "CTU", "CTD", "CTUD", "MOV",
                                            "ADD", "SUB") for x in net if x and not x.startswith("//")) \
                        and not any(x.startswith("//") for x in net):
                    issues.append({"level": "warning", "text": f"{b['name']}, сеть {n}: нет выхода"})
    return {"path": one["path"], "summary": {lvl: sum(1 for i in issues if i["level"] == lvl)
                                             for lvl in ("error", "warning", "info")},
            "issues": issues, "info": {k: v for k, v in one.items() if k != "blocks"}}


# ------------------------------------------------------------------------------------------ спецификация → программа
def _spec_name(spec: dict) -> str:
    return str((spec.get("project") or {}).get("name") or "проект")


def _mechanisms(spec: dict) -> list:
    mechs = spec.get("mechanisms") or []
    if not isinstance(mechs, list):
        raise HawellError("в спецификации mechanisms — не список")
    return [m for m in mechs if isinstance(m, dict) and m.get("id")]


def _kinds(spec: dict) -> dict:
    return spec.get("types") or {}


def _title(spec: dict, mech: dict) -> str:
    return str(mech.get("title") or mech.get("id"))


class _Addresses:
    """Адреса Haiwell: X входы, Y выходы, M внутренние, T таймеры, C счётчики, V регистры. Номера десятичные.
    Канал из спецификации (X12, PLC.Y3) — тот адрес и есть; остальным адреса выдаются по порядку, мимо занятых и
    только там, где есть модуль (раскладка контроллера и модулей объекта — gpchw.plan). Повторный экспорт даёт тот же
    файл."""

    def __init__(self, modules=None):
        self.used = {"X": 0, "Y": 0, "M": 0, "T": 0, "C": 0, "V": 0}
        self.by_signal = {}
        self.taken = set()
        self.valid = {}
        if modules:
            self.valid["X"] = [a for m in modules for a in range(m["first_x"], m["first_x"] + m["di"])]
            self.valid["Y"] = [a for m in modules for a in range(m["first_y"], m["first_y"] + m["do"])]

    def reserve(self, key: str, address: str) -> str:
        if address in self.taken:
            other = next(k for k, v in self.by_signal.items() if v == address)
            raise HawellError(f"канал {address} у двух сигналов: {other} и {key}")
        area, number = address[:1], int(address[1:])
        if area in self.valid and number not in self.valid[area]:
            raise HawellError(f"{key}: канала {address} нет у контроллера и модулей объекта "
                              f"({area}: {_ranges(self.valid[area])})")
        self.by_signal[key] = address
        self.taken.add(address)
        return address

    def take(self, area: str, key: str) -> str:
        if area not in self.used:
            raise HawellError(f"нет области адресов {area}")
        if key in self.by_signal:
            return self.by_signal[key]
        if area in self.valid:
            free = [n for n in self.valid[area] if f"{area}{n}" not in self.taken]
            if not free:
                raise HawellError(f"не хватает каналов {area}: у контроллера и модулей их {len(self.valid[area])}, "
                                  f"а сигналов больше — добавьте модуль в project.controller")
            n = free[0]
        else:
            n = self.used[area]
            while f"{area}{n}" in self.taken:
                n += 1
            self.used[area] = n + 1
        self.by_signal[key] = f"{area}{n}"
        self.taken.add(self.by_signal[key])
        return self.by_signal[key]


def _ranges(numbers) -> str:
    out, start, prev = [], None, None
    for n in list(numbers) + [None]:
        if start is None:
            start = prev = n
        elif n is not None and n == prev + 1:
            prev = n
        else:
            out.append(f"{start}..{prev}" if prev != start else f"{start}")
            start = prev = n
    return ", ".join(x for x in out if x != "None")


_XY = re.compile(r"(!)?(?:[\w]+\.)?([XY])(\d{1,4})$", re.IGNORECASE)


def _xy(channel):
    """«X12», «PLC.Y3», «!X5» (нормально замкнутый) -> ("X12", nc); иначе None."""
    m = _XY.match(str(channel or "").strip())
    return (f"{m.group(2).upper()}{int(m.group(3))}", bool(m.group(1))) if m else None


def _physical_channel(channel, key, area):
    if channel is None or (isinstance(channel, str) and not channel.strip()):
        return None
    parsed = _xy(channel) if isinstance(channel, str) else None
    if not parsed or parsed[0][0] != area or (area == "Y" and parsed[1]):
        raise HawellError(f"{key}: ожидается физический канал {area}, получен {channel!r}")
    return parsed


def _controller(spec: dict) -> list:
    """Контроллер и модули объекта из project.controller — по справочнику Happy; [] если там не Haiwell."""
    models = gpchw.find_models(str((spec.get("project") or {}).get("controller") or ""))
    return gpchw.plan(models) if models and models[0]["kind"] == "cpu" else []


def _norm(name: str) -> str:
    return str(name or "").strip()


def _comment(text: str) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


_FLIP = {"LD": "LDI", "LDI": "LD", "OR": "ORI", "ORI": "OR", "AND": "ANI", "ANI": "AND"}


def build(spec: dict) -> dict:
    """Программа из спецификации: {rungs, io, addresses, notes}. Ничего не пишет."""
    mechs = _mechanisms(spec)
    if not mechs:
        raise HawellError("в спецификации нет механизмов (mechanisms) — программа пустая")
    if len({str(m["id"]) for m in mechs}) != len(mechs):
        raise HawellError("повторяющийся id механизма")
    roles = {str(m["id"]): _input_roles(spec, m) for m in mechs}
    modules = _controller(spec)
    addr = _Addresses(modules)
    io_rows, rungs, notes = [], [], []
    nc = set()
    if not modules:
        said = str((spec.get("project") or {}).get("controller") or "").strip()
        notes.append(f"контроллер «{said}» не найден в справочнике Haiwell — проект собран под шаблон AC10S0R, "
                     "модель надо выбрать в Happy" if said else
                     "в project.controller не указан контроллер — проект собран под шаблон AC10S0R")
    notes.extend(_hw_notes(modules))
    # Каналы, указанные в спецификации, занимаются первыми: остальные адреса выдаются мимо них.
    for m in mechs:
        for side, area in (("in", "X"), ("out", "Y")):
            for name, ch in (m.get(side) or {}).items():
                key = f"{side}:{m['id']}:{_norm(name)}"
                if side == "in" and roles[str(m["id"])][_norm(name)] & _HMI_ROLES:
                    if ch not in (None, ""):
                        raise HawellError(f"{m['id']}.{name}: команда HMI — реле M, оставьте канал пустым")
                    continue
                got = _physical_channel(ch, key, area)
                if (got and got[1]) or (
                    side == "in" and "active_low" in roles[str(m["id"])][_norm(name)]
                ):
                    nc.add(key)
                if got:
                    addr.reserve(key, got[0])
    signal_ids = set()
    for sig in spec.get("signals") or []:
        if isinstance(sig, dict) and sig.get("id") and str(sig.get("dir") or "") == "in":
            key = f"signal:{_norm(sig['id'])}"
            if key in signal_ids:
                raise HawellError(f"повторяющийся id входа {sig['id']!r}")
            signal_ids.add(key)
            got = _physical_channel(sig.get("channel"), key, "X")
            if got and got[1]:
                nc.add(key)
            if got:
                addr.reserve(key, got[0])

    # Входы: сначала каналы механизмов, потом отдельные сигналы спецификации — чтобы адреса не зависели от порядка
    # разделов в файле.
    for m in mechs:
        for name, ch in (m.get("in") or {}).items():
            area = "M" if roles[str(m["id"])][_norm(name)] & _HMI_ROLES else "X"
            addr.take(area, f"in:{m['id']}:{_norm(name)}")
    for sig in spec.get("signals") or []:
        if isinstance(sig, dict) and str(sig.get("dir") or "") == "in" and sig.get("id"):
            addr.take("X", f"signal:{_norm(sig['id'])}")
    for m in mechs:
        for name, ch in (m.get("out") or {}).items():
            addr.take("Y", f"out:{m['id']}:{_norm(name)}")

    _build_logic(spec, mechs, roles, addr, nc, rungs, io_rows, notes)

    for sig in spec.get("signals") or []:
        if not isinstance(sig, dict) or not sig.get("id"):
            continue
        key = f"signal:{_norm(sig['id'])}"
        if key in addr.by_signal:
            io_rows.append({"id": _norm(sig["id"]), "address": addr.by_signal[key],
                            "area": addr.by_signal[key][:1],
                            "role": str(sig.get("role") or "сигнал"),
                            "dir": "вход" if str(sig.get("dir")) == "in" else str(sig.get("dir") or ""),
                            "comment": _comment(sig.get("title"))})
    if not any(r["il"][-1].startswith("OUT") for r in rungs):
        notes.append("нет ни одного выхода: программа ничего не включает")
    return {"project": _spec_name(spec), "rungs": rungs, "io": io_rows, "notes": notes,
            "addresses": {k: v for k, v in addr.by_signal.items()}, "modules": modules}


_LEGACY_ROLES = {"start": "start", "local_start": "start", "stop": "stop", "local_stop": "stop",
                 "reset": "reset", "hmi_start": "hmi_start", "hmi_stop": "hmi_stop"}
_HMI_ROLES = {"hmi_start", "hmi_stop"}
_ROLES = set(_LEGACY_ROLES.values()) | {"fault", "monitor"}


def _input_roles(spec, mech):
    """Exact legacy aliases or explicit per-input roles. Never infer numbered or donor-specific commands."""
    mid = mech["id"]
    kind = _kinds(spec).get(str(mech.get("type") or "")) or {}
    inputs = [_norm(x) for x in (mech.get("in") or {})]
    if not all(inputs) or len(inputs) != len(set(inputs)):
        raise HawellError(f"{mid}: пустой или повторяющийся id входа")
    declared = kind.get("in", [])
    if not isinstance(declared, list) or any(not isinstance(item, str) or not item.partition(":")[0].strip()
                                             for item in declared):
        raise HawellError(f"{mid}: types.in — список имён входов")
    for item in declared:
        key = item.partition(":")[0].strip()
        if key not in inputs:
            raise HawellError(f"{mid}.{key}: отсутствует обязательный вход из types.in")
    explicit = {}
    for owner in (kind, mech):
        mapping = owner.get("input_roles", {})
        if not isinstance(mapping, dict):
            raise HawellError(f"{mid}: input_roles — объект {{имя входа: роль}}")
        for name, role in mapping.items():
            key = _norm(name)
            if not isinstance(role, str) or role not in _ROLES or (key in explicit and explicit[key] != role):
                raise HawellError(f"{mid}.{key}: неизвестная или противоречивая роль input_roles: {role!r}")
            if key not in inputs and (owner is mech or key not in (kind.get("optional") or [])):
                raise HawellError(f"{mid}.{key}: input_roles ссылается на отсутствующий вход")
            explicit[key] = role
    faults = kind.get("faults", [])
    if not isinstance(faults, list) or any(not isinstance(f, str) for f in faults):
        raise HawellError(f"{mid}: types.faults — список имён входов")
    polarity = {}
    for raw in faults:
        name = _norm(raw)
        active_low = name.startswith("!")
        key = _norm(name.removeprefix("!"))
        if not key or key.startswith("!") or (key in polarity and polarity[key] != active_low):
            raise HawellError(f"{mid}.{name}: неоднозначная полярность types.faults")
        polarity[key] = active_low
    fault_names = set(polarity)
    for key in fault_names - set(inputs):
        if key not in (kind.get("optional") or []):
            raise HawellError(f"{mid}.{key}: отсутствует вход из types.faults (или объявите optional)")
    result = {}
    for key in inputs:
        role = explicit.get(key, _LEGACY_ROLES.get(key))
        if role is None and key not in fault_names and not kind.get("pulse"):
            if key == "speed":
                raise HawellError(f"{mid}.speed: защита по скорости требует отдельной LD; "
                                  "input_roles: monitor допустим только для наблюдения")
            raise HawellError(f"{mid}.{key}: неоднозначная роль — задайте input_roles")
        # A declared pulse style is rejected before generation, after hardware address validation.
        selected = {role} if role else set()
        if key in fault_names:
            if role not in (None, "stop", "fault"):
                raise HawellError(f"{mid}.{key}: роль {role} несовместима с types.faults")
            selected.add("fault")
        if polarity.get(key):
            selected.add("active_low")
        result[key] = selected
    return result


def _start_delay_ticks(mech):
    """Only an explicit output-on delay, exactly representable as a native 100 ms preset."""
    params = mech.get("params", {})
    if not isinstance(params, dict):
        raise HawellError(f"{mech['id']}: params — объект")
    for key in params:
        if key != "start_delay_s":
            raise HawellError(f"{mech['id']}.{key}: параметр или политика не реализованы для Haiwell LD")
    value = params.get("start_delay_s", 0)
    try:
        delay = Decimal(str(value))
        # Check the range before arithmetic; compare against the exact 100 ms grid.
        if delay.is_finite() and 0 <= delay <= Decimal("3276.7"):
            ticks = int(delay * 10)
            if delay == Decimal(ticks) / 10:
                return ticks
    except InvalidOperation:
        pass
    raise HawellError(f"{mech['id']}.start_delay_s: 0…3276.7 с, только кратно 0.1 с")


def _build_logic(spec, mechs, roles, addr, nc, rungs, io_rows, notes):
    by_id = {str(m["id"]): m for m in mechs}
    titles = {mid: _title(spec, m) for mid, m in by_id.items()}
    estops = []
    for sig in spec.get("signals") or []:
        if isinstance(sig, dict) and sig.get("role") == "estop":
            key = f"signal:{_norm(sig.get('id'))}"
            if sig.get("dir") != "in" or key not in addr.by_signal:
                raise HawellError("estop должен ссылаться на вход с id")
            estops.append(key)

    def contact(op, key, desc):
        return (_FLIP[op] if key in nc else op, addr.by_signal[key], desc)

    def add(block, title, lines, comment=""):
        rungs.append({"n": len(rungs) + 1, "block": block, "title": title, "comment": comment,
                      "il": [_line(*x) for x in lines], "ladder": lines})

    # Initial blocks must run before all route latches and physical outputs, including in the serialized GPC.
    inputs_block, routes_block = "Команды и защиты", "Маршруты"
    block_names = {inputs_block, routes_block}
    blocks_by_id, run, ticks = {}, {}, {}
    for mid, m in by_id.items():
        title = titles[mid]
        block = title[:60]
        if block in block_names:
            raise HawellError(f"{mid}: повторяющееся или зарезервированное имя блока {block!r}")
        blocks_by_id[mid] = block
        block_names.add(block)
        for side in ("in", "out"):
            for name in (m.get(side) or {}):
                key = _norm(name)
                address = addr.by_signal[f"{side}:{mid}:{key}"]
                role = roles[mid].get(key, set()) if side == "in" else set()
                hmi = bool(role & _HMI_ROLES)
                io_rows.append({"id": f"{mid}.{key}", "address": address, "area": address[0],
                                "role": "команда панели" if hmi else "авария" if "fault" in role else
                                        "стоп" if "stop" in role else "вход" if side == "in" else "выход",
                                "dir": "панель" if hmi else "вход" if side == "in" else "выход",
                                "comment": _comment(_signal_title(spec, m, key))})
        outs = [_norm(k) for k in (m.get("out") or {})]
        kind = _kinds(spec).get(str(m.get("type") or "")) or {}
        if kind.get("fb") or kind.get("pins") or kind.get("pulse"):
            raise HawellError(f"{mid}: стиль fb/pins/pulse требует отдельной реализации Haiwell LD")
        selected = m.get("run", kind.get("run"))
        if selected is None:
            selected = "run" if "run" in outs else None
        if (outs and (len(outs) != 1 or selected not in outs)) or (not outs and selected is not None):
            raise HawellError(f"{mid}: нужен один выход привода run или явное назначение run; out={outs!r}")
        if outs:
            run[mid] = addr.by_signal[f"out:{mid}:{selected}"]
        else:
            notes.append(f"{mid}: у механизма нет выходов (out) — нечего включать, схема не собрана")
        ticks[mid] = _start_delay_ticks(m)

    def edge(key, desc):
        # A high command at startup is not a new command. One inactive scan arms each source independently.
        pulse = addr.take("M", f"pulse:{key}")
        armed = addr.take("M", f"armed:{key}")
        add(inputs_block, desc, [contact("LD", key, desc), ("AND", armed, "команда была отпущена"),
                                 ("OUT", pulse, "новая команда")])
        add(inputs_block, f"{desc} — отпускание", [contact("LDI", key, desc), ("OUT", armed, "готов к команде")])
        return pulse

    def controls(mid, role_set):
        return [(f"in:{mid}:{name}", _signal_title(spec, by_id[mid], name))
                for name, rs in roles[mid].items() if rs & role_set]

    stops, resets, starts, latches = {}, {}, {}, {}
    for mid in by_id:
        stops[mid] = controls(mid, {"stop", "hmi_stop"}) + [(key, "аварийный стоп") for key in estops]
        resets[mid] = controls(mid, {"reset"})
        starts[mid] = [edge(key, desc) for key, desc in controls(mid, {"start", "hmi_start"})] if mid in run else []
        reset_pulses = [edge(key, desc) for key, desc in resets[mid]]
        faults = controls(mid, {"fault"})
        if faults:
            latch = latches[mid] = addr.take("M", f"fault:{mid}")
            lines = [("LD", latch, "самоблокировка аварии")]
            if reset_pulses:
                lines += [("LDI" if i == 0 else "ANI", pulse, "нет новой команды сброса")
                          for i, pulse in enumerate(reset_pulses)]
                lines += [contact("OR", key, desc) for key, desc in stops[mid]]
                lines.append(("ANB", "", "сброс только при отпущенных стопах"))
            else:
                notes.append(f"{mid}: входа сброса аварии нет — защёлка не сбрасывается программой")
            lines += [contact("OR", key, desc) for key, desc in faults]
            lines.append(("OUT", latch, f"{titles[mid]}: авария"))
            add(inputs_block, f"{titles[mid]} — авария (защёлка)", lines)

    def inhibits(mid, include_estops=True):
        lines = [contact("ANI", key, desc) for key, desc in stops[mid] + resets[mid]
                 if include_estops or key not in estops]
        if mid in latches:
            lines.append(("ANI", latches[mid], f"{titles[mid]}: защёлка аварии"))
        return lines

    def require(mid, other, rule):
        if mid not in run or other not in run:
            raise HawellError(f"{mid} / {other}: interlocks.{rule} — неизвестный механизм или нет выходов")

    hard = {mid: [] for mid in run}
    for mid, m in by_id.items():
        locks = m.get("interlocks", {})
        if not isinstance(locks, dict) or set(locks) - {"requires_running", "stops"}:
            raise HawellError(f"{mid}: неизвестная политика interlocks (requires_running / stops)")
        for rule, linked in locks.items():
            if not isinstance(linked, list) or not all(isinstance(x, str) and x for x in linked):
                raise HawellError(f"{mid}: interlocks.{rule} — список id механизмов")
            for other in linked:
                require(mid, other, rule)
                consumer, source = (mid, other) if rule == "requires_running" else (other, mid)
                if source not in hard[consumer]:
                    hard[consumer].append(source)

    # Preserve the old tail-first route admission (previous scan's Y), but also order output blocks so a stop
    # propagates through current Y in the same scan. Conflicting dependency orders require a different style.
    deps = {mid: list(linked) for mid, linked in hard.items()}
    membership = {mid: [] for mid in run}
    routes = []
    route_ids = set()
    for r in spec.get("routes") or []:
        if not isinstance(r, dict) or not _norm(r.get("id")):
            raise HawellError("маршрут без id")
        rid = _norm(r["id"])
        if rid in route_ids:
            raise HawellError(f"повторяющийся id маршрута {rid}")
        route_ids.add(rid)
        chain = r.get("mechanisms")
        if not isinstance(chain, list) or not chain or not all(isinstance(x, str) for x in chain):
            raise HawellError(f"маршрут {rid}: нужен непустой список id механизмов")
        if len(chain) != len(set(chain)):
            raise HawellError(f"маршрут {rid}: механизм повторяется")
        for mid in chain:
            if mid not in run:
                raise HawellError(f"маршрут {rid}: у {mid} нет выходов или механизма нет в спецификации")
        start, stop, active = [addr.take("M", f"route:{rid}:{key}") for key in ("start", "stop", "active")]
        title = f"Маршрут {r.get('title') or rid}"
        pulse = edge(f"route:{rid}:start", f"{title} — пуск с панели")
        members = []
        for mid, nxt in zip(chain, chain[1:] + [None]):
            if nxt and nxt not in deps[mid]:
                deps[mid].append(nxt)
            grant = addr.take("M", f"grant:{rid}:{mid}")
            members.append((mid, nxt, grant))
            membership[mid].append((nxt, grant))
        routes.append((title, pulse, stop, active, members))
        for key, address, label in (("start", start, "пуск"), ("stop", stop, "стоп"), ("active", active, "запущен")):
            io_rows.append({"id": f"{rid}.{key}", "address": address, "area": "M",
                            "role": "состояние" if key == "active" else "команда панели", "dir": "панель",
                            "comment": f"{title}: {label}"})

    pending = dict(deps)
    ordered = []
    while pending:
        ready = [mid for mid, required in pending.items() if all(x not in pending for x in required)]
        if not ready:
            raise HawellError(f"цикл в маршрутах / interlocks: {', '.join(pending)}")
        ordered.extend(ready)
        for mid in ready:
            del pending[mid]

    for title, pulse, stop, active, members in routes:
        lines = [("LD", pulse, "новый пуск с панели"), ("OR", active, "самоблокировка маршрута"),
                 ("ANI", stop, "стоп маршрута с панели")]
        lines += [contact("ANI", key, "аварийный стоп") for key in estops]
        chain_ids = {mid for mid, _, _ in members}
        for mid, nxt, grant in members:
            lines += inhibits(mid, include_estops=False)
            for other in dict.fromkeys(hard[mid] + ([nxt] if nxt else [])):
                if other not in chain_ids:
                    lines.append(("AND", run[other], f"внешняя блокировка: работает {other}"))
                    continue
                lines += [("LDI", grant, f"{titles[mid]} ещё не допущен"),
                          ("OR", run[other], f"работает {other}"),
                          ("ANB", "", "потеря разрешения останавливает маршрут")]
        add(routes_block, f"{title} — пуск/стоп, аварии механизмов", lines + [("OUT", active, "маршрут запущен")])
        for mid, nxt, grant in members:
            lines = [("LD", active, f"{title} запущен")]
            for other in dict.fromkeys(hard[mid] + ([nxt] if nxt else [])):
                lines.append(("AND", run[other], f"работает {other}"))
            add(routes_block, f"{titles[mid]} — допуск от {title}", lines + [("OUT", grant, "допущен")])

    for mid in ordered:
        block, title = blocks_by_id[mid], titles[mid]
        guard = inhibits(mid) + [("AND", run[x], f"блокировка: работает {x}") for x in hard[mid]]
        lines = []
        if starts[mid]:
            local = addr.take("M", f"local:{mid}")
            local_lines = [("LD" if i == 0 else "OR", pulse, "новый пуск") for i, pulse in enumerate(starts[mid])]
            local_lines += [("OR", local, "самоблокировка команды")]
            add(block, f"{title} — пуск по месту / HMI", local_lines + guard + [("OUT", local, "ручной пуск")])
            lines.append(("LD", local, "ручной пуск"))
        for nxt, grant in membership[mid]:
            branch = [("LD", grant, "пуск из маршрута")]
            if nxt:
                branch.append(("AND", run[nxt], f"работает следующий: {nxt}"))
            if lines:
                branch.append(("ORB", "", "или другой источник пуска"))
            lines += branch
        if not lines:
            notes.append(f"{mid}: нет входов пуска и маршрута — выход принудительно выключен")
            lines = [("LD", run[mid], "нет пуска"), ("ANI", run[mid], "нет пуска")]
        lines += guard
        if ticks[mid]:
            demand = addr.take("M", f"demand:{mid}")
            timer = addr.take("T", f"timer:{mid}:start")
            add(block, f"{title} — запрос пуска", lines + [("OUT", demand, "разрешён пуск")])
            add(block, f"{title} — задержка пуска {ticks[mid] / 10:g} с",
                [("LD", demand, "разрешён пуск"), ("TON", f"{timer}, K{ticks[mid]}, 100ms", "задержка пуска")])
            lines = [("LD", timer, "время вышло"), ("AND", demand, "запрос всё ещё разрешён")]
        add(block, f"{title} — пуск/стоп", lines + [("OUT", run[mid], f"{title}: работа")], _where(by_id[mid]))


def _where(mech: dict) -> str:
    return _comment(mech.get("src") or "")


def _signal_title(spec: dict, mech: dict, name: str, fault: bool = False) -> str:
    """Подпись сигнала: «Нория 1: лента — авария» — по имени поля, словами инженера."""
    russian = {"start": "пуск", "stop": "стоп", "local_stop": "местный стоп", "local_start": "местный пуск",
               "speed": "датчик скорости", "belt": "лента", "plug": "завал", "vfd_ready": "готовность ПЧ",
               "run": "работа", "reset": "сброс аварии", "hmi_start": "пуск с панели", "hmi_stop": "стоп с панели"}
    key = _norm(name)
    said = f"{_title(spec, mech)}: {russian.get(key, key)}"
    return f"{said} — авария" if fault else said


def _why(text: str) -> str:
    said = _comment(text)
    return f"   // {said}" if said else ""


def _line(ins: str, arg: str, why: str) -> str:
    """Одна инструкция: мнемоника, операнд, комментарий — колонками, чтобы файл читался глазами."""
    said = _comment(why)
    return f"{ins:<4}{arg:<9}" + (f"// {said}" if said else "")


# ---------------------------------------------------------------------------------------------------- запись файлов
def il_text(prog: dict) -> str:
    out = [f"// {prog['project']} — программа для Haiwell Happy списком инструкций (IL).",
           "// Адреса: X — входы, Y — выходы, M — внутренние реле, T — таймеры, V — регистры (числа десятичные).",
           "// Та же программа лежит рядом готовым проектом .gpc — его открывают в Haiwell Happy.",
           ""]
    for r in prog["rungs"]:
        out.append(f"// ---- Схема {r['n']}. {r['title']}" + (f"  ({r['comment']})" if r["comment"] else ""))
        out.extend(r["il"])
        out.append("")
    out.append("END")
    text = "\n".join(out) + "\n"
    if len(text.encode("utf-8")) > IL_MAX_BYTES:
        raise HawellError(f"программа больше {IL_MAX_BYTES} байт — разделите проект на части")
    return text


def ladder_text(prog: dict) -> str:
    """Лестница текстом: по ней собирают LD, если STL не подходит. Контакты `] [` — замыкающий, `] / [` — размыкающий."""
    out = [f"{prog['project']} — схема."]
    for r in prog["rungs"]:
        out.append("")
        out.append(f"Схема {r['n']}. {r['title']}")
        for kind, arg, why in r["ladder"]:
            if kind == "OUT":
                out.append(f"  |----------------------------------------------( ) {arg:<6} {why}")
            elif kind == "TON":
                out.append(f"  |-----------------------------------------[TON {arg}] {why}")
            elif kind in ("ANB", "ANDB", "ORB"):
                out.append(f"  +---[{kind}]--- {why}")
            elif kind in ("ANI", "LDI", "ORI"):
                out.append(f"  {'+' if kind == 'ORI' else '|'}---]/[--- {arg:<6} {why}")
            elif kind == "OR":
                out.append(f"  +---] [--- {arg:<6} {why}")
            else:
                out.append(f"  |---] [--- {arg:<6} {why}")
        out.append("  |")
    return "\n".join(out) + "\n"


def io_csv(prog: dict) -> str:
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";", lineterminator="\n")
    w.writerow(["адрес", "область", "сигнал", "направление", "роль", "комментарий"])
    for row in prog["io"]:
        w.writerow([row["address"], row["area"], row["id"], row["dir"], row["role"], row["comment"]])
    return buf.getvalue()


def comments_text(prog: dict) -> str:
    """Подписи компонентов в том виде, как их вводят в Haiwell Happy: `X0//пуск нории`.

    Руководство среды: комментарий ставится за компонентом через «//», а File → Import →
    Component comment table принимает «external comment file». Пишем по строке на сигнал —
    это снимает набор трёхсот подписей руками.
    """
    lines = []
    for row in prog["io"]:
        comment = (row.get("comment") or row.get("id") or "").strip()
        if comment:
            lines.append(f"{row['address']}//{comment}")
    return "\n".join(lines) + ("\n" if lines else "")


def _twin_said(cpu: str, twin: str) -> str:
    return (f"секция конфигурации процессора {cpu} взята с {twin}: в справочнике Happy их строки совпадают во "
            f"всём, кроме названия, своего проекта на {cpu} нет. В Haiwell Happy это не проверялось — после "
            f"открытия сверьте модель и порты в Hardware configuration")


def _hw_notes(modules: list) -> list:
    """Что сказать о контроллере до записи: чего .gpc не примет и что в нём взято с похожего процессора."""
    if not modules:
        return []
    why = gpchw.unsupported(modules)
    if why:
        return ["проект .gpc под этот контроллер не запишется — hawell_export остановится: " + "; ".join(why)]
    twin = gpchw.cpu_twin(modules[0]["name"])
    return [_twin_said(modules[0]["name"], twin)] if twin else []


def _hardware(modules: list):
    """Секция конфигурации под контроллер объекта. Контроллер, для которого её нечем записать, — одна ошибка со
    списком моделей, а не проект под другой процессор."""
    try:
        return gpchw.build_s1(modules)
    except gpchw.HardwareError as exc:
        raise HawellError(str(exc)) from exc


def _hw_said(prog: dict) -> str:
    mods = prog.get("modules") or []
    if not mods:
        return "выбрать контроллер и модули, которые стоят на объекте (в файле — шаблон AC10S0R)."
    cpu = mods[0]["name"]
    twin = gpchw.cpu_twin(cpu)
    rest = ", ".join(f"{m['name']} (X{m['first_x']}…, Y{m['first_y']}…)" for m in mods[1:])
    return (f"контроллер {cpu} уже в проекте" + (f" (секция взята с {twin}, сверить модель и порты)" if twin else "")
            + (f"; добавить модули по порядку: {rest}." if rest else "."))


def readme_text(prog: dict) -> str:
    areas = {}
    for row in prog["io"]:
        areas[row["area"]] = areas.get(row["area"], 0) + 1
    said = ", ".join(f"{k} — {n}" for k, n in sorted(areas.items()))
    return f"""{prog['project']} — программа для Haiwell Happy

Что в папке:
  {gpc_name(prog)}  проект Haiwell Happy: программа, подписи адресов, заголовки сетей — основной файл
  program.il    та же программа списком инструкций: читать и сравнивать в диффе
  program.ld.txt лестница текстом, чтобы сверять глазами
  io.csv        таблица сигналов и адресов ({said or 'пусто'})
  comments.txt  подписи компонентов (они уже есть в .gpc; файл — для сверки)
  README.txt    этот файл

Что сделать в Haiwell Happy:
  1. File → Open → {gpc_name(prog)}. Программа — блоки по механизмам в «Main program», подписи под контактами.
  2. Hardware configuration: {_hw_said(prog)}
  3. Сверить монтаж, полярность, начальные значения и неретентность рабочих M/T; скомпилировать в Happy.
  4. Проверить остановы, сброс, отключение питания и таймеры на разрешённом испытательном стенде.
     Этот экспорт и обратное чтение .gpc не подтверждают компиляцию и не разрешают загрузку на рабочий ПЛК.

Важно:
  · При явном start_delay_s выход разрешается только после TON (100 мс), пока сохраняется запрос пуска.
  · Программный estop не заменяет аппаратную цепь аварийного останова.
  · Адреса входов и выходов: каналы из спецификации — как есть, остальные выданы по порядку на свободные
    каналы модулей — их надо свести с монтажом (какой провод куда); это делает инженер на объекте.

Замечания по спецификации:
{chr(10).join('  · ' + n for n in prog['notes']) if prog['notes'] else '  · нет'}
"""


_ALIASES = {"ANI": "ANDI", "ANB": "ANDB"}


def _canon(line) -> str:
    """Строка IL в одном виде для сравнения: без комментария, пробелы и запятые по одному, синонимы — к одному имени."""
    code = " ".join(str(line).split("//")[0].replace(",", ", ").split()).replace(" ,", ",").upper()
    head, _, rest = code.partition(" ")
    return (_ALIASES.get(head, head) + (" " + rest if rest else "")) if code else ""


def gpc_name(prog: dict) -> str:
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", str(prog["project"])).strip(" .") or "project"
    return name[:80] + GPC_SUFFIX


def networks(prog: dict) -> list:
    """Сети программы для gpcprog: по сети на схему, строки IL без комментариев."""
    return [_net(r) for r in prog["rungs"]]


def _net(r: dict) -> list:
    return [line.split("//")[0].strip() for line in r["il"] if line.split("//")[0].strip()]


def blocks(prog: dict) -> list:
    """Основные блоки проекта в порядке выполнения: защиты, маршруты, блоки приводов."""
    out, by_name = [], {}
    for r in prog["rungs"]:
        name = str(r.get("block") or "MAIN")[:60]
        if name not in by_name:
            by_name[name] = {"name": name, "networks": [], "network_comments": {}}
            out.append(by_name[name])
        b = by_name[name]
        b["networks"].append(_net(r))
        b["network_comments"][len(b["networks"])] = r["title"]
    return out


def gpc_bytes(prog: dict) -> bytes:
    """Write native LD and verify its decoded block/network order before an export can publish it."""
    comments = {row["address"]: row["comment"] or row["id"] for row in prog["io"] if row.get("address")}
    s1 = _hardware(prog.get("modules") or [])
    plan = blocks(prog)
    try:
        data = gpcprog.build_project(plan, project=str(prog["project"])[:120], comments=comments, s1=s1)
        decoded = gpcprog.read(data)
    except ValueError as exc:
        raise HawellError(f"программа не укладывается в .gpc: {exc}") from exc
    if not decoded["complete"]:
        raise HawellError(f"неполное обратное чтение сгенерированного .gpc: {decoded.get('problem', '')}")
    def signature(items):
        return [(b["name"], b.get("kind", "main"), [[_canon(line) for line in net] for net in b["networks"]])
                for b in items]

    actual = signature(decoded["blocks"])
    actual_order = [net for _, _, nets in actual for net in nets]
    if (actual != signature(plan)
            or actual_order != [[_canon(line) for line in net] for net in networks(prog)]):
        raise HawellError("порядок блоков или сети в сгенерированном .gpc не совпали с IL")
    return data


UNIT_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,31}$")


def _folder(out_dir, unit=None) -> pathlib.Path:
    """hawell/ проекта; у шкафа объекта из нескольких (unit PLC2) — своя папка hawell/PLC2."""
    folder = pathlib.Path(str(out_dir)) / FOLDER
    unit = str(unit or "").strip()
    if not unit:
        return folder
    if not UNIT_RE.match(unit):
        raise HawellError(f"unit — id шкафа (PLC1, PLC2…), а не «{unit}»")
    return folder / unit


def read_program_spec(spec_file, out_dir=None, unit=None):
    """Read once and enforce source ownership before using a managed project's spec."""
    spec_path = pathlib.Path(str(spec_file))
    if not spec_path.is_file():
        raise HawellError(f"нет файла спецификации: {spec_path} (его делает plc_spec)")
    try:
        spec = json.loads(spec_path.read_text(encoding="utf-8-sig"))
    except ValueError as exc:
        raise HawellError(f"спецификация не читается как JSON: {exc}") from exc
    roots = set()
    for path in (spec_path, out_dir):
        if not path:
            continue
        for candidate in {pathlib.Path(os.path.abspath(path)), pathlib.Path(path).resolve()}:
            roots.update(root for root in (candidate, *candidate.parents)
                         if os.path.lexists(root / "_work/drawing/plc-intake.json"))
    marked = isinstance(spec, dict) and "source_ownership" in spec
    if not roots and not marked:
        return spec
    if len(roots) != 1:
        raise HawellError("укажите исходный проект PLC: не найдена единственная папка приёма документов")
    root, = roots
    plc_kit = pathlib.Path(__file__).resolve().parent.parent / "plc-kit"
    if not (plc_kit / "plcspec.py").is_file():
        raise HawellError("для проверки принадлежности PLC установите или обновите соседний пакет plc-kit")
    sys.path.insert(0, str(plc_kit))
    try:
        from plcspec import FILE, UNIT, SpecError, require_source_ownership
        from plcintake import IntakeError, require_ownership_ready
    except ImportError as exc:
        raise HawellError("для проверки принадлежности PLC установите или обновите соседний пакет plc-kit") from exc
    finally:
        sys.path.remove(str(plc_kit))
    try:
        canonical = spec_path.resolve()
        inferred = None
        suffix = ".spec.json"
        if canonical.parent == (root / FILE).parent and canonical.name.endswith(suffix):
            candidate = canonical.name[:-len(suffix)]
            if canonical != root / FILE and UNIT.fullmatch(candidate):
                inferred = candidate
        require_ownership_ready(root, inferred)
        if canonical != root / FILE and inferred is None:
            raise SpecError("для выбранного PLC нужен файл из _work/spec исходного проекта")
        if inferred and unit and inferred.casefold() != str(unit).casefold():
            raise SpecError("unit не соответствует файлу спецификации PLC")
        if not isinstance(spec, dict):
            raise SpecError("спецификация должна быть объектом JSON")
        require_source_ownership(root, inferred, spec)
        if not marked:
            raise SpecError("создайте спецификацию PLC с актуальной ревизией через plc_spec_new")
        if unit and spec["source_ownership"]["unit"].casefold() != str(unit).casefold():
            raise SpecError("unit не соответствует подтверждённой принадлежности спецификации PLC")
    except (IntakeError, SpecError, OSError) as exc:
        raise HawellError(str(exc)) from exc
    # The legacy initializer is not a reviewed Haiwell LD adapter.
    raise HawellError("Генерация согласованного поведения PLC для Haiwell Happy (LD) пока недоступна.")


def export(spec_file, out_dir, unit=None) -> dict:
    """Пишет папку hawell/ из спецификации проекта (у шкафа unit — hawell/<unit>/)."""
    spec = read_program_spec(spec_file, out_dir, unit)
    spec_name = pathlib.Path(str(spec_file)).resolve().name
    if "source_ownership" in spec and spec_name != "project.spec.json":
        unit = spec["source_ownership"]["unit"]
    folder = _folder(out_dir, unit)
    prog = build(spec)
    project = gpc_bytes(prog)
    folder.mkdir(parents=True, exist_ok=True)
    files = {"program.il": il_text(prog), "program.ld.txt": ladder_text(prog), "io.csv": io_csv(prog),
             "comments.txt": comments_text(prog), "README.txt": readme_text(prog)}
    written = []
    (folder / gpc_name(prog)).write_bytes(project)
    written.append(str(folder / gpc_name(prog)))
    for name, text in files.items():
        with open(folder / name, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        written.append(str(folder / name))
    return {"ok": True, "folder": str(folder), "gpc": str(folder / gpc_name(prog)), "files": written,
            "rungs": len(prog["rungs"]), "io": len(prog["io"]), "addresses": prog["addresses"],
            "notes": prog["notes"]}


def read_export(out_dir, unit=None) -> dict:
    """Обратное чтение того, что записали: адреса и сигналы из io.csv — чтобы проверить, что файл читается."""
    folder = _folder(out_dir, unit)
    csv_file = folder / "io.csv"
    if not csv_file.is_file():
        raise HawellError(f"нет {csv_file}: сначала haw_export")
    rows = []
    with open(csv_file, encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f, delimiter=";"):
            rows.append(row)
    seen = {}
    for row in rows:
        address = row.get("адрес") or ""
        if not re.fullmatch(r"[XYMTCV]\d{1,5}", address):
            raise HawellError(f"адрес не по правилам Haiwell: {address!r} у сигнала {row.get('сигнал')}")
        if address in seen:
            raise HawellError(f"адрес {address} у двух сигналов: {seen[address]} и {row.get('сигнал')}")
        seen[address] = row.get("сигнал")
    il = (folder / "program.il").read_text(encoding="utf-8") if (folder / "program.il").is_file() else ""
    unknown = [line for line in il.splitlines()
               if line and not line.startswith("//") and line.split()[0] not in INSTRUCTIONS]
    result = {"folder": str(folder), "signals": len(rows), "addresses": seen, "il_lines": len(il.splitlines()),
              "unknown_instructions": unknown[:10]}
    projects = sorted(folder.glob("*" + GPC_SUFFIX))
    if projects:
        back = gpcprog.read(projects[0].read_bytes())
        il_nets, cur = [], None
        for line in il.splitlines():
            code = line.split("//")[0].strip()
            if line.startswith("// ---- Схема"):
                cur = []
                il_nets.append(cur)
            elif code and code != "END" and cur is not None:
                cur.append(_canon(code))
        gpc_nets = [n for b in back["blocks"] for n in b["networks"]]
        norm = [[_canon(x) for x in n] for n in gpc_nets]
        result["gpc"] = {"file": str(projects[0]), "networks": len(gpc_nets), "comments": len(back["comments"]),
                         "matches_il": back["complete"] and norm == il_nets}
    return result


def models(text: str) -> dict:
    """Модели Haiwell в тексте (ТЗ, спецификация, перечень оборудования): процессор, модули, их каналы и адреса."""
    found = gpchw.find_models(text)
    if not found:
        return {"haiwell": False, "found": [],
                "note": "моделей Haiwell в тексте нет — это другая марка (см. asutp-kb references/platforms.md)"}
    cpu = found[0] if found[0]["kind"] == "cpu" else None
    plan = gpchw.plan(found) if cpu else []
    line = " + ".join((f"{m['count']}×{m['name']}" if m["count"] > 1 else m["name"]) for m in found)
    why = gpchw.unsupported(plan) if cpu else []
    twin = gpchw.cpu_twin(cpu["name"]) if cpu else None
    return {"haiwell": True, "environment": "Haiwell Happy", "language": LANGUAGE, "found": found,
            "controller": f"Haiwell {line}", "plan": plan,
            "inputs": sum(m["di"] for m in plan), "outputs": sum(m["do"] for m in plan),
            "controller_model_in_project": bool(cpu and gpchw.cpu_base(cpu["name"])),
            "unsupported": why, "hardware_from": twin,
            "note": ("процессор первым — адреса X/Y модулей посчитаны; строку controller запишите в "
                     "project.controller спецификации"
                     + ("; проект .gpc под этот состав не запишется: " + "; ".join(why) if why else "")
                     + ("; " + _twin_said(cpu["name"], twin) if twin and not why else "") if cpu else
                     "процессора среди найденного нет (первым должен идти CPU: T60S0T, AT16S0T …) — "
                     "спросите инженера, какой контроллер")}


def write(path, nets=None, *, project=None, comments=None, network_comments=None, overwrite=False, blocks=None,
          controller=None) -> dict:
    """.gpc из сетей IL (один блок MAIN) или из блоков [{name, networks, network_comments}]; controller — строка
    с моделями Haiwell («T60S0T + H40DI»): проект под этот контроллер. Файл сразу читается обратно и сверяется."""
    if not isinstance(overwrite, bool):
        raise HawellError("overwrite должен быть true или false (JSON boolean)")
    p = pathlib.Path(str(path))
    if p.suffix.lower() != GPC_SUFFIX:
        raise HawellError(f"файл проекта Haiwell — .gpc, а не {p.suffix or 'без расширения'}: {p}")
    if p.exists() and not overwrite:
        raise HawellError(f"файл уже есть: {p} (overwrite: true, чтобы перезаписать)")
    if blocks is None:
        if not isinstance(nets, list) or not all(isinstance(n, list) for n in nets):
            raise HawellError("networks — список сетей, сеть — список строк IL")
        blocks = [{"name": "MAIN", "networks": nets, "network_comments": network_comments or {}}]
    if not isinstance(blocks, list) or not all(isinstance(b, dict) and isinstance(b.get("networks"), list)
                                               for b in blocks):
        raise HawellError("blocks — список блоков {name, networks, network_comments}")
    blocks = [{"name": str(b.get("name") or f"BLOCK{i}"), "networks": b["networks"],
               "network_comments": {int(k): v for k, v in (b.get("network_comments") or {}).items()}}
              for i, b in enumerate(blocks, 1)]
    plan = []
    if controller:
        found = gpchw.find_models(str(controller))
        if not found or found[0]["kind"] != "cpu":
            raise HawellError(f"в «{controller}» нет процессора Haiwell первым (T60S0T, AT16S0T …)")
        plan = gpchw.plan(found)
    s1 = _hardware(plan)
    try:
        data = gpcprog.build_project([dict(b) for b in blocks], project=str(project or p.stem)[:120],
                                     comments=comments or {}, s1=s1)
    except (gpcprog.ProgramError, ValueError) as exc:
        raise HawellError(str(exc)) from exc
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data)
    back = gpcprog.read(data)

    def norm(net):
        return [c for c in (_canon(x) for x in net) if c and c != "END"]
    same = [[norm(n) for n in b["networks"]] for b in back["blocks"]] == \
        [[norm(n) for n in b["networks"]] for b in blocks]
    mods = back.get("modules") or []
    return {"ok": True, "path": str(p), "size": len(data), "blocks": len(blocks),
            "networks": sum(len(b["networks"]) for b in blocks), "comments": len(back["comments"]),
            "controller": mods[0]["name"] if mods else "", "read_back_matches": same}
