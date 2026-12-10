"""MCP-сервер haiwell-happy: проект контроллера Haiwell Happy (`.gpc`, язык только LD).

Отдельный инструмент, а не часть `plc-kit`: Haiwell — своя среда со своим форматом, и путать её с Schneider Machine
Expert нельзя. Формат .gpc разобран (docs/opo/HAIWELL_GPC_FORMAT.md): файл читается и пишется, записанное открывает
Haiwell Happy.

Запускается синхронизатором на ПК (sysai-agent mcp haiwell-happy) и говорит по stdio построчным JSON-RPC 2.0.
"""
import json
import os
from pathlib import Path
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hawell  # noqa: E402

PROTOCOL = "2025-06-18"
VERSION = "1.12.0"
PATH = {"type": "string", "description": r"Файл проекта Haiwell Happy (.gpc), например C:\Projects\line\plc\Line.gpc"}
SPEC = {"type": "string", "description": r"Файл спецификации проекта (_work\spec\project.spec.json) — его делает plc_spec"}
OUT = {"type": "string", "description": r"Папка проекта, куда положить hawell/, например C:\Projects\line"}
UNIT = {"type": "string", "description": "Шкаф объекта из нескольких (PLC1, PLC2…): проект ложится в hawell/<unit>/, "
        "у каждого шкафа свой .gpc. Один шкаф — не нужен."}
INSTRUCTIONS = (
    "Программа контроллера Haiwell Happy (.gpc, язык LD). hawell_info читает .gpc: проект, контроллер и модули "
    "(DI/DO/AI/AQ с первыми адресами X/Y), блоки (основные, подпрограммы, прерывания), программу по сетям списком "
    "инструкций (все инструкции из таблицы Happy, сравнения LD=/ANDD>=/ORF< …), подписи адресов. hawell_check — "
    "находки по файлу. hawell_program показывает "
    "программу из спецификации, hawell_export пишет папку hawell/ с готовым проектом <проект>.gpc (открывается в "
    "Haiwell Happy) и файлами для чтения (program.il, program.ld.txt, io.csv, comments.txt, README.txt), "
    "hawell_read читает её обратно и сверяет .gpc с program.il. hawell_write пишет .gpc из списка сетей. "
    "Писатель знает: LD/LDI/LDU/LDD, AND/ANDI/ANDU/ANDD, OR/ORI/ORU/ORD, ANB/ORB, MPS/MRD/MPP, OUT/SET/RST, "
    "TON/TOF/TP (база 1s/100ms/10ms), CTU/CTD/CTUD, MOV/ADD/SUB, сравнения (LD|AND|OR)[D|F|.LB|.HB](=|<>|>|>=|<|<=) "
    "(LD= V0, K10; ANDD>= V2, K100000; ORF< V4, 1.5); один блок MAIN. Программу Machine Expert / "
    "CODESYS делает plc-kit, экраны панели — oni-project и ebpro-cmtp."
)


def _ro(name, title, description, props, required=("path",)):
    return {"name": name, "title": title, "description": description,
            "inputSchema": {"type": "object", "properties": props, "required": list(required),
                            "additionalProperties": False},
            "annotations": {"readOnlyHint": True, "openWorldHint": False}}


def _rw(name, title, description, props, required):
    t = _ro(name, title, description, props, required)
    t["annotations"] = {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False}
    return t


NETWORKS = {"type": "array", "description": (
    "Сети программы, по порядку. Сеть — массив строк IL: первая начинается с LD/LDI/LDU/LDD, дальше контакты и "
    "выходы, например [\"LD X0\", \"OR M0\", \"ANDI X1\", \"OUT M0\"], [\"LD M0\", \"TON T0, K50, 100ms\"], "
    "[\"LD X3\", \"LDI X4\", \"AND X5\", \"ORB\", \"SET M1\"], [\"LD SM0\", \"MOV K123, V10\"]."),
    "items": {"type": "array", "items": {"type": "string"}}}

