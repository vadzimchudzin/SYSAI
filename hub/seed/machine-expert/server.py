"""MCP-сервер machine-expert: проект EcoStruxure Machine Expert из папки ST, компиляция с ошибками компилятора,
экспорт закрытого .project, связь с контроллером.

Запускается синхронизатором на ПК (sysai-agent mcp machine-expert) и говорит по stdio построчным JSON-RPC 2.0.
Сам Machine Expert делает работу своим скриптовым интерфейсом (Python внутри программы): сервер пишет задание,
запускает программу без окна со скриптом me_job.py и читает результат. Доступы (папки на чтение/запись) проверяет
SYSAI по подписанным правилам до вызова.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mehost  # noqa: E402
import mesrc  # noqa: E402
import mefix  # noqa: E402
import merecord  # noqa: E402

PROTOCOL = "2025-06-18"
VERSION = "0.4.1"
FILE = {"type": "string", "description": r"Файл проекта Machine Expert, например C:\Projects\line\plc\Line.project"}
SRC = {"type": "string", "description": r"Папка с файлами .st и project.json (её пишут и проверяют с plc-kit)"}
TIMEOUT = {"type": "integer", "minimum": 30, "maximum": 3600,
           "description": "Сколько секунд ждать Machine Expert (по умолчанию 900: программа запускается долго)"}
INSTRUCTIONS = (
    "EcoStruxure Machine Expert на этом ПК. Проект с нуля: папка ST (plc-kit: plc_check без ошибок) → me_create "
    "(шаблон проекта компании template_file или модель контроллера) → в ответе ошибки компилятора с файлом и строкой → "
    "исправить файлы .st → me_update → повторять до нуля ошибок. me_build — только компиляция. Чистая сборка "
    "оставляет рядом с проектом запись <файл>.build.json: по ней plc-kit закрывает этап «Компиляция»; сборка с "
    "ошибками или неподтверждённая прежнюю запись удаляет. Сам этот файл не пиши и не правь. me_export — достать "
    "программу из любого .project (и закрытого) в папку ST или PLCopen XML. me_scan — контроллеры в сети; me_online — "
    "вход в контроллер или симуляцию: загрузка, пуск, чтение и запись переменных. Загрузка, пуск, стоп и запись в "
    "настоящий контроллер — только с confirm и только после слов инженера «загружай»: это работающее оборудование. "
    "me_find — что установлено; me_devices — контроллеры репозитория; me_open — открыть проект инженеру."
)


def _ro(name, title, description, props, required=()):
    return {"name": name, "title": title, "description": description,
            "inputSchema": {"type": "object", "properties": props, "required": list(required), "additionalProperties": False},
            "annotations": {"readOnlyHint": True, "openWorldHint": False}}


def _rw(name, title, description, props, required, destructive=False):
    t = _ro(name, title, description, props, required)
    t["annotations"] = {"readOnlyHint": False, "destructiveHint": destructive, "openWorldHint": False}
    return t


TOOLS = [
    _ro("me_find", "Где Machine Expert",
        "Какие Machine Expert (или CODESYS) установлены на этом ПК и чем будут запускаться скрипты: программа, версия, "
        "профиль. С этого начинают: если пусто — компиляции не будет, скажи инженеру.", {}),
    _ro("me_devices", "Контроллеры репозитория",
        "Устройства из репозитория Machine Expert, в имени которых есть filter (например TM241CE40): имя, версия, "
        "идентификатор. Чтобы назвать контроллер в me_create точно так, как его знает программа.",
        {"filter": {"type": "string", "description": "Часть имени, например TM241"}, "timeout_s": TIMEOUT}, ("filter",)),
    _rw("me_create", "Создать проект Machine Expert",
        "Новый файл .project из папки ST: объекты (типы, списки переменных, блоки, программы), задачи из project.json, "
        "при связи OPC UA — «Конфигурация символов»; переменные из io_map.json папки (пишет plc_generate) — на каналы "
        "DI, DQ, Module_N как существующие Application.<имя>, каждая читается обратно, не встала — проекта нет; "
        "затем компиляция. Основа — template_file (шаблон проекта компании: "
        "контроллер, модули, библиотеки уже настроены — так надёжнее) или controller (модель из репозитория, например "
        "TM241CE40R или «TM241CE40T + 2×TM3DI32K» — модули TM3 встанут на шину Module_1, Module_2…; без неё берётся "
        "controller из project.json). Состав встаёт в проект целиком, иначе ошибка с названием модели и проекта нет: "
        "модель без устройства в репозитории Machine Expert, модель вне каталога, не Schneider, шина не приняла "
        "модуль. Файл, который уже лежал в out_file, при ошибке остаётся прежним. Папка с блоком лестницы {LD} — "
        "отказ: такой шкаф собирает plc_project_build. В ответе: что создано и ошибки компилятора с файлом .st и "
        "строкой.",
        {"src_dir": SRC, "out_file": {"type": "string", "description": r"Куда записать .project (в разрешённой на запись папке)"},
         "template_file": {"type": "string", "description": "Шаблон: готовый .project с контроллером и модулями"},
         "controller": {"type": "string", "description": "Модель контроллера с модулями по порядку на шине, если шаблона "
                                                          "нет: «TM241CE40T + 2×TM3DI32K + TM3DQ16T» — модули встанут "
                                                          "Module_1, Module_2…, как их пишет plc_channels. Не встал "
                                                          "хотя бы один — ошибка, проекта нет"},
         "device_name": {"type": "string", "description": "Имя контроллера в дереве (по умолчанию MyController)"},
         "overwrite": {"type": "boolean", "description": "Заменить файл, если он уже есть"}, "timeout_s": TIMEOUT},
        ("src_dir", "out_file")),
    _rw("me_update", "Обновить проект из папки ST",
        "Записать в существующий .project текущие файлы .st (новые объекты создаются, изменённые получают новый текст; "
        "остальное в проекте — модули, настройки — не трогается), обновить задачи, переменные на каналах по io_map.json "
        "(не встала — файл не сохранён) и скомпилировать. Круг исправления "
        "ошибок: поправил .st → me_update → смотри ошибки. Папка с блоком лестницы {LD} — отказ с именем файла.",
        {"file": FILE, "src_dir": SRC, "timeout_s": TIMEOUT}, ("file", "src_dir")),
    # not read-only: it keeps the round count in the ST folder and writes or removes the record of a clean build
    _rw("me_build", "Компиляция",
        "Скомпилировать проект в Machine Expert и вернуть сообщения компилятора: ошибки и предупреждения с объектом и "
        "строкой. src_dir — папка ST этого проекта: тогда у сообщений будет файл .st и строка в нём. Пишет файлы: при "
        "чистой сборке — запись <файл проекта>.build.json рядом с проектом (по ней закрывается этап «Компиляция»), "
        "при ошибках и при неподтверждённой сборке прежнюю запись удаляет; в папке ST ведёт счёт кругов.",
        {"file": FILE, "src_dir": SRC, "timeout_s": TIMEOUT}, ("file",)),
    _rw("me_export", "Достать программу из .project",
        "Открыть .project в Machine Expert (в том числе закрытый, который не читается как файл) и записать программу: "
        "out_dir — папкой файлов .st с project.json (её читает plc-kit: стиль, проверка, теги) или out_file — PLCopen "
        "XML. Графические POU (LD/FBD/CFC) в папку ST попадают только объявлением.",
        {"file": FILE, "out_dir": {"type": "string", "description": "Папка для файлов .st"},
         "out_file": {"type": "string", "description": "Файл PLCopen .xml"}, "timeout_s": TIMEOUT}, ("file",)),
    _ro("me_scan", "Контроллеры в сети",
        "Найти контроллеры в сети через шлюз Machine Expert: имя узла, тип, адрес. Имя или адрес потом называют в "
        "me_online.", {"gateway": {"type": "string", "description": "Имя шлюза, если их несколько"}, "timeout_s": TIMEOUT}),
    _rw("me_online", "Контроллер: вход, загрузка, переменные",
        "Войти в контроллер проекта и выйти: simulation — встроенная симуляция Machine Expert (без оборудования: "
        "проект загружается в неё, можно читать и писать переменные); иначе настоящий контроллер — ip, node (имя узла "
        "из me_scan) или address, либо как записано в проекте. download — загрузить проект (иначе вход без загрузки), "
        "start / stop — пуск и стоп приложения, write — записать значения {\"GVL.SP_1\": \"50\"}, read — прочитать "
        "список переменных (так проверяют, что все переменные панели есть в контроллере). Для настоящего контроллера "
        "download, start, stop и write требуют confirm: true — только после явного согласия инженера.",
        {"file": FILE, "simulation": {"type": "boolean"},
         "ip": {"type": "string", "description": "IP-адрес контроллера"},
         "node": {"type": "string", "description": "Имя узла контроллера (из me_scan)"},
         "address": {"type": "string", "description": "Адрес в записи шлюза, например 0301.A0C3"},
         "gateway": {"type": "string"},
         "download": {"type": "boolean"}, "start": {"type": "boolean"}, "stop": {"type": "boolean"},
         "read": {"type": "array", "items": {"type": "string"}, "maxItems": 2000,
                  "description": "Переменные: GVL.Start_1, Main.step"},
         "write": {"type": "object", "description": "Переменная → значение (текстом, как в Machine Expert: TRUE, 12, 3.5)"},
         "user": {"type": "string"}, "password": {"type": "string"},
         "confirm": {"type": "boolean", "description": "Инженер разрешил менять настоящий контроллер"},
         "timeout_s": TIMEOUT}, ("file",), destructive=True),
    _ro("me_open", "Открыть проект инженеру",
        "Открыть .project в окне Machine Expert — чтобы инженер посмотрел и проверил сам.", {"file": FILE}, ("file",)),
    _rw("me_background", "Machine Expert в фоне",
        "Machine Expert, который держит агент: открыт один раз без окна и делает задачи (компиляцию, сборку, export) "
        "одну за другой, не открываясь и не закрываясь каждый раз. status — жив ли, сколько задач сделал, что делает "
        "сейчас; stop — закрыть (после текущей задачи; следующая задача снова его поднимет). Выключить совсем — "
        "SYSAI_ME_PERSIST=0.",
        {"action": {"type": "string", "enum": ["status", "stop"]}}, ("action",)),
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


# the last line of an answer with an unconfirmed build: what the agent does with a build nobody saw end
UNCONFIRMED_NEXT = ("Проект скомпилированным не считай. Повтори компиляцию (me_build); если причина та же — передай её "
                    "инженеру как есть и покажи ему проект (me_open).")


def _build_text(build: dict, source=None, src_dir=None) -> tuple:
    """(lines for the agent, the build with files and lines put in). With the folder: under every error its line of the
    file and what it usually means (mefix), and the round of the loop «error → fix → compile again».

    The first line says the verdict. A count of errors is told only for a build that was read to the end (`clean`,
    `errors`); an `unconfirmed` one names its reason instead: «ошибок 0» there would read as a clean build. A result
    without a verdict this tool knows is unconfirmed too — `ok` alone is the word of a script of the rules before."""
    rows = {"errors": [], "warnings": []}
    for key in rows:
        for m in build.get(key) or []:
            m = mesrc.place(source, m) if source else dict(m)
            if key == "errors":
                said = mefix.hint(m)
                if said:
                    m["hint"] = said
            rows[key].append(m)
    out = dict(build, **rows)
    if out.get("verdict") not in ("clean", "errors"):
        out.update(verdict="unconfirmed", ok=False,
                   reason=out.get("reason") or "скрипт Machine Expert не назвал вердикт сборки")
    c = out.get("counts") or {}
    lines = ([f"Компиляция не подтверждена: {out['reason']}."] if out["verdict"] == "unconfirmed" else
             [f"Компиляция: ошибок {c.get('error', 0)}, предупреждений {c.get('warning', 0)}."])
    for key, word in (("errors", "ОШИБКА"), ("warnings", "предупреждение")):
        for i, m in enumerate(rows[key][:40 if key == "errors" else 15]):
            at = (f"{m['file']}:{m['file_line']}" if m.get("file_line") else m.get("file") or m.get("object") or "проект")
            where = f" ({m['object']}, {m['where']})" if m.get("where") and m.get("object") else ""
            lines.append(f"{word} {at} — {(m.get('code') + ': ') if m.get('code') else ''}{m['text']}{where}")
            if key == "errors" and i < 12:                # the first errors in full: most of the rest follow from them
                lines += ["    " + x for x in mefix.excerpt(src_dir, m.get("file"), m.get("file_line"))]
                if m.get("hint"):
                    lines.append(f"    ↳ {m['hint']}")
    # what went wrong around a build that still has a verdict; the reason of an unconfirmed one is in the first line
    lines += [f"Замечание: {n}" for n in out.get("notes") or [] if n not in (out.get("reason") or "")]
    loop = mefix.track(src_dir, out) if src_dir else None
    if loop is not None:                                  # an unconfirmed build is not a round of the loop
        out["loop"] = loop
    return lines, out


def _record(project_file: str, build: dict) -> tuple:
    """(lines for the agent, what became of the record of a clean build of `project_file`).

    A clean build writes the record; any other one removes the record that was there: it would speak of a file that
    does not build now. Called after the job has ended, so the hash is of the file as the job left it on the disk.
    A record that was not written or not removed is said in the answer and is not raised: the build itself was read
    to the end, and plc-kit does not close the stage «Компиляция» without a record that matches the file."""
    path = merecord.path_of(project_file)
    said = {"path": path, "written": False}
    if build.get("verdict") == "clean":
        try:
            rec = merecord.write(project_file, build)
        except OSError as exc:
            said["error"] = str(exc)
            return [f"Сборка чистая, запись не сделана: {exc}. Без записи этап «Компиляция» не закрывается: нужен "
                    "доступ на запись в папку проекта, потом повтори me_build."], said
        said.update(written=True, sha256=rec["sha256"], at=rec["at"])
        return [f"Запись о чистой сборке сделана: {path}. По ней plc_stage_update закрывает этап «Компиляция» этого "
                "шкафа."], said
    try:
        if merecord.drop(project_file):
            said["dropped"] = True
            return [f"Прежняя запись о чистой сборке удалена: {path}."], said
    except OSError as exc:
        said.update(dropped=False, error=str(exc))
        return [f"Прежняя запись о чистой сборке не удалилась: {path} ({exc}). Она говорит о сборке, которой больше "
                "нет: этап «Компиляция» по ней не закрывай и удали этот файл."], said
    return [], said


def _run(job: dict, args: dict) -> dict:
    if job["action"] in ("create", "update", "build") or (job["action"] == "online" and (job.get("download") or job.get("simulation"))):
        try:
            merecord.drop(job["file"])
        except OSError as exc:
            raise mehost.HostError(f"Сборка не начата: не удалось удалить прежнюю запись: {exc}") from exc
    out = mehost.run(job, float(args.get("timeout_s") or mehost.DEFAULT_TIMEOUT))
    if not out.get("ok"):
        raise mehost.HostError(str(out.get("error") or "Machine Expert вернул ошибку без текста")
                               + ("\n" + "\n".join(out["warnings"]) if out.get("warnings") else ""))
    return out


def _notes(out: dict) -> list:
    return [f"Замечание: {w}" for w in out.get("warnings") or []]


class HardwareError(ValueError):
    """The hardware named for a new project cannot go into it whole."""


NOT_MADE = "Проект не создан"
NOT_COMPARED = "состав с каталогом не сверен"


IO_MAP = "io_map.json"                  # the channel bindings plc_generate leaves next to the ST files


def _io_map(src_dir: str) -> list:
    """[{device, channel, variable[, direction]}] from io_map.json of the ST folder, or [] when the folder has none.
    A file that is there and is not whole stops the job before Machine Expert is asked: a project with a part of
    its channels bound reads as a finished one. Two variables on one channel or one variable on two channels are
    the same kind of mistake."""
    path = os.path.join(src_dir, IO_MAP)
    if not os.path.isfile(path):
        return []
    try:
        with open(path, encoding="utf-8-sig") as f:
            rows = json.load(f)
    except (OSError, ValueError) as exc:
        raise ValueError(f"{IO_MAP} не читается: {exc}") from exc
    if not isinstance(rows, list):
        raise ValueError(f"{IO_MAP}: нужен список привязок")
    out, by_channel, by_variable = [], {}, {}
    for n, row in enumerate(rows, 1):
        if not isinstance(row, dict):
            raise ValueError(f"{IO_MAP}, строка {n}: не привязка ({row!r})")
        vals = [row.get(k) for k in ("device", "channel", "variable")]
        if any(not isinstance(v, str) or not v.strip() or v.strip() != v for v in vals):
            raise ValueError(f"{IO_MAP}, строка {n}: нужны device, channel и variable без пробелов по краям ({row!r})")
        device, channel, variable = vals
        direction = row.get("direction") or ""
        if direction not in ("", "in", "out"):
            raise ValueError(f"{IO_MAP}, строка {n}: direction «{direction}» — нужно in или out")
        ch, var = (device.lower(), channel.lower()), variable.lower()
        if by_channel.get(ch, var) != var:
            raise ValueError(f"{IO_MAP}: на канале {device}.{channel} две переменные ({by_channel[ch]} и {variable})")
        if by_variable.get(var, ch) != ch:
            raise ValueError(f"{IO_MAP}: переменная {variable} на двух каналах ({'.'.join(by_variable[var])} и "
                             f"{device}.{channel})")
        if ch in by_channel:
            continue
        by_channel[ch], by_variable[var] = var, ch
        item = {"device": device, "channel": channel, "variable": variable}
        if direction:
            item["direction"] = direction
        out.append(item)
    return out


def _catalog():
    """The hardware catalog of plc-kit (the folder next to this tool); None on a computer that has no plc-kit."""
    kit = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "plc-kit")
    if kit not in sys.path:
        sys.path.append(kit)
    try:
        import hwcat
    except ImportError:
        return None
    return hwcat


def _me_tree(controller: str):
    """«TM241CE40T + 2×TM3DI32K + TM3DQ16T» -> ("TM241CE40T", [{model, type, id, version}] of the TM3 modules in the
    order of the bus, a note for the answer or "") — by the catalog of plc-kit (the ME 2.2 device repository).

    The hardware goes in whole or the call fails with the models named: a model the repository has no device for, a
    model outside the catalog, not Schneider. A project with a part of what was named reads as a finished one.

    One name outside the catalog with nothing next to it is passed on as it is: Machine Expert looks it up in its own
    repository (without a template that is the only way to a processor the catalog does not have), and the note says
    that nobody compared it. The same name with modules is an error: there is nothing to compare the modules with."""
    name = controller.strip()
    hwcat = _catalog()
    if hwcat is None:
        if any(mark in name for mark in "+,;×"):
            raise HardwareError(f"{name}: каталога оборудования (plc-kit) на этом ПК нет — состав с модулями не с чем "
                                f"сверить. {NOT_MADE}: установите plc-kit или дайте шаблон проекта (template_file).")
        return name, [], (f"{NOT_COMPARED}: каталога оборудования (plc-kit) на этом ПК нет, контроллер {name} поставлен "
                          f"один, под именем, которое ему дали")
    found = hwcat.find_controller(controller)
    cpu, modules, unknown = found["cpu"], [m["model"] for m in found["modules"]], found["unknown"]
    if cpu is None and not modules and len(unknown) == 1:
        return unknown[0], [], (f"{NOT_COMPARED}: модели {unknown[0]} в каталоге оборудования нет, в проект она "
                                f"поставлена одна, как её знает Machine Expert")
    if cpu is None:
        raise HardwareError(
            "процессора из каталога оборудования среди названного нет"
            + (f"; вне каталога: {', '.join(unknown)}" if unknown else "")
            + (f"; модули: {', '.join(modules)}" if modules else "")
            + f". Без процессора из каталога модули не сверить и на шину не поставить. {NOT_MADE}: назовите процессор "
              f"первым и точно (hw_plc) или дайте шаблон проекта (template_file).")
    if cpu["vendor"] != "Schneider Electric":
        raise HardwareError(f"{cpu['model']} — контроллер {cpu['vendor']}, не Schneider Electric: проект Machine Expert "
                            f"для него не делается. {NOT_MADE}.")
    if unknown:
        other = getattr(hwcat, "me_other_note", None)    # a TM2 / TMC4 / TM4 device of the ME 2.2 repository says why
        notes = {m: other(m) for m in unknown} if other else {}
        absent = [m for m in unknown if not notes.get(m)]
        said = [notes[m] for m in unknown if notes.get(m)]
        if absent:
            said.insert(0, f"{', '.join(absent)}: в каталоге оборудования такой модели нет")
        raise HardwareError(f"{'; '.join(said)}. Состав встаёт в проект целиком или не встаёт вовсе. {NOT_MADE}: "
                            f"назовите модель точно (hw_plc) или дайте шаблон проекта (template_file), где этот модуль "
                            f"уже стоит.")
    try:
        tree = hwcat.me_device_tree(cpu["model"], modules)
    except hwcat.MeDeviceError as exc:
        raise HardwareError(f"{exc}. Состав встаёт в проект целиком или не встаёт вовсе. {NOT_MADE}: дайте шаблон "
                            f"проекта (template_file), где это уже стоит.") from None
    if found["problems"]:                 # two processors, one half of the bus expansion: the catalog's own objection
        raise HardwareError(f"{'; '.join(found['problems'])}. {NOT_MADE}.")
    return cpu["model"], tree["io_bus"], ""


def _ladder_refused(src: dict, done: str):
    """The refusal of a folder with a `{LD}` block, or None. The script creates a block with ST text only: a ladder
    would lie in the project as the text of its rungs, and a build of that proves nothing about the ladder."""
    ladder = mesrc.ladder_files(src)
    if not ladder:
        return None
    return _text(f"В папке ST есть блоки на лестнице {{LD}}: {', '.join(ladder)}. Скрипт Machine Expert создаёт блоки "
                 f"только с текстом ST: лестница легла бы в проект текстом, а не цепями. {done}. Такой шкаф собирает "
                 f"plc_project_build (plc-kit) по шаблону или набору, а компилирует me_build.", True)


def _missing(name, args):
    """Что не передали. Агент должен получить «нужны параметры: path — Полный путь…», а не «не хватает поля»:
    схема инструмента уже говорит, что это за поле, — скажем это агенту, чтобы он исправился с первого раза."""
    tool = next((t for t in TOOLS if t.get("name") == name), None)
    if not tool:
        return ""
    schema = tool.get("inputSchema") or {}
    need = [k for k in schema.get("required") or [] if args.get(k) in (None, "")]
    if not need:
        return ""
    props = schema.get("properties") or {}
    said = "; ".join(f"{k} — {props.get(k, {}).get('description', '')}".rstrip(" —") for k in need)
    hint = NEXT.get((name, need[0]), "")
    return f"инструменту {name} нужны параметры: {said}" + (f". {hint}" if hint else "")


# what a missing parameter means for the chain: the call that gives it, not a question to the engineer
NEXT = {
    ("me_create", "src_dir"): "Пустого проекта me_create не делает: проект собирается из папки ST. Сначала программа — "
                              "plc-kit: plc_generate {project_dir, unit} пишет _work/st (у нескольких контроллеров "
                              "_work/st/<unit>) с project.json, где уже есть контроллер и модули; затем me_create "
                              "{src_dir: эта папка, out_file: plc/<имя>.project}. Шаблон для этого не нужен.",
    ("me_update", "src_dir"): "src_dir — папка ST, из которой обновить проект (после plc_generate — _work/st).",
}


def _call(name, args):
    said = _missing(name, args)
    if said:
        return _text(said, True)
    try:
        if name == "me_find":
            found = mehost.installs()
            if not found:
                return _text("Machine Expert на этом ПК не найден. Компиляция и связь с контроллером недоступны: скажи "
                             "инженеру поставить EcoStruxure Machine Expert или назвать программу (переменная SYSAI_ME_EXE).",
                             data={"installs": []})
            lines = [f"{i['product']} {i['version']} — {i['exe']}" + (f" (профиль {i['profile']})" if i["profile"] else "")
                     for i in found]
            return _text("\n".join(lines), data={"installs": found, "commands": [t for t, _ in mehost.commands(mehost.SCRIPT)]})
        if name == "me_devices":
            out = _run({"action": "devices", "filter": str(args["filter"])}, args)
            return _text(_json(out["result"]), data=out["result"])
        if name in ("me_create", "me_update"):
            src = mesrc.load_dir(args["src_dir"])
            refused = _ladder_refused(src, NOT_MADE if name == "me_create" else "Проект не изменён")
            if refused:
                return refused
            job = {"action": "create" if name == "me_create" else "update", "objects": src["objects"],
                   "tasks": src["tasks"], "link": src["link"]}
            try:
                io_rows = _io_map(str(args["src_dir"]))
            except ValueError as exc:
                return _text(f"{NOT_MADE if name == 'me_create' else 'Проект не изменён'}: {exc}", True)
            if io_rows:
                job["io_map"] = io_rows
            note = ""
            if name == "me_create":
                out_file = str(args["out_file"])
                if not out_file.lower().endswith(".project"):
                    return _text("out_file: нужен файл с расширением .project", True)
                controller = str(args.get("controller") or src["controller"] or "")
                if not args.get("template_file") and not controller:
                    return _text("Нужна основа проекта: controller (модель с модулями, например «TM241CE40T + 2×TM3DI32K + "
                                 "TM3DQ16T») или template_file (шаблон .project) — либо controller в project.json "
                                 "(его пишет plc_generate из project.controller спецификации).", True)
                model, modules = controller, []
                if not args.get("template_file"):
                    model, modules, note = _me_tree(controller)
                elif controller:
                    if _catalog() is None:
                        raise HardwareError("Для сверки состава шаблона нужен plc-kit")
                    import plcproj
                    try:
                        plcproj.verify_template_hardware(str(args["template_file"]), controller)
                    except (ValueError, OSError) as exc:
                        raise HardwareError(f"Не удалось проверить шаблон: {exc}") from exc
                job.update(file=os.path.abspath(out_file), template_file=str(args.get("template_file") or ""),
                           controller=model, modules=modules, device_name=str(args.get("device_name") or ""),
                           overwrite=bool(args.get("overwrite")))
            else:
                job["file"] = os.path.abspath(str(args["file"]))
            out = _run(job, args)
            res = out["result"]
            lines, build = _build_text(res["build"], src, args["src_dir"])
            res["build"] = build
            rec_lines, res["record"] = _record(res["file"], build)
            o = res["objects"]
            head = (f"{'Создан' if name == 'me_create' else 'Обновлён'} {res['file']}"
                    + (f" ({res['from']})" if res.get("from") else "") + f": объектов создано {len(o['created'])}, "
                    f"изменено {len(o['updated'])}, без изменений {len(o['same'])}; задачи: {', '.join(res['tasks']) or 'не заданы'}"
                    + (f"; конфигурация символов OPC UA: {res['symbols']}" if res.get("symbols") else "") + ".")
            extra = [f"В проекте есть объекты, которых нет в папке ST: {', '.join(o['extra'][:30])}."] if o.get("extra") else []
            if res.get("io"):
                io = res["io"]
                extra.append(f"Каналы входов-выходов: привязано переменных {len(io['mapped'])} (из {IO_MAP})."
                             + (f" Заменены прежние привязки: {'; '.join(io['replaced'][:30])}." if io["replaced"] else ""))
            if note:
                res["hardware_note"] = note
                extra.append(f"Замечание: {note}.")
            if build["verdict"] == "clean":
                tail = "Ошибок нет: Machine Expert собрал приложение. Покажи файл инженеру (me_open)."
            elif build["verdict"] == "errors":
                tail = mefix.advice(build["loop"])        # src_dir is required here, so a build with errors has a round
            else:
                tail = UNCONFIRMED_NEXT
            return _text("\n".join([head] + extra + lines + _notes(out) + rec_lines + [tail]),
                         build["verdict"] == "unconfirmed", res)
        if name == "me_build":
            src = mesrc.load_dir(args["src_dir"]) if args.get("src_dir") else None
            out = _run({"action": "build", "file": os.path.abspath(str(args["file"]))}, args)
            lines, build = _build_text(out["result"]["build"], src, args.get("src_dir"))
            out["result"]["build"] = build
            rec_lines, out["result"]["record"] = _record(out["result"]["file"], build)
            tail = ([UNCONFIRMED_NEXT] if build["verdict"] == "unconfirmed" else
                    [mefix.advice(build["loop"])] if build.get("loop") and build["verdict"] == "errors" else [])
            return _text("\n".join(lines + _notes(out) + rec_lines + tail), build["verdict"] == "unconfirmed",
                         out["result"])
        if name == "me_export":
            if bool(args.get("out_dir")) == bool(args.get("out_file")):
                return _text("Назови одно: out_dir (папка файлов .st) или out_file (PLCopen .xml).", True)
            job = {"action": "export", "file": os.path.abspath(str(args["file"]))}
            if args.get("out_dir"):
                job.update(format="st", out_dir=os.path.abspath(str(args["out_dir"])))
            else:
                job.update(format="plcopen", out_file=os.path.abspath(str(args["out_file"])))
            out = _run(job, args)
            res = out["result"]
            if res.get("out_dir"):
                text = (f"Программа из {res['file']} → {res['out_dir']}: файлов .st {len(res['files'])}, задач "
                        f"{len(res['tasks'])}. Дальше — plc-kit по этой папке (plc_info, plc_style, plc_check).")
                if res.get("skipped"):
                    text += "\nНе записано текстом: " + "; ".join(res["skipped"][:40])
            else:
                text = f"PLCopen XML → {res['out_file']}. Его читает plc-kit (plc_info)."
            return _text("\n".join([text] + _notes(out)), data=res)
        if name == "me_scan":
            out = _run({"action": "scan", "gateway": str(args.get("gateway") or "")}, args)
            res = out["result"]
            lines = [f"Шлюз {res['gateway']}: контроллеров {res['count']}."] + \
                    [f"- {c['name']} — {c['type']} ({c['vendor']}), адрес {c['address']}" for c in res["controllers"][:60]]
            return _text("\n".join(lines + _notes(out)), data=res)
        if name == "me_online":
            real = not args.get("simulation")
            changes = [k for k in ("download", "start", "stop") if args.get(k)] + (["write"] if args.get("write") else [])
            if real and changes and not args.get("confirm"):
                return _text("Это настоящий контроллер, а " + ", ".join(changes) + " меняют работающее оборудование. "
                             "Спроси инженера и повтори с confirm: true только после его явного «да». Без оборудования "
                             "проверяй в симуляции: simulation: true.", True)
            write = args.get("write") or {}
            if not isinstance(write, dict):
                return _text("write: объект {переменная: значение}", True)
            job = {"action": "online", "file": os.path.abspath(str(args["file"])), "simulation": not real,
                   "download": bool(args.get("download")), "start": bool(args.get("start")), "stop": bool(args.get("stop")),
                   "read": [str(x) for x in args.get("read") or []], "write": {str(k): v for k, v in write.items()}}
            for key in ("ip", "node", "address", "gateway", "user", "password"):
                if args.get(key):
                    job[key] = str(args[key])
            out = _run(job, args)
            res = out["result"]
            # The job's legacy `downloaded` flag follows the login option, not an observed transfer.
            # Keep it for existing consumers, but never turn it into verified download evidence.
            download_requested = job["download"] or job["simulation"]
            res["download_verification"] = "unknown" if download_requested else "not_requested"
            lines = [f"Контроллер {res['controller']}: {res['target']}."]
            if (job["download"] or job["simulation"]) and res.get("build"):
                blines, res["build"] = _build_text(res["build"])
                rec_lines, res["record"] = _record(job["file"], res["build"])
                if res["build"]["verdict"] != "clean":
                    return _text("\n".join(lines + [res.get("note") or ""] + blines + _notes(out) + rec_lines), True, res)
                lines.extend(blines + rec_lines)
            lines.append(("Вход выполнен" + (", загрузка запрошена, перенос не подтверждён" if download_requested else ", загрузка не запрошена")
                          + (f", состояние: {res['state']}" if res.get("state") else "") + ".") if res.get("logged_in")
                         else "Вход не выполнен.")
            for title, key in (("Записано", "written"), ("Прочитано", "values")):
                rows = res.get(key) or {}
                bad = {k: v for k, v in rows.items() if not v["ok"]}
                if rows:
                    lines.append(f"{title}: {len(rows) - len(bad)} из {len(rows)}.")
                    lines += [f"- {k} = {v['value']}" for k, v in list(rows.items())[:60] if v["ok"]]
                    lines += [f"- НЕТ {k}: {v['error']}" for k, v in list(bad.items())[:60]]
            return _text("\n".join(lines + _notes(out)), data=res)
        if name == "me_background":
            if str(args["action"]) == "stop":
                gone = mehost.stop_listener()
                return _text("Machine Expert в фоне закрыт." if gone else "Machine Expert в фоне ещё делает задачу — "
                             "закроется после неё.", data={"stopped": gone, **mehost.listener()})
            st = mehost.listener()
            if not st["alive"]:
                off = "" if mehost.persistent() else " Постоянный режим выключен (SYSAI_ME_PERSIST=0)."
                return _text("Machine Expert в фоне не запущен: поднимется с первой задачей." + off,
                             data={**st, "persistent": mehost.persistent()})
            return _text(f"Machine Expert в фоне работает (процесс {st['pid']}), задач сделано: {st['jobs']}"
                         + (f"; сейчас: {st['job']}" if st["job"] else "; ждёт задачу") + ".",
                         data={**st, "persistent": mehost.persistent()})
        if name == "me_open":
            how = mehost.open_in_program(os.path.abspath(str(args["file"])))
            return _text(f"Открыто в Machine Expert: {args['file']} ({how}).")
        return _text(f"нет инструмента {name}", True)
    except (mehost.HostError, mesrc.SourceError, HardwareError) as exc:
        return _text(str(exc), True)
    except KeyError as exc:
        return _text(f"не хватает поля {exc}", True)
    except OSError as exc:
        return _text(f"файл: {exc}", True)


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
            _out({"jsonrpc": "2.0", "id": mid, "result": {"protocolVersion": str(params.get("protocolVersion") or PROTOCOL),
                  "capabilities": {"tools": {"listChanged": False}},
                  "serverInfo": {"name": "machine-expert", "title": "Machine Expert: проект, компиляция, контроллер",
                                 "version": VERSION},
                  "instructions": INSTRUCTIONS}})
        elif method == "ping":
            _out({"jsonrpc": "2.0", "id": mid, "result": {}})
        elif method == "tools/list":
            _out({"jsonrpc": "2.0", "id": mid, "result": {"tools": TOOLS}})
        elif method == "tools/call":
            _out({"jsonrpc": "2.0", "id": mid, "result": _call(str(params.get("name") or ""), params.get("arguments") or {})})
        else:
            _out({"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"Method not found: {method}"}})
    except Exception as exc:  # noqa: BLE001 — одна ошибка не должна ронять сервер
        if method == "tools/call":  # a crash of one tool is its answer: a JSON-RPC error reads to Hermes as a dead server
            import traceback
            where = traceback.extract_tb(exc.__traceback__)[-1:]
            at = f" ({os.path.basename(where[0].filename)}:{where[0].lineno})" if where else ""
            text = (f"Внутренняя ошибка инструмента {params.get('name')}: {type(exc).__name__}: {exc}{at}. Сервер работает; "
                    "проверьте аргументы и входные файлы (формат, обязательные поля) и повторите — если ошибка та же, "
                    "сообщите инженеру этот текст.")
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
