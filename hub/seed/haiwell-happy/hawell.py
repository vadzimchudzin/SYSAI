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
import zlib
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

MAGIC = b"\xb0\xb0HaiWell"
LANGUAGE = "LD"
FOLDER = "hawell"
IL_MAX_BYTES = 1_000_000

# Инструкции, которые этот инструмент пишет (все — из руководства Haiwell Happy, «Instruction set»).
INSTRUCTIONS = ("LD", "LDI", "AND", "ANI", "OR", "ORI", "OUT", "SET", "RST", "TON", "TOF", "END")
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
               "networks": len(b["networks"]), "program": b["networks"]} for b in prog["blocks"]]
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
    """Адреса Haiwell: X входы, Y выходы, M внутренние, T таймеры, C счётчики, V регистры. Номера десятичные,
    выдаются по порядку — повторный экспорт даёт тот же файл."""

    def __init__(self):
        self.used = {"X": 0, "Y": 0, "M": 0, "T": 0, "C": 0, "V": 0}
        self.by_signal = {}

    def take(self, area: str, key: str) -> str:
        if area not in self.used:
            raise HawellError(f"нет области адресов {area}")
        if key in self.by_signal:
            return self.by_signal[key]
        self.by_signal[key] = f"{area}{self.used[area]}"
        self.used[area] += 1
        return self.by_signal[key]


def _norm(name: str) -> str:
    return str(name or "").strip()


def _comment(text: str) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