TOOLS = [
    _ro("hawell_info", "Прочитать проект Haiwell Happy",
        "Читает .gpc: версия формата, имя проекта, блоки программы и в каждом — сети списком инструкций, "
        "подписи адресов и заголовки сетей. `complete: false` — в программе есть инструкции, которые разборщик "
        "пока не знает (такие сети помечены строкой «// opcode …»); контейнер и подписи при этом прочитаны.",
        {"path": PATH}),
    _ro("hawell_check", "Проверка файла Haiwell Happy",
        "Подтверждает формат (заголовок, CRC блоков) и говорит, что не так: неразобранные сети, сети без "
        "выхода. По строке на находку.",
        {"path": PATH}),
    _ro("hawell_program", "Программа для Haiwell из спецификации (без записи)",
        "Собирает программу контроллера из спецификации проекта и показывает её, ничего не записывая: схемы "
        "списком инструкций, таблицу сигналов и адресов X/Y/M/T/V, замечания. Годится, чтобы посмотреть "
        "до записи и согласовать с инженером. Только legacy: генерация согласованного поведения для Haiwell пока недоступна.",
        {"spec_file": SPEC}, ("spec_file",)),
    _rw("hawell_export", "Записать проект Haiwell Happy из спецификации",
        "Только legacy (без приёма документов). Пишет папку hawell/ рядом с проектом: <проект>.gpc — готовый проект Haiwell Happy (программа, подписи "
        "адресов, заголовки сетей; открывается File → Open), program.il (та же программа списком инструкций), "
        "program.ld.txt (лестница текстом), io.csv (сигналы и адреса), comments.txt и README.txt. Если для "
        "процессора или модуля из project.controller нет данных конфигурации — одна ошибка со списком таких "
        "моделей, ничего не пишется.",
        {"spec_file": SPEC, "out_dir": OUT, "unit": UNIT}, ("spec_file", "out_dir")),
    _ro("hawell_read", "Прочитать записанный экспорт",
        "Обратное чтение hawell/: адреса из io.csv (адрес один на сигнал), инструкции program.il, и .gpc — "
        "прочитанный обратно и сверенный с program.il (`gpc.matches_il`).",
        {"out_dir": OUT, "unit": UNIT}, ("out_dir",)),
    _ro("hawell_models", "Контроллер Haiwell по моделям в тексте",
        "Находит в тексте (ТЗ, спецификация, перечень оборудования) модели Haiwell по справочнику самой среды Happy "
        "— процессор и модули, и кириллицей «Т60S0Т»: число входов и выходов, адреса X/Y каждого модуля, строку для "
        "project.controller. Нет моделей — это не Haiwell. Так узнают марку, когда в документах только модель. "
        "`unsupported` — модели, под которые проект .gpc не запишется, и чего для них не хватает; "
        "`hardware_from` — с какого процессора взята секция конфигурации, если своей нет (сверить в Happy).",
        {"text": {"type": "string", "description": "Текст, где названы модели: «ПЛК T60S0T, модули H40DI, 2×H64XDT»"}},
        ("text",)),
    _rw("hawell_write", "Записать .gpc из сетей или блоков",
        "Только для legacy-проектов без приёма документов. Пишет проект Haiwell Happy (.gpc) из сетей IL (networks — один блок MAIN) или из блоков (blocks — "
        "[{name, networks, network_comments}], основные блоки по порядку выполнения: блок на механизм), под "
        "контроллер объекта (controller: «T60S0T + H40DI»), с подписями адресов (comments: {\"X0\": \"Пуск\"}) и "
        "заголовками сетей (network_comments: {\"1\": \"Самоподхват\"}). Сразу читает файл обратно и возвращает, "
        "совпало ли. Существующий файл не перезаписывает без overwrite: true. Процессор или модуль, для которого "
        "нет данных конфигурации, — одна ошибка со списком моделей, файл не пишется.",
        {"path": PATH, "networks": NETWORKS, "project": {"type": "string", "description": "Имя проекта в Haiwell"},
         "comments": {"type": "object", "additionalProperties": {"type": "string"},
                      "description": "Подписи адресов: {\"X0\": \"Пуск\", \"Y0\": \"Мотор\"}"},
         "network_comments": {"type": "object", "additionalProperties": {"type": "string"},
                              "description": "Заголовки сетей по номеру с 1: {\"1\": \"Пуск/стоп\"}"},
         "overwrite": {"type": "boolean", "description": "Перезаписать существующий файл"},
         "blocks": {"type": "array", "items": {"type": "object"}, "description": (
             "Блоки вместо networks: [{\"name\": \"Нория 1\", \"networks\": [[\"LD X0\", \"OUT Y0\"]], "
             "\"network_comments\": {\"1\": \"Пуск\"}}]")},
         "controller": {"type": "string", "description": "Контроллер и модули Haiwell: «T60S0T + H40DI + 2×H64XDT»"}},
        ("path",)),
]


def _text(s, is_error=False, data=None):
    r = {"content": [{"type": "text", "text": s}]}
    if is_error:
        r["isError"] = True
    if data is not None:
        r["structuredContent"] = data
    return r


def _json(obj):
    return json.dumps(obj, ensure_ascii=False)


def _both(obj):
    """Текст для человека и структура для программы — одно и то же значение, два вида."""
    return _text(_json(obj), data=obj)


