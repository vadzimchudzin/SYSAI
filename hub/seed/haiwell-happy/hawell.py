"""Проект Haiwell Happy: программа из спецификации — сразу файлом `.gpc`, который открывает Haiwell Happy.

`.gpc` разобран (docs/opo/HAIWELL_GPC_FORMAT.md): контейнер из секций блоками по 64 байта с CRC-16/MODBUS, программа —
поток инструкций (коды из Instruction_EN.lst самой среды), раскладка сетей и подписи — zlib. Чтение и запись — gpc.py
(контейнер) и gpcprog.py (программа). Проверено в Haiwell Happy V2.2.13: записанные файлы открываются и рисуются
той же лестницей.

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
INSTRUCTIONS = ("LD", "LDI", "AND", "ANI", "OR", "ORI", "ORB", "OUT", "SET", "RST", "TON", "TOF", "END")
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


def _faults(spec: dict, mech: dict) -> list:
    kind = _kinds(spec).get(str(mech.get("type") or "")) or {}
    return [str(x) for x in (kind.get("faults") or [])]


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
    """«X12», «PLC.Y3», «!X5» (нормально замкнутый) -> ("X12", nc); иначе None (канал Schneider, пустой…)."""
    m = _XY.match(str(channel or "").strip())
    return (f"{m.group(2).upper()}{int(m.group(3))}", bool(m.group(1))) if m else None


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
                got = _xy(ch)
                key = f"{side}:{m['id']}:{_norm(name)}"
                if str(ch or "").strip().startswith("!"):   # нормально замкнутый — и у канала Schneider («!DI.I9»)
                    nc.add(key)
                if got and got[0][:1] == area:
                    addr.reserve(key, got[0])
    for sig in spec.get("signals") or []:
        if isinstance(sig, dict) and sig.get("id") and str(sig.get("dir") or "") == "in":
            got = _xy(sig.get("channel"))
            if str(sig.get("channel") or "").strip().startswith("!"):
                nc.add(f"signal:{_norm(sig['id'])}")
            if got and got[0][:1] == "X":
                addr.reserve(f"signal:{_norm(sig['id'])}", got[0])

    # Входы: сначала каналы механизмов, потом отдельные сигналы спецификации — чтобы адреса не зависели от порядка
    # разделов в файле.
    for m in mechs:
        for name, ch in (m.get("in") or {}).items():
            addr.take("X", f"in:{m['id']}:{_norm(name)}")
    for sig in spec.get("signals") or []:
        if isinstance(sig, dict) and str(sig.get("dir") or "") == "in" and sig.get("id"):
            addr.take("X", f"signal:{_norm(sig['id'])}")
    for m in mechs:
        for name, ch in (m.get("out") or {}).items():
            addr.take("Y", f"out:{m['id']}:{_norm(name)}")

    # Аварийный стоп объекта (сигнал с role: estop) снимает всё; маршруты (routes) — пуск от конца потока к началу:
    # механизм маршрута включается, когда маршрут запущен и следующий по потоку уже работает. Команды маршрута
    # (пуск, стоп) пишет панель в реле M — их адреса в io.csv, ту же карту задать на панели (Modbus).
    estops = [f"signal:{_norm(sig['id'])}" for sig in spec.get("signals") or []
              if isinstance(sig, dict) and sig.get("id") and str(sig.get("role") or "") == "estop"
              and f"signal:{_norm(sig['id'])}" in addr.by_signal]
    known = {str(m["id"]) for m in mechs}
    routes = []
    for r in spec.get("routes") or []:
        if not isinstance(r, dict) or not r.get("id"):
            continue
        chain = [str(x) for x in r.get("mechanisms") or [] if str(x) in known]
        lost = [str(x) for x in r.get("mechanisms") or [] if str(x) not in known]
        if lost:   # короче цепочка — механизм пошёл бы, не дождавшись того, кто ниже по потоку
            raise HawellError(f"маршрут {r['id']}: механизмов {', '.join(lost)} нет в спецификации — исправьте "
                              "маршрут или добавьте механизм")
        if not chain:
            continue
        rid = _norm(r["id"])
        routes.append({"id": rid, "title": str(r.get("title") or r["id"]), "chain": chain,
                       "start": addr.take("M", f"route:{rid}:start"), "stop": addr.take("M", f"route:{rid}:stop"),
                       "active": addr.take("M", f"route:{rid}:active")})
    def _run_out(mid):
        """Выход, которым механизм работает: «run», а нет его — первый выход механизма (как и в схеме пуска)."""
        return addr.by_signal.get(f"out:{mid}:run") or next(
            (addr.by_signal[k] for k in addr.by_signal if k.startswith(f"out:{mid}:")), None)

    for r in routes:
        dead = [mid for mid in r["chain"] if not _run_out(mid)]
        if dead:
            raise HawellError(f"маршрут {r['id']}: у {', '.join(dead)} нет выходов (out) — по маршруту нельзя "
                              "проверить, что механизм работает; добавьте выход или уберите его из маршрута")
    in_route = {}
    for r in routes:
        for mid in r["chain"]:
            in_route.setdefault(mid, []).append(r)
    route_en = {mid: addr.take("M", f"route_en:{mid}") for mid in in_route}

    def _estop_lines():
        out = []
        for key in estops:
            ins = "AND" if key in nc else "ANI"
            out.append((ins, addr.by_signal[key], "аварийный стоп"))
        return out

    for m in mechs:
        mid, title = str(m["id"]), _title(spec, m)
        ins = m.get("in") or {}
        outs = m.get("out") or {}
        faults = _faults(spec, m)
        for name in ins:
            key = f"in:{mid}:{_norm(name)}"
            role = "авария" if _norm(name) in faults else "вход"
            io_rows.append({"id": f"{mid}.{_norm(name)}", "address": addr.by_signal[key],
                            "area": addr.by_signal[key][:1], "role": role, "dir": "вход",
                            "comment": _comment(_signal_title(spec, m, name))})
        for name in outs:
            key = f"out:{mid}:{_norm(name)}"
            io_rows.append({"id": f"{mid}.{_norm(name)}", "address": addr.by_signal[key],
                            "area": addr.by_signal[key][:1], "role": "выход", "dir": "выход",
                            "comment": _comment(_signal_title(spec, m, name))})
        run = _run_out(mid)
        if not run:
            notes.append(f"{mid}: у механизма нет выходов (out) — нечего включать, схема не собрана")
            continue
        mem_run = addr.take("M", f"state:{mid}:run")          # «механизм включён»
        run_lines, ladder = [], []
        start_keys = [k for k in ins if k in ("start", "local_start")]
        stop_keys = [k for k in ins if k in ("stop", "local_stop")]
        fault_keys = [k for k in ins if _norm(k) in faults]
        if not start_keys:
            notes.append(f"{mid}: нет входа пуска (start/local_start) — включение только из маршрута, "
                         "схема собрана по общему пуску маршрута")
        first = True
        def op(ins, k):   # нормально замкнутый вход («!» в канале): контакт наоборот
            return _FLIP[ins] if f"in:{mid}:{_norm(k)}" in nc else ins

        if start_keys and mid in route_en:
            # и кнопки по месту, и маршрут: кнопки держат своё реле, выход — реле ИЛИ маршрут. Самоблокировка
            # выходом держала бы механизм и после стопа маршрута.
            local = addr.take("M", f"local:{mid}")
            loc = []
            for k in start_keys:
                loc.append((op("LD" if first else "OR", k), addr.by_signal[f"in:{mid}:{_norm(k)}"],
                            _signal_title(spec, m, k)))
                first = False
            loc.append(("OR", local, f"{title}: пуск по месту держится"))
            # стоп, авария и аварийный стоп снимают и реле: иначе после аварии механизм пошёл бы сам
            for k in fault_keys + [k for k in stop_keys if k not in fault_keys]:
                loc.append((op("ANI", k), addr.by_signal[f"in:{mid}:{_norm(k)}"],
                            _signal_title(spec, m, k, fault=_norm(k) in faults)))
            loc += _estop_lines()
            loc.append(("OUT", local, f"{title}: пущен по месту"))
            rungs.append({"n": len(rungs) + 1, "block": title, "title": f"{title} — пуск по месту",
                          "il": [_line(*x) for x in loc], "ladder": loc, "comment": _where(m)})
            run_lines += [_line("LD", local, f"{title}: пущен по месту"),
                          _line("OR", route_en[mid], f"{title}: включение из маршрута")]
            ladder += [("LD", local, f"{title}: пущен по месту"),
                       ("OR", route_en[mid], f"{title}: включение из маршрута")]
        else:
            for k in start_keys:
                a = addr.by_signal[f"in:{mid}:{_norm(k)}"]
                run_lines.append(_line(op("LD" if first else "OR", k), a, _signal_title(spec, m, k)))
                ladder.append((op("LD" if first else "OR", k), a, _signal_title(spec, m, k)))
                first = False
            if not first:  # самоблокировка: выход держит себя сам
                run_lines.append(_line("OR", run, f"{title}: самоблокировка"))
                ladder.append(("OR", run, f"{title}: самоблокировка"))
            else:  # ни одного пуска: включаем по внутреннему реле, которое ставит маршрут; сеть начинается с LD
                en = route_en.get(mid, mem_run)
                if mid not in route_en:
                    notes.append(f"{mid}: нет ни входа пуска, ни маршрута с этим механизмом — включить его нечем")
                run_lines.append(_line("LD", en, f"{title}: включение из маршрута"))
                ladder.append(("LD", en, f"{title}: включение из маршрута"))
        for other in ((m.get("interlocks") or {}).get("requires_running") or []):
            y = _run_out(other)
            if y:
                run_lines.append(_line("AND", y, f"блокировка: работает {other}"))
                ladder.append(("AND", y, f"блокировка: работает {other}"))
            else:   # без блокировки механизм пошёл бы, не дождавшись того, от кого зависит
                raise HawellError(f"{mid}: блокировка по {other} — механизма {other} нет или у него нет выходов; "
                                  "исправьте interlocks.requires_running")
        for ins_, a, why in _estop_lines():
            run_lines.append(_line(ins_, a, why))
            ladder.append((ins_, a, why))
        for k in fault_keys + [k for k in stop_keys if k not in fault_keys]:
            a = addr.by_signal[f"in:{mid}:{_norm(k)}"]
            if _norm(k) in faults:
                run_lines.append(_line(op("ANI", k), a, _signal_title(spec, m, k, fault=True)))
                ladder.append((op("ANI", k), a, _signal_title(spec, m, k, fault=True)))
            else:
                run_lines.append(_line(op("ANI", k), a, _signal_title(spec, m, k)))
                ladder.append((op("ANI", k), a, _signal_title(spec, m, k)))
        run_lines.append(_line("OUT", run, f"{title}: работа"))
        ladder.append(("OUT", run, f"{title}: работа"))
        rungs.append({"n": len(rungs) + 1, "block": title, "title": f"{title} — пуск/стоп", "il": run_lines, "ladder": ladder,
                      "comment": _where(m)})

        delay = _delay_s(m)
        if delay:
            t = addr.take("T", f"timer:{mid}:start")
            k = max(1, min(32767, int(round(delay * 10))))
            pt = f"K{k}, 100ms"
            rungs.append({"n": len(rungs) + 1, "block": title, "title": f"{title} — задержка пуска {delay:g} с",
                          "il": [_line("LD", run, f"{title}: пошёл"),
                                 _line("TON", f"{t}, {pt}", f"задержка {delay:g} с: {k} × 100 мс")],
                          "ladder": [("LD", run, f"{title}: пошёл"), ("TON", f"{t}, {pt}", f"задержка {delay:g} с")],
                          "comment": f"время {k} × 100 мс"})
            rungs.append({"n": len(rungs) + 1, "block": title, "title": f"{title} — работает после задержки",
                          "il": [_line("LD", t, f"{title}: время вышло"),
                                 _line("OUT", mem_run, f"{title}: работает после задержки")],
                          "ladder": [("LD", t, "время вышло"), ("OUT", mem_run, f"{title}: работает")],
                          "comment": ""})
        pulses = [k for k in ins if _norm(k) == "speed"]
        if pulses:
            notes.append(f"{mid}: датчик скорости ({addr.by_signal['in:' + mid + ':speed']}) в этой схеме не "
                         "участвует — контроль вращения и завал делаются защитой по месту или в маршруте")
        if fault_keys:
            latch = addr.take("M", f"fault:{mid}")
            reset = addr.by_signal.get(f"in:{mid}:reset")
            latch_il = [_line(op("LD", fault_keys[0]), addr.by_signal["in:" + mid + ":" + _norm(fault_keys[0])],
                              _signal_title(spec, m, fault_keys[0], fault=True)),
                        _line("OR", latch, "самоблокировка аварии")]
            latch_ld = [(op("LD", fault_keys[0]), addr.by_signal["in:" + mid + ":" + _norm(fault_keys[0])],
                         _signal_title(spec, m, fault_keys[0], fault=True)),
                        ("OR", latch, "самоблокировка аварии")]
            if reset:
                latch_il.append(_line(op("ANI", "reset"), reset, "сброс аварии оператором"))
                latch_ld.append((op("ANI", "reset"), reset, "сброс аварии оператором"))
            else:
                notes.append(f"{mid}: входа сброса аварии (reset) нет — авария держится до перезапуска программы, "
                             "кнопку сброса стоит завести в спецификации")
            latch_il.append(_line("OUT", latch, f"{title}: авария"))
            latch_ld.append(("OUT", latch, f"{title}: авария"))
            rungs.append({"n": len(rungs) + 1, "block": title, "title": f"{title} — авария (защёлка)", "il": latch_il,
                          "ladder": latch_ld,
                          "comment": "снять аварию — кнопкой сброса" if reset else "сброс не заведён"})

    for r in routes:
        title = f"Маршрут {r['title']}"
        lines = [("LD", r["start"], "пуск маршрута с панели"), ("OR", r["active"], "самоблокировка маршрута"),
                 ("ANI", r["stop"], "стоп маршрута с панели")] + _estop_lines()
        for mid in r["chain"]:
            m = next(x for x in mechs if str(x["id"]) == mid)
            for k in (m.get("in") or {}):   # авария или стоп любого механизма снимает маршрут: без нового пуска
                if _norm(k) in _faults(spec, m) or k in ("stop", "local_stop"):
                    key = f"in:{mid}:{_norm(k)}"
                    lines.append(("AND" if key in nc else "ANI", addr.by_signal[key],
                                  _signal_title(spec, m, k, fault=_norm(k) in _faults(spec, m))))
        lines.append(("OUT", r["active"], f"{title}: запущен"))
        rungs.append({"n": len(rungs) + 1, "block": "Маршруты", "title": f"{title} — пуск/стоп, аварии механизмов",
                      "il": [_line(*x) for x in lines], "ladder": lines, "comment": "команды пишет панель"})
        io_rows += [{"id": f"{r['id']}.start", "address": r["start"], "area": "M", "role": "команда панели",
                     "dir": "панель", "comment": _comment(f"{r['title']}: пуск")},
                    {"id": f"{r['id']}.stop", "address": r["stop"], "area": "M", "role": "команда панели",
                     "dir": "панель", "comment": _comment(f"{r['title']}: стоп")},
                    {"id": f"{r['id']}.active", "address": r["active"], "area": "M", "role": "состояние",
                     "dir": "панель", "comment": _comment(f"{r['title']}: запущен")}]
    for mid, rs in in_route.items():
        m = next(x for x in mechs if str(x["id"]) == mid)
        lines = []
        for j, r in enumerate(rs):   # пуск от конца потока: следующий по маршруту механизм уже работает
            i = r["chain"].index(mid)
            nxt = r["chain"][i + 1] if i + 1 < len(r["chain"]) else None
            y = _run_out(nxt) if nxt else None
            lines.append(("LD", r["active"], f"маршрут {r['title']} запущен"))
            if y:
                lines.append(("AND", y, f"работает следующий: {nxt}"))
            if j:
                lines.append(("ORB", "", "или другой маршрут"))
        lines.append(("OUT", route_en[mid], f"{_title(spec, m)}: включение из маршрута"))
        rungs.append({"n": len(rungs) + 1, "block": "Маршруты", "title": f"{_title(spec, m)} — от маршрутов",
                      "il": [_line(a, b, c) for a, b, c in lines], "ladder": lines,
                      "comment": "пуск от конца потока к началу"})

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


def _where(mech: dict) -> str:
    return _comment(mech.get("src") or "")


def _delay_s(mech: dict) -> float:
    for name, value in (mech.get("params") or {}).items():
        if str(name).endswith("_delay_s"):
            try:
                return max(0.0, float(value))
            except (TypeError, ValueError):
                return 0.0
    return 0.0


def _signal_title(spec: dict, mech: dict, name: str, fault: bool = False) -> str:
    """Подпись сигнала: «Нория 1: лента — авария» — по имени поля, словами инженера."""
    russian = {"start": "пуск", "stop": "стоп", "local_stop": "местный стоп", "local_start": "местный пуск",
               "speed": "датчик скорости", "belt": "лента", "plug": "завал", "vfd_ready": "готовность ПЧ",
               "run": "работа", "reset": "сброс аварии", "hmi_start": "пуск с панели"}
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
            elif kind == "ANI":
                out.append(f"  |---]/[--- {arg:<6} {why}")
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
  3. Проверка: компиляция. Ошибок быть не должно; замечания — по строкам, которые Haiwell покажет.
  4. Сохранить (File → Save) и записать в контроллер (On-line control PLC).

Важно:
  · Задержки пуска — таймеры TON с базой 100 мс и уставкой-константой (значение в заголовке сети).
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
    """Блоки проекта: по блоку на механизм, как в проектах объектов (ЕФБШ-600.01 — 63 блока), в порядке
    спецификации; заголовок сети — название схемы."""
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
    """Проект .gpc: программа, подписи адресов из io, заголовки сетей из названий схем."""
    comments = {row["address"]: row["comment"] or row["id"] for row in prog["io"] if row.get("address")}
    s1 = _hardware(prog.get("modules") or [])
    try:
        return gpcprog.build_project(blocks(prog), project=str(prog["project"])[:120], comments=comments, s1=s1)
    except (gpcprog.ProgramError, ValueError) as exc:
        raise HawellError(f"программа не укладывается в .gpc: {exc}") from exc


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


def export(spec_file, out_dir, unit=None) -> dict:
    """Пишет папку hawell/ из спецификации проекта (у шкафа unit — hawell/<unit>/). Возвращает, что записано и с
    какими замечаниями."""
    spec_path = pathlib.Path(str(spec_file))
    if not spec_path.is_file():
        raise HawellError(f"нет файла спецификации: {spec_path} (его делает plc_spec)")
    try:
        spec = json.loads(spec_path.read_text(encoding="utf-8-sig"))
    except ValueError as exc:
        raise HawellError(f"спецификация не читается как JSON: {exc}") from exc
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
                         "matches_il": norm == il_nets}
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