def build(spec: dict) -> dict:
    """Программа из спецификации: {rungs, io, addresses, notes}. Ничего не пишет."""
    mechs = _mechanisms(spec)
    if not mechs:
        raise HawellError("в спецификации нет механизмов (mechanisms) — программа пустая")
    addr = _Addresses()
    io_rows, rungs, notes = [], [], []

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
        run = addr.by_signal.get(f"out:{mid}:run") or next(
            (addr.by_signal[k] for k in addr.by_signal if k.startswith(f"out:{mid}:")), None)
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
        for k in start_keys:
            a = addr.by_signal[f"in:{mid}:{_norm(k)}"]
            run_lines.append(_line("LD" if first else "OR", a, _signal_title(spec, m, k)))
            ladder.append(("LD" if first else "OR", a, _signal_title(spec, m, k)))
            first = False
        if not first:  # самоблокировка: выход держит себя сам
            run_lines.append(_line("OR", run, f"{title}: самоблокировка"))
            ladder.append(("OR", run, f"{title}: самоблокировка"))
        for k in fault_keys + [k for k in stop_keys if k not in fault_keys]:
            a = addr.by_signal[f"in:{mid}:{_norm(k)}"]
            if _norm(k) in faults:
                run_lines.append(_line("ANI", a, _signal_title(spec, m, k, fault=True)))
                ladder.append(("ANI", a, _signal_title(spec, m, k, fault=True)))
            else:
                run_lines.append(_line("ANI", a, _signal_title(spec, m, k)))
                ladder.append(("ANI", a, _signal_title(spec, m, k)))
        if first:  # ни одного пуска: включаем по внутреннему реле, которое ставит маршрут
            run_lines.append(_line("LD", mem_run, f"{title}: включение из маршрута"))
            ladder.append(("LD", mem_run, f"{title}: включение из маршрута"))
        run_lines.append(_line("OUT", run, f"{title}: работа"))
        ladder.append(("OUT", run, f"{title}: работа"))
        rungs.append({"n": len(rungs) + 1, "title": f"{title} — пуск/стоп", "il": run_lines, "ladder": ladder,
                      "comment": _where(m)})

        delay = _delay_s(m)
        if delay:
            t = addr.take("T", f"timer:{mid}:start")
            k = max(1, min(32767, int(round(delay * 10))))
            pt = f"K{k}, 100ms"
            rungs.append({"n": len(rungs) + 1, "title": f"{title} — задержка пуска {delay:g} с",
                          "il": [_line("LD", run, f"{title}: пошёл"),
                                 _line("TON", f"{t}, {pt}", f"задержка {delay:g} с: {k} × 100 мс")],
                          "ladder": [("LD", run, f"{title}: пошёл"), ("TON", f"{t}, {pt}", f"задержка {delay:g} с")],
                          "comment": f"время {k} × 100 мс"})
            rungs.append({"n": len(rungs) + 1, "title": f"{title} — работает после задержки",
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
            latch_il = [_line("LD", addr.by_signal["in:" + mid + ":" + _norm(fault_keys[0])],
                              _signal_title(spec, m, fault_keys[0], fault=True)),
                        _line("OR", latch, "самоблокировка аварии")]
            latch_ld = [("LD", addr.by_signal["in:" + mid + ":" + _norm(fault_keys[0])],
                         _signal_title(spec, m, fault_keys[0], fault=True)),
                        ("OR", latch, "самоблокировка аварии")]
            if reset:
                latch_il.append(_line("ANI", reset, "сброс аварии оператором"))
                latch_ld.append(("ANI", reset, "сброс аварии оператором"))
            else:
                notes.append(f"{mid}: входа сброса аварии (reset) нет — авария держится до перезапуска программы, "
                             "кнопку сброса стоит завести в спецификации")
            latch_il.append(_line("OUT", latch, f"{title}: авария"))
            latch_ld.append(("OUT", latch, f"{title}: авария"))
            rungs.append({"n": len(rungs) + 1, "title": f"{title} — авария (защёлка)", "il": latch_il,
                          "ladder": latch_ld,
                          "comment": "снять аварию — кнопкой сброса" if reset else "сброс не заведён"})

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
            "addresses": {k: v for k, v in addr.by_signal.items()}}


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
  1. File → Open → {gpc_name(prog)}. Программа — блок MAIN в «Main program», подписи видны под контактами.
  2. Hardware configuration: выбрать контроллер и модули, которые стоят на объекте (в файле — шаблон AC10S0R).
  3. Проверка: компиляция. Ошибок быть не должно; замечания — по строкам, которые Haiwell покажет.
  4. Сохранить (File → Save) и записать в контроллер (On-line control PLC).

Важно:
  · Задержки пуска — таймеры TON с базой 100 мс и уставкой-константой (значение в заголовке сети).
  · Адреса входов и выходов выданы по порядку спецификации — их надо свести с монтажом (какой провод
    куда); это делает инженер на объекте.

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
    return [[line.split("//")[0].strip() for line in r["il"] if line.split("//")[0].strip()] for r in prog["rungs"]]


def gpc_bytes(prog: dict) -> bytes:
    """Проект .gpc: программа, подписи адресов из io, заголовки сетей из названий схем."""
    comments = {row["address"]: row["comment"] or row["id"] for row in prog["io"] if row.get("address")}
    titles = {r["n"]: r["title"] for r in prog["rungs"]}
    try:
        return gpcprog.build(networks(prog), project=str(prog["project"])[:120], block="MAIN",
                             comments=comments, network_comments=titles)
    except gpcprog.ProgramError as exc:
        raise HawellError(f"программа не укладывается в .gpc: {exc}") from exc


def export(spec_file, out_dir) -> dict:
    """Пишет папку hawell/ из спецификации проекта. Возвращает, что записано и с какими замечаниями."""
    spec_path = pathlib.Path(str(spec_file))
    if not spec_path.is_file():
        raise HawellError(f"нет файла спецификации: {spec_path} (его делает plc_spec)")
    try:
        spec = json.loads(spec_path.read_text(encoding="utf-8-sig"))
    except ValueError as exc:
        raise HawellError(f"спецификация не читается как JSON: {exc}") from exc
    prog = build(spec)
    folder = pathlib.Path(str(out_dir)) / FOLDER
    folder.mkdir(parents=True, exist_ok=True)
    project = gpc_bytes(prog)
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


def read_export(out_dir) -> dict:
    """Обратное чтение того, что записали: адреса и сигналы из io.csv — чтобы проверить, что файл читается."""
    folder = pathlib.Path(str(out_dir)) / FOLDER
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


def write(path, nets, *, project=None, comments=None, network_comments=None, overwrite=False) -> dict:
    """.gpc из сетей IL; файл сразу читается обратно и сверяется."""
    p = pathlib.Path(str(path))
    if p.suffix.lower() != GPC_SUFFIX:
        raise HawellError(f"файл проекта Haiwell — .gpc, а не {p.suffix or 'без расширения'}: {p}")
    if p.exists() and not overwrite:
        raise HawellError(f"файл уже есть: {p} (overwrite: true, чтобы перезаписать)")
    if not isinstance(nets, list) or not all(isinstance(n, list) for n in nets):
        raise HawellError("networks — список сетей, сеть — список строк IL")
    try:
        data = gpcprog.build(nets, project=str(project or p.stem)[:120], block="MAIN", comments=comments or {},
                             network_comments={int(k): v for k, v in (network_comments or {}).items()})
    except (gpcprog.ProgramError, ValueError) as exc:
        raise HawellError(str(exc)) from exc
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data)
    back = gpcprog.read(data)
    def norm(net):
        return [c for c in (_canon(x) for x in net) if c and c != "END"]
    same = [norm(n) for n in back["blocks"][0]["networks"]] == [norm(n) for n in nets]
    return {"ok": True, "path": str(p), "size": len(data), "networks": len(nets),
            "comments": len(back["comments"]), "read_back_matches": same}