def _missing(name, args):
    """Что не передали. Агент должен получить «нужен параметр: path», а не KeyError из глубины: по такому ответу
    он исправляется сам, по трейсбеку — нет. Схема инструмента — единственный источник правды о полях."""
    tool = next((t for t in TOOLS if t.get("name") == name), None)
    if not tool:
        return ""
    schema = tool.get("inputSchema") or {}
    need = [k for k in schema.get("required") or [] if args.get(k) in (None, "")]
    if not need:
        return ""
    props = schema.get("properties") or {}
    said = "; ".join(f"{k} — {props.get(k, {}).get('description', '')}".rstrip(" —") for k in need)
    return f"инструменту {name} нужны параметры: {said}"


def _call(name, args):
    said = _missing(name, args)
    if said:
        return _text(said, True)
    try:
        if name == "hawell_info":
            return _both(hawell.info(args["path"]))
        if name == "hawell_check":
            return _both(hawell.check(args["path"]))
        if name == "hawell_program":
            spec = hawell.read_program_spec(args["spec_file"])
            prog = hawell.build(spec)
            return _both({"project": prog["project"], "rungs": prog["rungs"], "io": prog["io"],
                          "notes": prog["notes"], "il": hawell.il_text(prog)})
        if name == "hawell_export":
            return _both(hawell.export(args["spec_file"], args["out_dir"], args.get("unit")))
        if name == "hawell_read":
            return _both(hawell.read_export(args["out_dir"], args.get("unit")))
        if name == "hawell_models":
            return _both(hawell.models(args["text"]))
        if name == "hawell_write":
            path = Path(str(args["path"]))
            candidates = (Path(os.path.abspath(path)), path.resolve())
            if any(os.path.lexists(parent / "_work/drawing/plc-intake.json")
                   for candidate in candidates for parent in candidate.parents):
                return _text("hawell_export и hawell_write доступны только для legacy-проектов без приёма документов.", True)
            if args.get("networks") in (None, "") and args.get("blocks") in (None, ""):
                return _text("инструменту hawell_write нужны networks (один блок) или blocks (несколько)", True)
            return _both(hawell.write(args["path"], args.get("networks"), project=args.get("project"),
                                      comments=args.get("comments"), network_comments=args.get("network_comments"),
                                      overwrite=args.get("overwrite", False), blocks=args.get("blocks"),
                                      controller=args.get("controller")))
        return _text(f"неизвестный инструмент: {name}", True)
    except hawell.HawellError as exc:
        return _text(str(exc), True)


def _out(msg):
    sys.stdout.write(json.dumps(msg) + "\n")
    sys.stdout.flush()


def _handle(msg):
    if not isinstance(msg, dict) or not isinstance(msg.get("method"), str):
        return
    mid, method = msg.get("id"), msg["method"]
    params = msg.get("params") if isinstance(msg.get("params"), dict) else {}
    if mid is None:
        return  # notification
    try:
        if method == "initialize":
            _out({"jsonrpc": "2.0", "id": mid, "result": {
                "protocolVersion": str(params.get("protocolVersion") or PROTOCOL),
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "haiwell-happy", "title": "Haiwell Happy (.gpc, LD)", "version": VERSION},
                "instructions": INSTRUCTIONS}})
        elif method == "ping":
            _out({"jsonrpc": "2.0", "id": mid, "result": {}})
        elif method == "tools/list":
            _out({"jsonrpc": "2.0", "id": mid, "result": {"tools": TOOLS}})
        elif method == "tools/call":
            _out({"jsonrpc": "2.0", "id": mid,
                  "result": _call(str(params.get("name") or ""), params.get("arguments") or {})})
        else:
            _out({"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"Method not found: {method}"}})
    except Exception as exc:  # noqa: BLE001 — одна ошибка не должна ронять сервер
        if method == "tools/call":
            import traceback
            where = traceback.extract_tb(exc.__traceback__)[-1:]
            at = f" ({os.path.basename(where[0].filename)}:{where[0].lineno})" if where else ""
            text = (f"Внутренняя ошибка инструмента {params.get('name')}: {type(exc).__name__}: {exc}{at}. Сервер "
                    "работает; проверьте аргументы и входные файлы и повторите.")
            _out({"jsonrpc": "2.0", "id": mid, "result": {"content": [{"type": "text", "text": text}], "isError": True}})
        else:
            _out({"jsonrpc": "2.0", "id": mid, "error": {"code": -32603, "message": str(exc)}})


def main():
    for stream in (sys.stdin, sys.stdout):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        for item in (msg if isinstance(msg, list) else [msg]):
            _handle(item)
    return 0


if __name__ == "__main__":
    sys.exit(main())
