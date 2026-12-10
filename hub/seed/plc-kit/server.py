"""MCP-сервер plc-kit: читает, проверяет и собирает программу ПЛК (Schneider Machine Expert / CODESYS, ST и LD;
схема CFC читается и сохраняется).

Запускается синхронизатором на ПК (sysai-agent mcp plc-kit) и говорит по stdio построчным JSON-RPC 2.0. Доступы
(папки на чтение/запись) проверяет сам SYSAI по подписанным правилам до вызова — здесь только работа с файлами.
"""
import collections
import csv
import io
import json
import os
import re
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hwcat  # noqa: E402
import plcbuild  # noqa: E402
import plccard  # noqa: E402
import plccontracttools  # noqa: E402
import plcfind  # noqa: E402
import plcchan  # noqa: E402
import plciolist  # noqa: E402
import plcrefs  # noqa: E402
import plclink  # noqa: E402
import plcme  # noqa: E402
import plcmechanisms  # noqa: E402
import plcmodel  # noqa: E402
import plcformats  # noqa: E402
import plcgen  # noqa: E402
import plcintake  # noqa: E402
import plcpackage  # noqa: E402
import plcproj  # noqa: E402
import plcspec  # noqa: E402
import plcst  # noqa: E402
import plcstage  # noqa: E402
import plcunits  # noqa: E402
import plcstyle  # noqa: E402
import plctpl  # noqa: E402
import mekit  # noqa: E402

PROTOCOL = "2025-06-18"
VERSION = "2.23.5"
PATH = {"type": "string", "description": r"Проект ПЛК: файл .project Machine Expert, .export или PLCopen .xml из него, "
                                         r"либо папка с файлами .st (plc_export_st), например C:\Projects\line\plc"}
PROJECT = {"type": "string", "description": r"Файл проекта Machine Expert, например C:\Projects\line\plc\Line.project"}
INSTRUCTIONS = (
    "Приём материалов ПЛК: drawing-kit draw_project → plc_intake_start → карточки шкафов; "
    "plc_intake_read читает сохранённые карточки, plc_intake_clarify записывает один ответ инженера из текущей карточки. "
    "Это не проверка безопасности, не разрешение на генерацию, компиляцию или подключение. "
    "Программа ПЛК (Machine Expert / CODESYS, ST). Читать: plc_info → plc_pous → plc_pou; переменные и адреса — "
    "plc_variables, plc_addresses; теги для панели по Modbus — plc_hmi_tags; как проект построен — plc_style. "
    "Создавать: написать папку файлов .st (plc_export_st показывает пример на готовом проекте), проверить plc_check, "
    "собрать plc_build в PLCopen XML. До программы — plc_link: по моделям контроллера и панели из ТЗ решает связь "
    "(OPC UA или Modbus) и что из этого следует для переменных; plc_hmi_tags даёт теги панели под выбранную связь. "
    "Ход проекта «под ключ» отмечают plc_stage_update (его показывает окно «Агент SYSAI»). Файл .project Machine "
    "Expert читается и пишется здесь, без программы: все инструменты чтения работают прямо на нём; plc_project_build "
    "делает настоящий .project из папки ST и шаблона (готового проекта с тем же контроллером; plc_project_template "
    "вынимает из него программу) или записывает изменённые .st в существующий проект; plc_io — каналы контроллера и "
    "модулей с переменными, plc_io_map — поставить переменные на каналы. Компиляцию и загрузку в контроллер делает "
    "Machine Expert (инструмент machine-expert). Графические языки (LD/FBD/CFC) читаются как объявления и имена."
)


UNIT = {"type": "string", "description": "Контроллер объекта (id из facts.units: PLC1, PLC2…), когда их несколько: у каждого "
                                         "своя спецификация _work/spec/<id>.spec.json и своя папка _work/st/<id>"}
PAGE = 200       # rows of a table in one answer: the whole answer stays in the conversation and is paid for again
PAGE_MAX = 1000  # with every next request — so a table comes in pages, the whole of it goes to a file (out_file)
PAGING = {"limit": {"type": "integer", "minimum": 1, "maximum": PAGE_MAX,
                    "description": f"Сколько строк вернуть (по умолчанию {PAGE}, не больше {PAGE_MAX})"},
          "offset": {"type": "integer", "minimum": 0, "description": "С какой строки (0 — с первой): для следующей страницы"}}


def _ro(name, title, description, props, required=("path",)):
    return {"name": name, "title": title, "description": description,
            "inputSchema": {"type": "object", "properties": props, "required": list(required), "additionalProperties": False},
            "annotations": {"readOnlyHint": True, "openWorldHint": False}}


def _rw(name, title, description, props, required):
    t = _ro(name, title, description, props, required)
    t["annotations"] = {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False}
    return t


INTAKE_PROJECT = {"type": "string", "minLength": 1, "description": "Папка проекта с загруженными materials/"}
INTAKE_UNIT = {"type": "string", "minLength": 1, "description": "Точный id шкафа из текущей карточки приёма"}
INTAKE_SNAPSHOT = {"type": "string", "minLength": 1, "description": "Точный snapshot текущей карточки приёма"}
OWNERSHIP_QUESTION_PATTERN = r"^signal-(unit|mechanism|role|channel):"
BEHAVIOR_QUESTION_PATTERN = r"^behavior-[a-z][a-z0-9-]{0,47}(?::[A-Za-z0-9_.-]{1,96}){0,3}:mechanism:[a-f0-9]{24}$"
BEHAVIOR_ANSWER_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,255}$"
INTAKE_ANSWERS = {
    "type": "object",
    "description": "Одно решение инженера из текущей карточки: язык, среда разработки, принадлежность к шкафу и линии или ответ на её открытый вопрос",
    "oneOf": [
        {"properties": {"language": {"type": "string", "enum": ["st", "ld"]}},
         "required": ["language"], "additionalProperties": False},
        {"properties": {"ide": {"type": "string", "enum": ["machine_expert", "haiwell_happy"]}},
         "required": ["ide"], "additionalProperties": False},
        {"properties": {"cabinet_id": {"type": "string", "minLength": 1, "maxLength": 120},
                        "line_id": {"type": "string", "minLength": 1, "maxLength": 120}},
         "required": ["cabinet_id", "line_id"], "additionalProperties": False},
        {"properties": {"question": {"type": "string", "pattern": "^cpu-binding:"},
                        "answer": {"type": "string", "minLength": 1,
                                   "description": "Точная модель из expected_cpu открытого вопроса карточки"}},
         "required": ["question", "answer"], "additionalProperties": False},
        {"properties": {"question": {"type": "string", "pattern": OWNERSHIP_QUESTION_PATTERN},
                        "answer": {"oneOf": [{"type": "string", "minLength": 1}, {"type": "null"}],
                                   "description": "Точный id из choices или null для отзыва сохранённого ответа"}},
         "required": ["question", "answer"], "additionalProperties": False},
        {"properties": {"question": {"type": "string", "pattern": BEHAVIOR_QUESTION_PATTERN},
                        "answer": {"oneOf": [{"type": "string", "pattern": BEHAVIOR_ANSWER_PATTERN}, {"type": "null"}],
                                   "description": "Точный id из choices вопроса о поведении или null для отзыва"}},
         "required": ["question", "answer"], "additionalProperties": False},
        {"properties": {"question": {"type": "string", "minLength": 1, "not": {"anyOf": [{"pattern": "^cpu-binding:"}, {"pattern": OWNERSHIP_QUESTION_PATTERN}, {"pattern": "^behavior-"}]}},
                        "answer": {"type": ["array", "integer"], "items": {"type": "string"}}},
         "required": ["question", "answer"], "additionalProperties": False},
    ],
}
INTAKE_TOOLS = [
    _rw("plc_intake_start", "Приём материалов ПЛК",
        "По полному актуальному индексу draw_project создать отдельные карточки шкафов. Сначала вызовите "
        "drawing-kit draw_project для той же папки. Проверяет точные байты загруженных материалов. "
        "Не разрешает генерацию, компиляцию, подключение или HMI.",
        {"project_dir": INTAKE_PROJECT}, ("project_dir",)),
    _ro("plc_intake_read", "Карточки шкафов ПЛК",
        "Прочитать сохранённые карточки, источники и вопросы. Если материалы изменились, статус stale: "
        "снова вызовите draw_project и plc_intake_start. Старые карточки не использовать для ответов.",
        {"project_dir": INTAKE_PROJECT}, ("project_dir",)),
    _rw("plc_intake_clarify", "Ответ инженера по шкафу ПЛК",
        "Сохранить только явно полученное решение инженера для точного id шкафа и snapshot карточки. "
        "Не записывает свободные факты, не принимает утверждение готовности и не подтверждает оборудование.",
        {"project_dir": INTAKE_PROJECT, "unit": INTAKE_UNIT, "snapshot": INTAKE_SNAPSHOT, "answers": INTAKE_ANSWERS},
        ("project_dir", "unit", "snapshot", "answers")),
]
INTAKE_SCHEMAS = {t["name"]: t["inputSchema"] for t in INTAKE_TOOLS}


TOOLS = INTAKE_TOOLS + [
    _ro("plc_mechanism_plan_review", "Проверка привязок механизмов",
        "Проверить закреплённые контракты поведения, точки I/O и связи всего проекта. "
        "Профиль имён не является контрактом поведения. Не разрешает генерацию.",
        {"plan": plcmechanisms.PLAN}, required=("plan",)),
    _rw("plc_mechanism_save_draft", "Снимок черновика привязок",
        "Сохранить новый JSON-снимок без перезаписи. Структурные ошибки запрещают запись. "
        "Черновик не подтверждает проверку, компиляцию или испытание на ПЛК.",
        {"plan": plcmechanisms.PLAN, "out_file": {"type": "string"}}, ("plan", "out_file")),
    _ro("plc_info", "Сведения о проекте ПЛК",
        "Прочитать проект ПЛК: контроллер, задачи (период, какие программы вызывают), сколько программ, блоков и функций, "
        "сколько на ST и сколько графических, списки глобальных переменных, сколько переменных с адресами и сколько "
        "доступно панели по Modbus. У файла .project — ещё дерево объектов, устройства, сколько каналов ввода-вывода "
        "занято переменными и сколько переменных опубликовано в OPC UA. С этого начинают разбор.", {"path": PATH}),
    _ro("plc_pous", "Программы и блоки",
        "Список POU: имя, вид (program / function_block / function), язык, папка проекта (folder: «A/B», пусто — вне "
        "папок), сколько строк, сколько входов и выходов.",
        {"path": PATH}),
    _ro("plc_pou", "Текст программы или блока",
        "Объявление и код ST одного POU, списка глобальных переменных или типа данных — как в Machine Expert.",
        {"path": PATH, "name": {"type": "string", "description": "Имя POU, списка переменных (GVL) или типа"}},
        ("path", "name")),
    _ro("plc_variables", "Переменные",
        "Таблица переменных: где объявлена, имя, тип, адрес (%MX, %MW, %IX, %QX), начальное значение, комментарий, "
        "группа (комментарий-заголовок перед ней), регистр и бит Modbus. filter — подстрока имени или комментария; "
        f"scope — только из этого списка или POU; addressed — только с адресом. Отвечает страницами по {PAGE} строк "
        "(count — сколько всего): ищите нужное через filter и scope, а не листайте всю таблицу.",
        {"path": PATH, "filter": {"type": "string"}, "scope": {"type": "string"},
         "addressed": {"type": "boolean", "description": "Только переменные с адресом"}, **PAGING}),
    _ro("plc_addresses", "Карта адресов",
        "Занятые диапазоны по областям (%M, %I, %Q), первое свободное слово и бит, как контроллер считает биты (по байтам "
        "или по словам) и пересечения: один адрес у двух переменных, слово %MW поверх битов %MX того же регистра.",
        {"path": PATH}),
    _ro("plc_hmi_tags", "Теги для панели",
        "Переменные, которые увидит панель. Modbus (адреса %M): имя, тип, комментарий, регистр, бит и адрес в записи "
        "Weintek (4x — регистр с единицы, 4x_Bit — регистр и две цифры бита). OPC UA (link: opcua или так сказано в "
        "project.json): переменные простых типов из опубликованных списков — имя «GVL.Имя», тип и node; поле "
        "add_tags готово для cmtp_edit (ebpro-cmtp). out_file — записать CSV со всеми тегами (так и берите всю "
        f"таблицу: в ответе — страница из {PAGE} строк и count); filter — подстрока имени, комментария или группы.",
        {"path": PATH, "filter": {"type": "string"}, **PAGING,
         "link": {"type": "string", "enum": ["modbus", "opcua"], "description": "Связь; по умолчанию — из project.json, иначе Modbus"},
         "out_file": {"type": "string", "description": r"Куда записать CSV (в разрешённой на запись папке)"}}),
    _ro("plc_tag_check", "Теги панели против программы",
        "Сверить теги панели с программой ПЛК (связь OPC UA): каких переменных в программе нет (missing), у каких другой "
        "тип (type), у каких номер node не тот, что даёт контроллер M241 / M251 этому имени (node), какие не простого "
        "типа (not_plain). tags — имена или записи {name, type, node} (ответ cmtp_tags инструмента ebpro-cmtp); "
        "tags_file — файл JSON с ними. Перед сдачей экранов список missing должен быть пуст.",
        {"path": PATH, "tags": {"type": "array", "items": {"type": ["string", "object"]}},
         "tags_file": {"type": "string", "description": "Файл JSON: список тегов или {tags: [...]}"}}),
    _ro("plc_check", "Проверка",
        "Что видно по тексту до компиляции: незакрытые IF/CASE/FOR, скобки, присваивание без «;», имена, которых нет ни в "
        "POU, ни в GVL, повторные объявления, неизвестные типы, пересечения адресов, задачи, вызывающие несуществующие "
        f"программы. Пустой список — не гарантия компиляции: собирает Machine Expert. Сначала ошибки, по {PAGE} "
        "замечаний на страницу; summary — сколько всего. Что проверять: path — файл или папка, ответ как всегда; либо "
        "project_dir (и unit, когда шкафов несколько) — программа шкафа из _work/st: тогда она ещё и сверяется с "
        "выбором этого шкафа в pipeline.json (язык, связь): расхождения — предупреждения с where «выбор», а в ответе "
        "path (какая папка прочитана) и choice (что выбрано и откуда взято); по спецификации шкафа называются механизмы "
        "одного вида на разных блоках. При любом вызове — блок, объявленный и не использованный: предупреждение с "
        "именем блока и файла.",
        {"path": PATH, "project_dir": {"type": "string", "description": "Папка проекта — вместо path: проверяется "
                                       "программа шкафа из _work/st и сверяется с его выбором"}, "unit": UNIT,
         "mechanism_plan": plcmechanisms.PLAN,
         "mechanism_controller": {"type": "string", "description": "Контроллер программы в mechanism_plan"}, **PAGING},
        required=()),
    _ro("plc_style", "Стиль проекта",
        "Как проект построен: программы и их роли, классы механизмов (функциональные блоки: входы, выходы, таймеры), их "
        "экземпляры, правила имён, группы переменных, диапазоны адресов. По этому пишут следующий проект в том же стиле. "
        "out_file — записать страницу Markdown.",
        {"path": PATH, "out_file": {"type": "string", "description": r"Куда записать .md (в разрешённой на запись папке)"}}),
    _rw("plc_style_save", "Сохранить стиль проекта",
        "Разобрать готовый проект и записать его манеру как именованный стиль (Vendor, OPO_TM241_ST): регистр имён, "
        "суффикс классов, группы глобального списка, плотность и язык комментариев, роли программ. Потом "
        "plc_generate(style=...) пишет следующий проект в этой же манере. name — как стиль будут выбирать: под этим "
        f"именем он встаёт в меню «Выбор», поэтому только {plcstyle.NAME_RULE}; другое имя — отказ. "
        "note — откуда он и чем примечателен. folder — своя папка стилей (по умолчанию ~/.sysai/styles).",
        {"path": PATH, "name": {"type": "string", "description": "Имя стиля латиницей, например Vendor или OPO_TM241_ST"},
         "note": {"type": "string", "description": "Заметка: откуда снят, чем примечателен"},
         "folder": {"type": "string", "description": r"Папка стилей, например C:\Projects\_styles"}},
        ("path", "name")),
    _ro("plc_style_list", "Сохранённые стили",
        "Какие стили уже сняты: имя, заметка, из какого проекта, регистр имён, суффикс классов, сколько программ и "
        "классов. Стиль, сохранённый раньше под именем, которое меню «Выбор» не принимает, назван с пометкой «в меню "
        "не попадёт». Пусто — стилей ещё нет, снимите первый через plc_style_save.",
        {"folder": {"type": "string", "description": r"Папка стилей, например C:\Projects\_styles"}}, ()),
    _ro("plc_style_show", "Стиль целиком",
        "Сохранённый стиль как Markdown: программы и их роли, классы механизмов, правила имён, группы, адреса. "
        "out_file — записать страницу в файл.",
        {"name": {"type": "string", "description": "Имя стиля"},
         "folder": {"type": "string", "description": r"Папка стилей, например C:\Projects\_styles"},
         "out_file": {"type": "string", "description": r"Куда записать .md"}},
        ("name",)),
    _ro("plc_link", "Связь панели и контроллера",
        "По моделям контроллера и панели решить, как панель говорит с ПЛК: OPC UA (оба умеют — переменные по именам, "
        "без адресов) или Modbus TCP / RTU (адреса %M). Модели можно назвать (controller, panel) или дать текст ТЗ "
        "(text) — инструмент найдёт в нём модели и слова о связи; wish — что просит заказчик. В ответе: link, почему, "
        "разрешение панели, что записать в project.json, что делать дальше и что спросить у инженера (ask), если "
        "решить нельзя. Вызывают до написания программы.",
        {"controller": {"type": "string", "description": "Модель контроллера, например TM241CE40R"},
         "panel": {"type": "string", "description": "Модель панели, например cMT3072X или MT8071iE"},
         "wish": {"type": "string", "description": "Связь, названная заказчиком: OPC UA, Modbus TCP, Modbus RTU"},
         "text": {"type": "string", "description": "Текст ТЗ или спецификации: модели и связь будут найдены в нём"}}, ()),
    _rw("plc_package", "Пакет заказчику",
        "Собрать всё для отправки заказчику в _package/<имя>/ и архив <имя>.zip: программа (plc/), проект панели "
        "(hmi/), документы (docs/), спецификация и заметки. Каждый файл с контрольной суммой (manifest.json), отчёт "
        "PACKAGE.md — что проверено машиной и что инженер должен проверить вручную. Статус «готов к отправке» только "
        "когда все этапы объёма закрыты и компиляция подтверждена этапом build; иначе — черновик с причинами. "
        "Вызывать после plc_stage_update.",
        {"project_dir": {"type": "string", "description": r"Папка проекта, например C:\Users\me\Documents\SYSAI Проекты\Линия 1"},
         "name": {"type": "string", "description": "Имя пакета (по умолчанию — имя папки проекта)"}},
        ("project_dir",)),
    _rw("plc_stage_update", "Отметить этап проекта",
        "Ход проекта «под ключ» в pipeline.json папки проекта — его показывает окно «Агент SYSAI» полосой этапов: "
        "materials, decisions, plc, build, hmi, docs. state: work (начал), done (готов), problem (нужен инженер — в "
        "note что именно), todo. Этап build словом не закрывается: done принимается, только пока рядом с файлом "
        "проекта шкафа лежит запись о чистой сборке именно этого файла — <файл проекта>.build.json; её пишет me_build, "
        "me_create или me_update при чистой сборке либо окно по кнопке инженера «Скомпилировалось». Записи нет, она не "
        "о чистой сборке или файл изменён после неё — отказ с названием файла. Аргумента, которым запись можно "
        "создать, у этого инструмента нет; сами файл записи не пишите. В ответе у build — evidence: состояние записи, "
        "файл, источник (проверил инструмент / подтвердил инженер) и время; файл проекта изменён после компиляции — "
        "этап показан как todo, что бы ни стояло в pipeline.json. facts — решения и итоги: scope, controller, panel, resolution, link, language, style, "
        "machine_expert, project_file, hmi_file, doc_file. scope — объём проекта, его выбирает человек при создании: "
        "full (полностью), plc (только ПЛК — этап hmi пропущен), hmi (только экраны — пропущены plc и build); "
        "пропущенный этап (skipped) не мешает закрыть следующие и не бывает next. language — st или ld. "
        "Без stage — только прочитать ход и записать facts. Несколько контроллеров на объекте (две линии, два шкафа): "
        "facts.units — их список из plc_units, facts.order — parallel (все сразу, этап за этапом) или sequential (по "
        "очереди: полоса получает шаги «ПЛК 1», «ПЛК 2»…); тогда plc, build, hmi отмечаются для каждого: unit — его id "
        "(PLC1, PLC2), а в ответе next_unit — чей этап следующий. facts.units меняет только названные контроллеры, "
        "остальные остаются как были: решение одного (связь PLC2) пишите списком из одного его; убрать контроллер с "
        "объекта — facts.drop_units: [\"PLC2\"]. В ответе extra — лишние "
        "файлы в plc/, hmi/, docs/ (там только результат: .project, проект панели, .docx): перенесите их в _work/. "
        "В ответе model — уровень модели для следующего этапа и причина (написание программы на несколько шкафов, без "
        "образца, лестницей Machine Expert или на 20 и больше механизмов — сильный уровень, остальное — уровень "
        "профиля; администратор может закрепить уровень); model_note — уровень сменился: модель разговора между "
        "сообщениями ставит окно «Агент SYSAI», сами ход не заканчивайте.",
        {"project_dir": {"type": "string", "description": r"Папка проекта, например C:\Users\me\Documents\SYSAI Проекты\Линия 1"},
         "stage": {"type": "string", "enum": [k for k, _, _ in plcstage.STAGES]},
         "state": {"type": "string", "enum": list(plcstage.STATES)},
         "note": {"type": "string", "description": "Одна-две фразы: что сделано или что мешает"},
         "unit": {"type": "string", "description": "Контроллер (id из facts.units: PLC1, PLC2…) — для plc, build, hmi, "
                                                   "когда контроллеров несколько"},
         "facts": {"type": "object", "description": "Например {\"controller\": \"TM241CE40R\", \"link\": \"opcua\"}"}},
        ("project_dir",)),
    _rw("plc_spec_new", "Новая спецификация проекта",
        "Создать пустую спецификацию проекта — _work/spec/project.spec.json: project (name, controller, panel, link, "
        "template), expected (сколько механизмов и сигналов на схеме — пересчитайте по схеме до того, как выписывать), "
        "types (виды механизмов: какие сигналы in/out у вида обязаны быть, какие optional), mechanisms ({id, type, title, "
        "in: {сигнал: \"Устройство.Канал\"}, out, params, interlocks: {requires_running, stops}, src}), signals (сигналы "
        "вне механизмов: {id, title, dir, channel, src}). В файле два вида механизмов как образец записи. Заполняйте его "
        "по материалам вместо длинных выписок в разговоре: программа, каналы и экраны делаются по нему. Решённое (контроллер, "
        "панель, связь из facts, у нескольких контроллеров — из facts.units по unit) записывается в project сразу. Каналы "
        "пишутся по plc_channels — шаблон для этого не нужен.",
        {"project_dir": {"type": "string", "description": "Папка проекта: файл ляжет в _work/spec/project.spec.json"},
         "unit": UNIT,
         "out_file": {"type": "string", "description": "Или свой путь к файлу .json"},
         "overwrite": {"type": "boolean"}}, ()),
    _ro("plc_spec_check", "Проверка спецификации",
        "Проверить спецификацию проекта: поля, повторы id, полнота (на схеме expected.mechanisms / expected.signals — "
        "столько же в спецификации; у каждого механизма есть все сигналы его вида), каналы («Устройство.Канал», один "
        "канал — один сигнал, вход не на выходе), блокировки называют существующие механизмы. template_file — шаблон "
        "или собранный .project: тогда каждый канал ищется в контроллере (есть ли, вход или выход) и считается, сколько "
        "каналов свободно; без шаблона — в контроллере и модулях project.controller по каталогу (plc_channels). "
        "Каналы на Module_N, которого project.controller не называет, — одна ошибка: какой модуль, какие каналы, что "
        "записать (summary.absent_modules); программа с ней не генерируется. "
        f"Шаблон для этого не нужен. В ответе summary и замечания, сначала ошибки, по {PAGE} на страницу. io_map: true — "
        "добавить готовые changes для plc_io_map (переменная «<id>_<сигнал>»). Этап materials закрывают при "
        "summary.complete. model_note в ответе — по этой спецификации следующий этап идёт на другом уровне модели, чем "
        "записан в pipeline.json (спецификацию написали после того, как уровень выбран): вызовите plc_stage_update с "
        "одной project_dir.",
        {"project_dir": {"type": "string", "description": "Папка проекта (спецификация — _work/spec/project.spec.json)"},
         "unit": UNIT,
         "file": {"type": "string", "description": "Или путь к файлу спецификации"},
         "template_file": {"type": "string", "description": "Шаблон или проект .project — сверить каналы с контроллером"},
         "drawing": {"type": "string", "description": "Схема PDF: каждый механизм с двигателем на схеме должен быть в "
                     "спецификации (у механизма drawing — его номер на схеме)"},
         "io_map": {"type": "boolean", "description": "Вернуть changes для plc_io_map"}, **PAGING}, ()),
    _rw("plc_generate", "Программа по спецификации",
        "Для приёма документов генерирует только проверенный offline-черновик Machine Expert ST из актуальных "
        "подтверждений PLC и локального каталога. Требует project_dir, unit и явное расписание; не компилирует и не перезаписывает. "
        "Для legacy: написать программу ПЛК по спецификации проекта — кодом, без модели: каналы и привязка (IO, BIND, BIND_OUT, «!» у "
        "канала — нормально замкнутый контакт), сигналы (Signals), команды и состояния для панели (HMI: опубликованы в "
        "OPC UA или с адресами %M для Modbus), блок на механизм (свой блок вида — types.<вид>.fb и pins, иначе "
        "встроенный FB_Mech; в карточке выбранного стиля у вида есть свой блок — FB_Mech не ставится: ошибка с видом, "
        "блоком карточки и номером стиля), защиты (faults, pulse — датчик скорости), блокировки (interlocks), маршруты (routes: пуск "
        "от конца потока, останов от начала), задача и project.json. Одна спецификация — всегда один и тот же текст. "
        "Файлы генератора перезаписываются, ваши файлы в той же папке не трогаются (свои программы — в "
        "project.programs). После записи папка проверяется (plc_check). В ответе: что записано, выходы, которыми ничто "
        "не управляет, блок каждого вида механизма (blocks: свой или общий и почему общий), замечания и io_map — changes "
        "для plc_io_map после plc_project_build. Шаблон .project не нужен: "
        "каналы берутся из спецификации (plc_channels). Только Machine Expert ST. Для legacy Haiwell — hawell_export.",
        {"project_dir": {"type": "string", "description": "Папка проекта: спецификация _work/spec/project.spec.json → _work/st"},
         "unit": UNIT,
         "spec_file": {"type": "string", "description": "Или путь к файлу спецификации"},
         "out_dir": {"type": "string", "description": r"Или своя папка для файлов .st"},
         "style": {"type": "string", "description": "Без него берётся стиль, выбранный в «Выборе» для этого шкафа. Имя "
                   "сохранённого стиля (plc_style_list): писать в той же манере — регистр имён, суффикс классов, "
                   "группы; или номер проекта-образца («630-01-ST»): программа пишется по его блокам. Имя, которого "
                   "нет ни среди сохранённых стилей, ни среди карточек стиля, ни среди проектов библиотеки "
                   "образцов, — ошибка со списком доступных"},
         "style_source": {"type": "string", "enum": ["saved", "card", "reference"], "description": "Источник при совпадении ID стилей"},
         "style_folder": {"type": "string", "description": r"Папка стилей legacy"},
         "schedule": {"type": "object", "required": ["tasks", "instances"], "additionalProperties": False,
                      "description": "Явное расписание только для проверенного черновика; ключи instances — точные ID механизмов источника",
                      "properties": {
                          "tasks": {"type": "array", "items": {"type": "object", "additionalProperties": False,
                                    "required": ["name", "program", "period_ms", "priority"],
                                    "properties": {"name": {"type": "string"}, "program": {"type": "string"},
                                                   "period_ms": {"type": "integer"}, "priority": {"type": "integer"}}}},
                          "instances": {"type": "object", "additionalProperties": {"type": "object", "additionalProperties": False,
                                        "required": ["task", "fb_type", "mode", "restart"],
                                        "properties": {key: {"type": "string"} for key in
                                                       ("task", "fb_type", "mode", "restart", "fault_status")}}}}}}, ()),
    _rw("plc_export_st", "Проект в папку ST",
        "Разложить проект в папку: по файлу .st на каждый POU, список переменных и тип + project.json (контроллер, задачи). "
        "В таком виде проект читают, правят и пишут с нуля; plc_build собирает папку обратно.",
        {"path": PATH, "out_dir": {"type": "string", "description": r"Папка для файлов .st (в разрешённой на запись)"}},
        ("path", "out_dir")),
    _rw("plc_build", "Собрать PLCopen XML",
        "Собрать папку файлов .st в PLCopen XML для Machine Expert («Проект → Импорт PLCopenXML…»). Сначала проверка "
        "(plc_check): с ошибками файл не пишется, если не force. Графические POU в XML не попадают.",
        {"src_dir": {"type": "string", "description": r"Папка с файлами .st и project.json"},
         "out_file": {"type": "string", "description": r"Куда записать .xml (в разрешённой на запись папке)"},
         "force": {"type": "boolean", "description": "Записать и с ошибками проверки (черновик)"}},
        ("src_dir", "out_file")),
    _ro("plc_formats", "Форматы файла: программа ПЛК и экраны панели",
        "Два разных вида, путать нельзя. ПЛК: Machine Expert (.project, ST и LD, схему CFC читает и сохраняет), "
        "Haiwell Happy (.gpc, только LD). "
        "Панель: ONI (.fsprj, это русская сборка Flexem Studio), EasyBuilder (.cmtp, Weintek). У каждого — id, "
        "название, вид (kind: plc или hmi), лого (icon), читаем ли (read) и пишем ли (write). У панелей рядом "
        "ещё и список разрешений экрана: панели разные, экран под 1024×768 на 800×480 не влезает. Разрешение "
        "берут по модели панели (hw_panel), список — только для панели, которой нет в каталоге или у которой нет "
        "своего экрана. По этому списку спрашивают «в каком формате», показывая лого у варианта. "
        "Готовность — проверено на настоящем файле, а не «код написан».",
        {"kind": {"type": "string", "enum": ["plc", "hmi"],
                  "description": "Только программы ПЛК или только экраны панели; пусто — всё"}},
        ()),
    _ro("hw_panel", "Панель оператора по модели: разрешение экрана",
        "Найти панель по тому, как она записана в ТЗ, схеме или спецификации («cMT3072XH», «МТ8071iЕ», «ETG-CP-070»), "
        "в каталоге всех панелей Weintek (EasyBuilder Pro 6.10 — какие модели знает программа) и ONI: марка, программа, "
        "диагональ, разрешение экрана, источник (лист данных производителя). Разрешение экранов проекта берётся отсюда, "
        "а не вопросом инженеру. Не нашлась (found: false) — модели нет: показать инженеру похожие (candidates) и "
        "спросить, какая панель на самом деле; разрешение не угадывать. Без model — весь список (vendor — одной марки).",
        {"model": {"type": "string", "description": "Модель панели как в документе: «cMT3072XH», «Weintek MT8071iE 7\"»"},
         "vendor": {"type": "string", "description": "weintek или oni — при выводе списка"}},
        ()),
    _ro("hw_plc", "Контроллер и модули расширения: каналы и сколько модулей встаёт",
        "Найти контроллер и модули по записи «T60S0T + H40DI + 2×H64XDT» или «TM241CE40T, TM3DI16, TM3DQ16T» в "
        "каталоге Haiwell (модули из самой Happy) и Schneider (M241 и модули TM3): каналы DI/DO/AI/AO итогом, "
        "сколько модулей ставится на этот процессор (Haiwell T/H/N — 7, AT/AH — 15, C — ни одного; Modicon — 7, "
        "с TM3XTRA1 + TM3XREC1 — 14) и что не так (problems: перебор модулей, модель не из каталога, чужая марка). "
        "Без config — список процессоров и модулей (vendor — одной марки).",
        {"config": {"type": "string", "description": "Процессор и модули: «T60S0T + H40DI + 2×H64XDT»"},
         "vendor": {"type": "string", "description": "haiwell или schneider — при выводе списка"}},
        ()),
    _ro("plc_channels", "Имена каналов контроллера по каталогу — без шаблона",
        "Как называются входы и выходы контроллера и его модулей — для каналов спецификации, когда шаблона .project "
        "ещё нет (он и не нужен, чтобы писать спецификацию и программу). Machine Expert (M241 + TM3): входы процессора "
        "DI.I0…, выходы DQ.Q0…, модули на шине — Module_1, Module_2… по порядку (так их называет сама программа; "
        "сверено с проектами Достоево, Родина, Terra). Haiwell: адреса X0…, Y0…, каждый модуль с ближайшего кратного 8 "
        "(T60S0T — X0…X35, H40DI — с X40). controller — модель с модулями по порядку на шине («TM241CE40T + 2×TM3DI32K + "
        "TM3DQ16T», «T60S0T + H40DI») или project_dir (+ unit) — тогда берётся project.controller спецификации, а нет её — "
        "controller из facts. Модуль, переименованный инженером в Machine Expert (IN1, OUT2), — только в шаблоне: plc_io.",
        {"controller": {"type": "string", "description": "«TM241CE40T + 2×TM3DI32K + TM3DQ16T» или «T60S0T + H40DI»"},
         "project_dir": {"type": "string", "description": "Или папка проекта"}, "unit": UNIT,
         "all": {"type": "boolean", "description": "Вернуть все каналы списком (rows), а не только первый и последний"}},
        ()),
    _ro("plc_templates", "Библиотека шаблонов Machine Expert",
        "Шаблоны .project (контроллер с модулями, без программы), которые агент берёт сам, а не спрашивает у инженера. "
        "Ищет в папках SYSAI_ME_TEMPLATES, <SYSAI>/templates/me, <проект>/materials и <проект>/_work/templates. "
        "С controller (или project_dir + unit — тогда project.controller спецификации) — какой шаблон подходит: "
        "тот же контроллер и те же модули на шине по порядку; иначе — ближайшие и чем они отличаются. "
        "plc_project_build без template_file берёт подходящий шаблон отсюда сам.",
        {"controller": {"type": "string", "description": "«TM241CE40T + 3×TM3DI32K + TM3DQ32TK»"},
         "project_dir": {"type": "string"}, "unit": UNIT,
         "folder": {"type": "string", "description": "Ещё папка с шаблонами (например, папка с диска)"}},
        ()),
    _ro("me_devices", "Дерево устройств Machine Expert 2.2: TM241 и модули TM3",
        "Идентификаторы устройств Machine Expert 2.2 (type, id, version из репозитория устройств ME 2.2) для "
        "контроллера TM241 и модулей TM3 на шине, по порядку слотов. Проверяет лимит: 7 модулей, 14 с TM3XTRA1 + "
        "TM3XREC1. Нужен, чтобы собрать проект без донора: объект устройства берёт эти type/id/version. Ошибка — "
        "модели нет в каталоге, для неё нет описания в ME 2.2 (ошибка называет, что есть) или это TM2 / картридж "
        "TMC4 / TM4 — их в дерево проекта не ставим.",
        {"controller": {"type": "string", "description": "Контроллер: «TM241CE40R»"},
         "modules": {"type": "array", "items": {"type": "string"}, "description": "Модули TM3 по порядку: [\"TM3DI16\", \"TM3DQ16T\"]"}},
        ("controller",)),
    _ro("plc_units", "Первый прогон: контроллеры объекта",
        "Быстрый первый прогон по схемам и ТЗ: какие контроллеры на объекте (у каждой линии / шкафа — свой), в какой "
        "среде делается каждый (Schneider M241/M251/M262 — Machine Expert, языки ST и LD; Haiwell — Haiwell Happy, "
        "только LD), какие связи умеют контроллер и панель вместе и какую рекомендую (OPC UA, Modbus TCP, Modbus RTU), "
        "разрешение панели, стиль — проекты-образцы компании той же среды (библиотека plc_refs_build), «рекомендую» "
        "на том же контроллере; что не сходится (problems) и что спросить (ask). С project_dir модули шкафа встают в "
        "controller сами, где листы схемы называют их одним способом (bus — что встало); чего листы не говорят — один "
        "вопрос в ask_scheme с ключом modules:<src>, ответ инженера — plc_findings {answer} и plc_units снова. "
        "Ответ facts — записать в pipeline "
        "(plc_stage_update facts) после того, как человек выбрал язык и связь в карточках. units — по одному на "
        "контроллер: {id, title, controller, panel, language, link, style, cabinet, src, panel_program}; order — parallel "
        "или sequential. Среда панели (panel_programs, в facts — choices.panels): EasyBuilder Pro и ONI Visual Studio; "
        "у каждой — связи, которые её панели умеют с этим контроллером, и отдельно те, о которых каталог молчит "
        "(links_unknown — это «неизвестно», не «не умеет»); недоступна только та, ни одна панель которой связи не умеет. "
        "panel_program — среда, выбранная в «Выборе»: список связей считается по ней, модель панели под неё — в ask.",
        {"units": {"type": "array", "items": {"type": "object"},
                   "description": "[{\"title\": \"Шкаф 1 · приёмка\", \"controller\": \"TM241CE40R\", \"panel\": "
                                  "\"cMT3072XH\", \"src\": \"Э3 лист 2\"}, {\"controller\": \"T60S0T\", …}]"},
         "order": {"type": "string", "enum": list(plcunits.ORDERS)},
         "project_dir": {"type": "string", "description": "Папка проекта: без units контроллеры, модули и панели "
                                                         "найдутся по её схемам (один прогон drawing-kit в _work/drawing); "
                                                         "id прошлого прогона (PLC1, PLC2) сохраняются за теми же шкафами"},
         "library": {"type": "string", "description": "Библиотека образцов (по умолчанию SYSAI\\references\\_library): "
                                                     "её проекты той же среды — карточки поля «Стиль»"}},
        ()),
    _ro("hw_modules", "Модули расширения под каналы объекта — экономно",
        "Подобрать модули расширения под число каналов объекта: сначала каналы процессора, на остаток — модули его "
        "серии (Haiwell T/H/N — H и S, AT/AH/AC — A; Modicon — TM3), так чтобы лишних каналов было меньше всего, а при "
        "равенстве — меньше модулей (на 12 входов — 16-канальный, не 32). reserve — запас (0.1 = 10 %, по умолчанию). "
        "Предел модулей процессора проверяется; не влезло — меньше модулей покрупнее, иначе problems. С given — "
        "сравнить с конфигурацией из документов и сказать, где модуль больше нужного.",
        {"controller": {"type": "string", "description": "Процессор: «T60S0T», «TM241CE40R»"},
         "di": {"type": "integer", "minimum": 0}, "do": {"type": "integer", "minimum": 0},
         "ai": {"type": "integer", "minimum": 0}, "ao": {"type": "integer", "minimum": 0},
         "reserve": {"type": "number", "minimum": 0, "maximum": 1, "description": "Запас каналов: 0.1 — 10 %"},
         "output": {"type": "string", "enum": ["relay", "transistor"],
                    "description": "Выходы модулей: реле или транзистор (по умолчанию — как у процессора)"},
         "given": {"type": "string", "description": "Конфигурация из документов для сравнения: «T60S0T + H40DI + 2×H64XDT»"}},
        ("controller",)),
    _rw("plc_export", "Сохранить программу в формате",
        "Записать программу в выбранном формате: format — me, oni или hawell (plc_formats покажет, что готово). "
        "Для me это тот же сборщик, что plc_project_build: src_dir, template_file, out_file. Формат, который ещё "
        "не разобран, честно отвечает, чего не хватает, и файла не пишет.",
        {"format": {"type": "string", "description": "me, oni или hawell"},
         "src_dir": {"type": "string", "description": r"Папка ST, например C:\Projects\line\_work\st"},
         "template_file": {"type": "string", "description": r"Шаблон .project с тем же контроллером"},
         "out_file": {"type": "string", "description": r"Куда записать, например C:\Projects\line\plc\Line.project"},
         "overwrite": {"type": "boolean", "description": "Заменить существующий файл"},
         "keep_program": {"type": "boolean", "description": "Оставить программу шаблона"},
         "io": {"type": "string", "description": "clear | keep — что делать с каналами шаблона"}},
        ("format",)),
    _rw("plc_project_build", "Проект Machine Expert из папки ST или лестницы",
        "Записать папку ST в настоящий файл .project — без Machine Expert. POU на лестнице пишется в том же файле "
        ".st блоком {LD} … {/LD} (строка — цепь, `AND` последовательно, `OR` параллельно, `(S)`/`(R)`/`(N)` у "
        "катушки): такая программа попадает в проект рисованным телом LD, как его пишет сам Machine Expert. "
        "С template_file — новый проект: шаблон (файл "
        ".project с тем же контроллером, модулями и библиотеками; годится готовый проект прошлых лет или шаблон из "
        "plc_project_template) + программа из папки: типы, списки переменных, функции, блоки, программы, задачи из "
        "project.json, при связи OPC UA — список публикуемых переменных; программа самого шаблона вынимается "
        "(keep_program — оставить и сопоставить по именам). Без template_file — обновление: out_file уже есть, "
        "изменённые .st получают новый текст, новые объекты добавляются, остальное в проекте не трогается. "
        "Подпапка папки ST — папка проекта: файл Mechanisms/Noria.st встаёт в папку Mechanisms (вложенные — «A/B»); "
        "объект, который в проекте уже есть, переносится в папку своего файла и назван в ответе, файл с верхнего "
        "уровня объект не двигает; подпапки на «.» и «_» и подпапки со своим project.json не читаются. Сначала "
        "plc_check: с ошибками файл не пишется — исправьте .st. После записи файл читается обратно и сверяется с "
        "папкой, а каналы ввода-вывода — с программой: шаблон хранит на каналах переменные своей прежней программы, "
        "и канал с переменной, которой в новой программе нет, Machine Expert не скомпилирует (io: drop_undeclared "
        "снимает такие, clear — все). io_map.json называет устройство, которого в проекте нет (модуль не назван в "
        "project.controller, его нет в шаблоне или в готовом файле), — файл не пишется, ответ одна ошибка: какие "
        "модули, какие каналы, что исправить (written: false, absent_devices). "
        "Проверенный черновик ST/LD требует актуальных источников и точного io_map.json. Сборка без частичной записи: "
        "полная сверка привязок до публикации файла. Компилирует Machine Expert (machine-expert: me_build).",
        {"src_dir": {"type": "string", "description": r"Папка с файлами .st и project.json"},
         "out_file": {"type": "string", "description": r"Файл .project: куда записать новый или какой обновить"},
         "template_file": {"type": "string", "description": "Шаблон: .project с контроллером и модулями (для нового проекта)"},
         "keep_program": {"type": "boolean", "description": "Оставить программу шаблона (объекты сопоставляются по именам)"},
         "overwrite": {"type": "boolean", "description": "Заменить out_file, если он уже есть (для нового проекта)"},
         "io": {"type": "string", "enum": list(plcproj.IO_MODES),
                "description": "Переменные шаблона на каналах: keep — оставить (по умолчанию), drop_undeclared — снять "
                               "те, которых нет в программе, clear — снять все"}},
        ("src_dir", "out_file")),
    _rw("plc_project_template", "Шаблон из готового проекта",
        "Сделать из готового .project шаблон: программа (программы, блоки, списки, типы, папки) вынимается, остаются "
        "контроллер с модулями и их настройками, библиотеки, конфигурация задач, настройки проекта. Каналы "
        "ввода-вывода сохраняют переменные прежней программы — посмотрите plc_io и объявите их в новой программе или "
        "переназначьте plc_io_map; clear_io — снять переменные со всех каналов (чистый шаблон).",
        {"path": PROJECT, "out_file": {"type": "string", "description": r"Куда записать шаблон .project"},
         "overwrite": {"type": "boolean"},
         "clear_io": {"type": "boolean", "description": "Снять переменные со всех каналов ввода-вывода"},
         "to_library": {"type": "boolean", "description": "Положить в библиотеку шаблонов (plc_templates): каналы "
                        "очищаются, имя — по контроллеру и модулям; out_file не нужен"}}, ("path",)),
    _ro("plc_io", "Каналы ввода-вывода",
        "Каналы контроллера и модулей из файла .project с переменными на них: устройство, канал (I0, Q3, IW0…), "
        "направление, тип, описание, переменная. «Application.Имя» — переменная программы; new_variable — переменную "
        "объявляет сама привязка. device — только это устройство; free — только свободные каналы; filter — подстрока "
        f"канала, переменной или описания. Отвечает страницами по {PAGE} строк (count — сколько всего).",
        {"path": PROJECT, "device": {"type": "string"}, "free": {"type": "boolean"}, "filter": {"type": "string"}, **PAGING}),
    _rw("plc_io_list", "IO-лист",
        "Таблица Excel сигналов ввода-вывода по программе из plc_generate: модуль, канал, переменная, направление, "
        "тип, механизм, описание. Берёт io_map.json из папки программы. Кладите в docs/ или _work/docs/.",
        {"src_dir": {"type": "string", "description": "Папка программы (out_dir plc_generate)"},
         "out_file": {"type": "string", "description": "Куда записать .xlsx"}},
        ("src_dir", "out_file")),
    _rw("plc_refs_build", "Библиотека образцов",
        "Разобрать готовые проекты компании (Machine Expert .project — ST и LD, Haiwell .gpc — LD) на образцы с "
        "номерами: проект «630-01-LD» (номер объекта ЕФБШ-630.01 и язык), его блок «630-01-LD.05». У каждого образца "
        "язык, вид (программа, блок), механизм (tags: noria, conveyor, fan…) и текст: ST как есть, LD — цепями "
        "«условие -> катушка» и вызовами блоков. sources — папки или файлы (по умолчанию SYSAI\\references и "
        "SYSAI\\templates\\me); numbers — номер для проекта, в пути которого его нет ({\"Bugry.project\": \"612-01\"}). "
        "Библиотека — рядом с проектами (references\\_library), в репозиторий проекты не идут.",
        {"sources": {"type": "array", "items": {"type": "string"}, "maxItems": 100},
         "library": {"type": "string", "description": "Папка библиотеки (по умолчанию SYSAI\\references\\_library)"},
         "numbers": {"type": "object", "additionalProperties": {"type": "string"},
                     "description": "Имя файла или проекта → номер объекта"}}, ()),
    _ro("plc_refs_find", "Найти образец",
        "Перед тем как писать механизм — найди, как его уже писали: mechanism — механизм (нория, конвейер, шибер, "
        "вентилятор, шлюз, сепаратор…), query — слова в имени, language — LD или ST новой программы (её образцы "
        "первыми). Блоки, названные по механизму, идут раньше тех, что его только упоминают; от одного объекта — "
        "не больше двух. Текст образца — plc_refs_show.",
        {"mechanism": {"type": "string"}, "query": {"type": "string"},
         "language": {"type": "string", "enum": ["LD", "ST", "ld", "st"]},
         "style": {"type": "string", "description": "Стиль проекта — номер проекта-образца из «Выбора» («630-01-LD»): "
                                                   "его образцы первыми"},
         "library": {"type": "string"}, "limit": {"type": "integer", "minimum": 1, "maximum": 50}}, ()),
    _ro("plc_refs_show", "Текст образца или карточка стиля",
        "Объявление и текст образца по номеру («630-01-LD.05»). Пиши новый механизм в той же манере: те же входы, "
        "таймеры, режимы, сброс ошибок. Механизм, которого нет ни в одном образце, помечай в комментарии "
        "«новое, проверь». По номеру проекта («630-01-LD», стиль из «Выбора») — карточка стиля: блоки проекта по "
        "видам механизмов и откуда взят вид; библиотека образцов для неё не нужна. Карточки у проекта нет — "
        "перечень его образцов из библиотеки.",
        {"id": {"type": "string"}, "library": {"type": "string"}}, ("id",)),
    _rw("plc_io_map", "Переменные на каналы",
        "Поставить переменные программы на каналы устройств в файле .project: changes — [{device, channel, variable}] "
        "(variable — имя переменной программы, например x0_0 или In_Out.Start; пусто — снять). Переменная должна быть "
        "объявлена в программе (в списке без qualified_only — по короткому имени). out_file — куда записать (можно "
        "тот же файл).",
        {"path": PROJECT, "out_file": {"type": "string", "description": "Куда записать (можно тот же файл)"},
         "changes": {"type": "array", "minItems": 1, "maxItems": 2000, "items": {
             "type": "object", "properties": {"device": {"type": "string"}, "channel": {"type": "string"},
                                              "variable": {"type": "string"}}, "required": ["device", "channel"]}}},
        ("path", "out_file", "changes")),
    _rw("plc_findings", "Что уже выяснено по схемам — копится от прогона к прогону",
        "Память уточнений проекта (_work/drawing/findings.json). Без add/ask/answer — следующий шаг: сомнительные "
        "каналы первого прогона (нет устройства, подпись далеко), которые ещё не выяснены, по листам, и открытые "
        "вопросы инженеру. Прочитай только эти листы (draw_text), запиши найденное в add {key, value, src} и листы в "
        "checked — второй раз они не попадут в список. Чего не понять — ask {key, question}, спроси карточкой, ответ — "
        "answer {key, answer}. Записанное не стирается: другое значение того же key — conflicts (replace — исправить).",
        {"project_dir": {"type": "string", "description": "Папка проекта"},
         "add": {"type": "array", "items": {"type": "object"}, "description": "[{key: \"channel:<файл>:<модуль>.<канал>\", value, src}]"},
         "ask": {"type": "array", "items": {"type": "object"}, "description": "[{key, question}]"},
         "answer": {"type": "array", "items": {"type": "object"}, "description": "[{key, answer}] — ответ инженера"},
         "checked": {"type": "array", "items": {"type": "object"}, "description": "[{file, pages: [12, 13]}]"},
         "replace": {"type": "boolean"}},
        ("project_dir",)),
] + plccontracttools.TOOLS


def _page(rows, args):
    """(the rows of the page, what to say about the rest) — «count» is always the whole table."""
    try:
        limit = min(PAGE_MAX, max(1, int(args.get("limit") or PAGE)))
        offset = max(0, int(args.get("offset") or 0))
    except (TypeError, ValueError):
        limit, offset = PAGE, 0
    part = rows[offset:offset + limit]
    meta = {"count": len(rows), "offset": offset, "returned": len(part)}
    if offset + len(part) < len(rows):
        meta["next_offset"] = offset + len(part)
        meta["more"] = (f"показаны строки {offset + 1}–{offset + len(part)} из {len(rows)}: сузьте filter или возьмите "
                        f"следующую страницу offset={offset + len(part)}; целиком таблицу в разговор не выгружайте")
    return part, meta


def _stage_model(project_dir: str, view: dict) -> dict:
    """The level of the model for the next stage, written into pipeline.json for the window and the engineer:
    {model} and, when it is another level than before, {model_note} — what the agent does about it."""
    models = plcmodel.models_now()
    choice = plcmodel.choose(project_dir, view, models)
    out = {"model": plcstage.note_model(project_dir, choice)}
    note = plcmodel.switch_note(view.get("model") or {}, choice, models)
    if note:
        out["model_note"] = note
    return out


def _model_stale(project_dir: str) -> str:
    """The specification as it is now asks for another level of the model than pipeline.json holds: what the agent
    does about it; '' — the written level holds. Nothing is written here: plc_spec_check only reads."""
    view = plcstage.view(plcstage.seen(project_dir))   # the next stage as it stands against the records of the builds
    models = plcmodel.models_now()
    return plcmodel.stale_note(view.get("model") or {}, plcmodel.choose(project_dir, view, models), models)


def _text(s, is_error=False, data=None):
    r = {"content": [{"type": "text", "text": s}]}
    if is_error:
        r["isError"] = True
    if data is not None:
        r["structuredContent"] = data
    return r


_CACHE = {}


def _open(path):
    path = str(path)
    if os.path.isdir(path):
        return plcbuild.load_dir(path)
    try:
        st = os.stat(path)
    except OSError:
        return plcme.Project.load(path)          # says why the file is not read
    key = os.path.abspath(path)
    got = _CACHE.get(key)
    if got and got[0] == (st.st_mtime_ns, st.st_size):
        return got[1]
    p = plcme.Project.load(path)
    _CACHE.clear()
    _CACHE[key] = ((st.st_mtime_ns, st.st_size), p)
    return p


def _json(obj):
    return json.dumps(obj, ensure_ascii=False)


def _public(v):
    return {k: v[k] for k in ("scope", "name", "type", "address", "init", "comment", "group", "section", "modbus") if k in v}


def _decided(project_dir: str, unit: str = "") -> dict:
    """What pipeline.json already says for the project section of a new specification: of the unit (facts.units) when
    there are several controllers, else of the project (facts.controller, panel, link)."""
    if not project_dir:
        return {}
    facts = plcstage.read(project_dir)["facts"]
    if unit:
        row = next((u for u in facts.get("units") or [] if u["id"].lower() == unit.lower()), None)
        if row is None:
            ids = ", ".join(u["id"] for u in facts.get("units") or []) or "их нет — сначала plc_units и plc_stage_update facts"
            raise plcspec.SpecError(f"контроллера {unit} в facts.units нет (есть: {ids})")
        src = row
    else:
        src = dict(facts)
        units = facts.get("units") or []
        if len(units) == 1:
            # one cabinet: plc_units and the window keep its controller, panel and link on the row of the unit, and
            # the common specification is its specification. Before, plc_spec_new read only the top of the facts and
            # wrote a specification without a controller (owner 07.12)
            for k in ("panel", "link"):
                if not src.get(k) and units[0].get(k):
                    src[k] = units[0][k]
            src["controller"] = plcunits.fuller(src.get("controller"), units[0].get("controller"))
    return {k: str(src.get(k) or "") for k in ("title", "controller", "panel", "link") if src.get(k)}


def _follow_facts(project_dir: str, unit: str, spec_file: str) -> dict:
    """What the facts decided after a specification was begun reaches it by itself. The modules of the cabinet: a
    specification that names no controller, or the processor alone, takes the controller of the facts when that is
    the same processor with its modules; a controller string that names modules is never touched. The link: see
    _follow_link. -> what was written: {'controller', 'link'}, only the fields that changed."""
    out = {}
    said = _decided(project_dir, unit).get("controller", "")
    have = str((plcspec.load(spec_file).get("project") or {}).get("controller") or "").strip()
    want = plcunits.fuller(have, said)
    if want and want != have:
        plcspec.set_controller(spec_file, want)
        out["controller"] = want
    link, _was = _follow_link(project_dir, unit, spec_file)
    if link:
        out["link"] = link
    return out


def _picked(base: str, unit: str) -> dict:
    """What pipeline.json holds for one cabinet: {'id', 'language', 'link', 'style', 'panel', 'panel_program'} — the row
    of the cabinet (facts.units), else the fact of the project. `panel` is the model the materials or the engineer
    named, `panel_program` — the program of the panel picked in «Выбор» (kept on the row of the cabinet only). The
    cabinet is found without regard to case, as _decided and the window find it: «plc1» and «PLC1» are one cabinet;
    without `unit` it is the only cabinet of the project. No pipeline.json — nothing was picked; a pipeline.json that
    does not read is an error with its name (plcstage.checked), not «nothing was picked»."""
    facts = plcstage.checked(base)["facts"]
    units = facts.get("units") or []
    want = unit.lower()
    u = (next((x for x in units if str(x.get("id") or "").lower() == want), None) if unit
         else (units[0] if len(units) == 1 else None)) or {}
    if units and not u:
        raise plcstage.StageError(f"Назовите действительный unit: {unit or 'не указан'}")
    out = {"id": str(u.get("id") or unit or "")}
    for k in ("language", "link", "style", "panel", "panel_program", "controller"):
        out[k] = str((u if units else facts).get(k) or "").strip()
    return out


def _follow_link(project_dir: str, unit: str, spec_file: str) -> tuple:
    """The link picked in «Выбор» is stronger than the one the specification was begun with: a specification on
    another link takes the picked one. Before, a link changed in the window stayed old in the specification, and the
    program was written for the old one. -> (the link written, what the specification said), or ('', '')."""
    want = _picked(project_dir, unit)["link"].lower() if project_dir else ""
    if want not in plcspec.LINKS:
        return "", ""
    have = str((plcspec.load(spec_file).get("project") or {}).get("link") or "").strip().lower()
    if have == want:
        return "", ""
    plcspec.set_link(spec_file, want)
    return want, have


LINK_TITLE = {"opcua": "OPC UA", "modbus_tcp": "Modbus TCP", "modbus_rtu": "Modbus RTU"}


def _choice(base: str, unit: str, spec_file: str = "") -> dict:
    """What the program of a cabinet is written by and where each value comes from. `from`: choice — pipeline.json
    (picked in «Выбор» of the window or written by plc_stage_update); spec — the specification, nothing was picked;
    default — nobody named it, the value is the generator's own; facts — the panel the materials or the engineer
    named (its model is not a tile of «Выбор»); '' — there is none. `panel_program` is the program the panel is made
    in: choice — the tile picked in «Выбор», facts — the program of the panel the facts name. Reads, never writes."""
    picked = _picked(base, unit) if base else {}
    lang = picked.get("language", "").lower()
    language = {"value": lang, "from": "choice"} if lang in plcstage.LANGUAGES else {"value": "st", "from": "default"}
    link = picked.get("link", "").lower()
    if link in plcspec.LINKS:
        link = {"value": link, "from": "choice"}
    else:
        said = ""
        if spec_file and os.path.isfile(spec_file):
            try:
                said = str((plcspec.load(spec_file).get("project") or {}).get("link") or "").strip().lower()
            except plcspec.SpecError:   # the specification does not read: its own tools say why, the link is not known
                said = ""
        link = {"value": said, "from": "spec"} if said in plcspec.LINKS else {"value": "opcua", "from": "default"}
    style = picked.get("style", "")
    model = picked.get("panel", "")
    panel = {"value": "", "from": ""}
    named = ""                                   # the program the panel of the facts is made in, as the catalog says
    if model:
        found = hwcat.find_panel(model)
        named = str((found["panel"] or {}).get("program") or "") if found["found"] else ""
        panel = {"value": model, "from": "facts", "program": named}
    env = picked.get("panel_program", "").lower()
    by_title = {title: pid for pid, title in plcunits.PANEL_PROGRAMS.items()}
    if env in plcunits.PANEL_PROGRAMS:
        program = {"value": env, "from": "choice"}
    elif named in by_title:
        program = {"value": by_title[named], "from": "facts"}
    else:
        program = {"value": "", "from": ""}
    return {"unit": picked.get("id", ""), "language": language, "link": link,
            "style": {"value": style, "from": "choice" if style else ""}, "panel": panel, "panel_program": program}


def _choice_said(choice: dict) -> str:
    """One line of the answer: what was taken for the cabinet and where from."""
    lang, link, style, panel = (choice[k] for k in ("language", "link", "style", "panel"))
    title = plcunits.LANGUAGE_TITLE[lang["value"]]
    if lang["from"] == "choice":
        said = [f"язык {title} — из «Выбора»"]
        written = lang.get("written") or lang["value"]
        if written != lang["value"]:
            said[0] += (f", но генератор пишет {plcunits.LANGUAGE_TITLE[written]}: программу по спецификации на {title} он "
                        "не делает")
    else:
        said = [f"язык {title} — в «Выборе» не выбран, генератор пишет {title}"]
    name = LINK_TITLE[link["value"]]
    if link["from"] == "choice":
        was = link.get("spec_was")
        said.append(f"связь {name} — из «Выбора»" + (
            "" if was is None else f" (в спецификации была {LINK_TITLE.get(was, was)}, исправлено)" if was
            else " (в спецификации связи не было, записана)"))
    elif link["from"] == "spec":
        said.append(f"связь {name} — из спецификации (в «Выборе» не выбрана)")
    else:
        said.append(f"связь {name} — не названа ни в «Выборе», ни в спецификации: генератор берёт {name}")
    if style["value"]:
        said.append(f"стиль «{style['value']}» — " + ("из «Выбора»" if style["from"] == "choice" else "назван в вызове (style)"))
    else:
        said.append("стиль не выбран")
    if panel["value"]:
        said.append(f"панель {panel['value']}" + (f" ({panel['program']})" if panel.get("program") else "")
                    + " — из фактов проекта" + ("" if panel.get("program") else " (в каталоге панелей её нет)"))
    else:
        said.append("панель не названа")
    env = choice.get("panel_program") or {}
    if env.get("from") == "choice":
        # the program picked in the window is said beside the panel of the facts: they may be two different programs
        env_title = plcunits.PANEL_PROGRAMS[env["value"]]
        if panel.get("program") and panel["program"] != env_title:
            note = f" (панель из фактов {panel['value']} — {panel['program']}: модель панели {env_title} не названа)"
        else:
            note = "" if panel.get("program") else f" (модель панели {env_title} не названа)"
        said.append(f"среда панели {env_title} — из «Выбора»{note}")
    return (f"Выбор шкафа {choice['unit']}: " if choice.get("unit") else "Выбор проекта: ") + "; ".join(said) + "."


def _language_split(p, picked: str) -> dict:
    """The language picked for a cabinet against the languages its blocks are written in: {'picked', 'st', 'ld',
    'differs'}. LD was picked and no block is a ladder, or ST was picked and some block is a ladder — it differs; a
    ladder program with ST blocks beside it does not (the generator leaves on ST what a ladder text cannot say)."""
    count = collections.Counter(x["language"] for x in p.pous)
    st, ld = count["st"], count["ld"]
    return {"picked": picked, "st": st, "ld": ld, "differs": (picked == "ld" and st > 0 and not ld) or (picked == "st" and ld > 0)}


def _language_said(p, split: dict) -> str:
    """The sentence for a language that differs, or ''."""
    if not split["differs"]:
        return ""
    if split["picked"] == "ld":
        return f"в «Выборе» язык LD, а все блоки программы на ST ({split['st']}): лестницы в ней нет"
    names = [x["name"] for x in p.pous if x["language"] == "ld"]
    return (f"в «Выборе» язык ST, а блоков на LD — {split['ld']}: {', '.join(names[:20])}"
            + ("…" if len(names) > 20 else ""))


def _off_choice(p, choice: dict) -> list:
    """What a program differs from the choice of its cabinet in: issues of plc_check, where — «выбор». Only what was
    picked is compared: a value nobody named is not a requirement."""
    out = []
    if choice["language"]["from"] == "choice":
        said = _language_said(p, _language_split(p, choice["language"]["value"]))
        if said:
            out.append({"level": "warning", "where": "выбор", "line": None, "text": said})
    kind = str((getattr(p, "link", None) or {}).get("kind") or "").lower()
    want = choice["link"]["value"]
    if choice["link"]["from"] == "choice" and kind and kind != want:
        out.append({"level": "warning", "where": "выбор", "line": None,
                    "text": f"в «Выборе» связь {LINK_TITLE[want]}, а программа написана под {LINK_TITLE.get(kind, kind)}: "
                            "plc_generate перепишет её под выбранную связь"})
    return out


def _kinds_apart(p, spec_file: str) -> list:
    """Mechanisms of one kind written with different blocks: issues of plc_check. The kind of a mechanism is known to
    the specification only; its instance in the program carries the id of the mechanism (the generator writes it
    so), and a mechanism the program has no such instance of is not compared. The generator gives one kind one block,
    so this names a program corrected by hand. Without a specification that reads nothing is compared, and the
    answer says so."""
    def not_compared(why: str) -> list:
        return [{"level": "info", "where": "спецификация", "line": None,
                 "text": f"{why}: виды механизмов знает только она — механизмы одного вида на разных блоках не сверены"}]
    if not os.path.isfile(spec_file):
        return not_compared(f"спецификации шкафа нет ({spec_file})")
    try:
        data = plcspec.load(spec_file)
    except plcspec.SpecError as exc:
        return not_compared(f"{spec_file}: {exc}")
    blocks = {x["name"].lower(): x["name"] for x in p.pous if x["kind"] == "function_block"}
    placed = collections.defaultdict(set)   # the name of a variable, lower case -> the blocks it is an instance of
    for v in p.variables():
        block = blocks.get(plcst.base_type(v["type"]).lower())
        if block:
            placed[v["name"].lower()].add(block)
    kinds = {}                              # kind -> {block: [the mechanisms written with it]}
    absent = []                             # the mechanisms the program has no instance named by their id of
    for m in data.get("mechanisms") or []:
        if not isinstance(m, dict):
            continue
        found = sorted(placed.get(str(m.get("id") or "").lower(), ()))
        if not found:
            absent.append(str(m.get("id") or ""))
        for block in found:
            kinds.setdefault(str(m.get("type") or ""), {}).setdefault(block, []).append(str(m["id"]))
    out = []
    for kind, by_block in kinds.items():
        if len(by_block) > 1:
            said = "; ".join(f"{block} — {plcgen.listed(ids)}" for block, ids in by_block.items())
            out.append({"level": "warning", "where": "механизмы", "line": None,
                        "text": f"механизмы вида «{kind}» на разных блоках: {said}. У вида механизма один блок: приведите "
                                "экземпляры к одному блоку; если это разные механизмы — назовите их разными видами в "
                                "спецификации (types)"})
    if absent:   # said, not skipped in silence: a saved style may have renamed the instances
        out.append({"level": "info", "where": "механизмы", "line": None,
                    "text": f"в программе нет экземпляра блока с id механизма: {plcgen.listed(absent)} — блоки этих "
                            "механизмов по виду не сравнивались (экземпляр назван иначе, чем механизм в спецификации)"})
    return out


def _blocks_said(blocks: list, card, style: str) -> list:
    """The lines of the answer of plc_generate about blocks: the block each kind of mechanism is written with and,
    for the general one, why it is not a block of the style. The blocks of the card no kind is known for are named:
    they refuse nothing, so the general block may stand where the style has a block of its own."""
    if card:
        why = f"в карточке стиля {card['id']} блока для этого вида нет"
    elif style:
        why = f"у стиля «{style}» нет карточки стиля — блоки по видам сверить не с чем"
    else:
        why = "стиль не выбран"
    out = []
    for row in blocks:
        who = f"Вид «{row['kind']}» ({plcgen.listed(row['mechanisms'])}) — блок {row['block']}"
        theirs = ", ".join(row["style_blocks"])
        if row["general"]:
            out.append(f"{who}: блок общий, образца для вида нет ({why}).")
        elif not theirs:
            out.append(f"{who}: свой блок из спецификации (types.{row['kind']}.fb).")
        elif row["block"].lower() in (b.lower() for b in row["style_blocks"]):
            out.append(f"{who}: свой блок, он же в карточке стиля {card['id']} для этого вида.")
        else:
            out.append(f"{who}: свой блок из спецификации; в карточке стиля {card['id']} для этого вида другой — {theirs}.")
    loose = plccard.undetermined(card) if card else []
    if loose:
        out.append(f"В карточке стиля {card['id']} вид не определён у блоков: {plcgen.listed(loose)}. Отказа из-за них нет: "
                   "если один из них написан для вашего вида механизма, назовите его в types.<вид>.fb сами.")
    return out


def _program_of(base: str, unit: str) -> str:
    """The folder plc_generate wrote the program of a cabinet into (_work/st, with several cabinets _work/st/<id>).
    It is not there, or the cabinet was not named among several — an error that says what to call."""
    ids = [str(u.get("id") or "") for u in plcstage.checked(base)["facts"].get("units") or []]
    if not unit and len(ids) > 1:
        raise plcme.PlcError(f"Контроллеров на объекте {len(ids)} ({', '.join(ids)}): у каждого шкафа своя программа. "
                             f"Назовите unit: plc_check {{project_dir, unit: {ids[0]}}}.")
    root = os.path.join(base, "_work", "st")
    known = next((i for i in ids if i.lower() == unit.lower()), unit) if unit else ""
    tries = [os.path.join(root, known)] if unit else [root]
    if len(ids) == 1:   # one cabinet: its program is in _work/st when it was generated without unit, else in _work/st/<id>
        tries.append(root if unit else os.path.join(root, ids[0]))
    for is_program in (lambda d: os.path.isfile(os.path.join(d, "project.json")), os.path.isdir):
        hit = next((d for d in tries if is_program(d)), "")
        if hit:
            return hit
    raise plcme.PlcError(f"Папки программы " + (f"шкафа {known} " if unit else "") + f"нет ({tries[0]}): сначала "
                         "plc_generate {project_dir" + (f", unit: {known}" if unit else "") + "}.")


def _checked_program(args) -> tuple:
    """What plc_check reads -> (path, the choice of the cabinet | None, the specification of the cabinet | '').
    A path alone is checked as it always was. With project_dir the program is the one plc_generate wrote for the
    cabinet (a path, when named too, is the program), and it is compared with what was picked for that cabinet and
    with the kinds of mechanisms its specification names."""
    path, base = str(args.get("path") or ""), str(args.get("project_dir") or "")
    if not base:
        return path, None, ""
    unit = str(args.get("unit") or "").strip()
    expected = _program_of(base, unit)
    if path and _picked(base, unit).get("id") and os.path.realpath(path) != os.path.realpath(expected):
        raise plcstage.StageError("path не совпадает с папкой программы выбранного шкафа")
    spec_file = plcspec.path_of(base, unit)
    return path or expected, _choice(base, unit, spec_file), spec_file


def _picked_of_folder(src_dir: str) -> dict:
    """The choice of the cabinet a program folder belongs to: _work/st/<id> of a project is the program of the
    cabinet <id>, any other folder of a project — of its only cabinet, else of the project. A folder outside a
    project — {}: nobody picked anything for it."""
    base = _project_of(src_dir)
    if not base:
        return {}
    rel = os.path.relpath(os.path.abspath(src_dir), os.path.join(base, "_work", "st"))
    unit = "" if rel == os.curdir or rel.startswith(os.pardir) or os.sep in rel else rel
    return _picked(base, unit)


def _reject_offline_haiwell_build(src_dir):
    """An offline Haiwell draft is not a Machine Expert source folder."""
    meta_path = os.path.join(src_dir, "project.json")
    if not os.path.isfile(meta_path):
        return
    try:
        with open(meta_path, encoding="utf-8-sig") as stream:
            meta = json.load(stream)
    except ValueError:
        return  # The existing source loader reports malformed metadata.
    if (isinstance(meta, dict) and meta.get("artifact_kind") == "haiwell_native_ld_draft"
            and meta.get("status") == "offline_reviewed_draft"):
        raise plcme.PlcError("Offline-черновик Haiwell Happy нельзя собрать или экспортировать "
                             "как проект Machine Expert. Файл не записан.")


def _reviewed_build_metadata(src_dir, source):
    meta_path = os.path.join(src_dir, "project.json")
    evidence_present = os.path.lexists(os.path.join(src_dir, "reviewed-generation.json"))
    if not os.path.isfile(meta_path) and not evidence_present:
        return None
    meta = plcgen._reviewed_json(meta_path)
    if not isinstance(meta, dict):
        raise plcme.PlcError("Неверные метаданные PLC")
    if "reviewed_source" not in meta and not evidence_present:
        return None
    reviewed = meta.get("reviewed_source")
    if (not isinstance(reviewed, dict) or set(reviewed) != {"unit", "revision", "environment", "language"}
            or not all(isinstance(v, str) and v for v in reviewed.values())
            or not plcspec.UNIT.fullmatch(reviewed["unit"]) or reviewed["environment"] != "Machine Expert"
            or reviewed["language"] not in {"ST", "LD"} or not source.controller):
        raise plcme.PlcError("Нет подтверждённого состава оборудования проверенного PLC")
    return reviewed


def _reviewed_io_directions(src_dir, source, reviewed, rows):
    """Rebuild the map from the live intake and operator-pinned source proof."""
    import meldtyped
    import plccontractgen
    import plcreviewedmeio

    base = _project_of(src_dir)
    if not base or not os.path.isfile(os.path.join(base, plcintake.STATE)):
        raise plcgen.GenError('Нужен исходный проект с актуальной проверкой PLC; отдельная копия черновика не собирается')
    unit = reviewed['unit']
    binding = dict(unit=unit, revision=reviewed['revision'])
    if plcintake.ownership_revision(base, unit) != binding:
        raise plcgen.GenError('Ревизия проверенного PLC изменилась; повторите генерацию')
    handoff = plcintake.reviewed_build_handoff(base, unit, expected_binding=binding)
    picked = _picked(base, unit)
    if (not handoff or handoff['hardware'] != source.controller or picked['controller'] != source.controller
            or picked['language'].upper() != reviewed['language']):
        raise plcgen.GenError('Состав оборудования или язык проверенного PLC изменился; повторите генерацию')
    programs = [p for p in source.pous if p['kind'] == 'program']
    if not programs or any(p['language'] != reviewed['language'].lower() or
                           (p['language'] == 'ld' and not meldtyped.is_typed(p.get('ladder'))) for p in programs):
        raise plcgen.GenError('Язык программы не совпадает с проверенным PLC; повторите генерацию')
    request = plcintake.behavior_request(base, unit, expected_binding=binding)
    if not request or request['targets'] != [dict(controller=unit, environment='Machine Expert', language=reviewed['language'])]:
        raise plcgen.GenError('Текущий план проверенного PLC не соответствует черновику; повторите генерацию')
    evidence = plcgen._reviewed_json(os.path.join(src_dir, 'reviewed-generation.json'))
    if (not isinstance(evidence, dict) or evidence.get('project_id') != request['plan']['project_id']
            or not isinstance(evidence.get('artifact_controller'), str)):
        raise plcgen.GenError('Метаданные черновика не соответствуют исходному проекту')
    try:
        api = plcmechanisms._api(project_id=request['plan']['project_id'], implementations=True)
        current = api[1].call('implementation_plan', dict(request, dependency_adapter='running_permit_v1'))
    except ValueError as exc:
        raise plcgen.GenError(f'Не удалось проверить текущий план PLC: {exc}') from exc
    if current['status'] != 'draft_candidate' or any(
        evidence.get(field) != current[field] for field in ('plan_sha256', 'targets_sha256', 'registry_sha256')
    ):
        raise plcgen.GenError('Подтверждённый план PLC изменился; повторите генерацию')
    artifact = evidence['artifact_controller']
    files = {}
    try:
        for gvl in ('ContractInputs', 'ContractOutputs'):
            with open(os.path.join(src_dir, 'IO', gvl + '.st'), 'rb') as stream:
                files[f'{artifact}/IO/{gvl}.st'] = stream.read()
        expected, proof = plcreviewedmeio.mapping(files, evidence, handoff)
        with open(os.path.join(src_dir, plcgen.IO_MAP), 'rb') as stream:
            raw = stream.read()
    except (OSError, plccontractgen.DraftError) as exc:
        raise plcgen.GenError(f'Не удалось проверить привязки каналов проверенного PLC: {exc}') from exc
    points = {p['id']: p for p in request['plan']['points']}
    if set(points) != set(proof['points']) or any(
        (claim['source_address'], claim['direction'], claim['plc_type'], claim['polarity']) !=
        (points[pid]['address'], points[pid]['direction'], points[pid]['plc_type'], points[pid]['polarity'])
        for pid, claim in proof['points'].items()
    ):
        raise plcgen.GenError('Подтверждённые точки ввода-вывода не совпадают с текущим планом PLC')
    if (evidence.get('native_io_mapping') != proof or rows != expected or
            raw != plccontractgen._json(expected)):
        raise plcgen.GenError('Карта каналов или её подтверждение отличаются от проверенных источников; повторите генерацию')
    direction_of = {claim['variable']: claim['direction'] for claim in proof['points'].values()}
    return [direction_of[row['variable']] for row in expected]


def _absent_said(exc, args) -> str:
    """The build stopped before the file was written: which devices, which channels, what to change."""
    out = str(args.get("out_file") or "")
    ctl = ""
    try:
        with open(os.path.join(str(args.get("src_dir") or ""), "project.json"), encoding="utf-8") as f:
            ctl = str((json.load(f) or {}).get("controller") or "").strip()
    except (OSError, ValueError):
        pass
    lines = [f"Файл проекта не записан: {exc}."]
    if args.get("template_file"):
        lines.append(f"Устройства проекта — те, что в шаблоне {os.path.basename(str(args['template_file']))}: возьмите "
                     "шаблон с этими модулями (plc_templates) или соберите без template_file — тогда устройства "
                     "берутся по project.controller.")
    elif out and os.path.isfile(out):
        lines.append(f"Файл {out} уже есть, этих устройств в нём нет, и сборка в готовый файл их не добавляет; он не "
                     "изменён. Проверьте, что модули названы в project.controller спецификации (plc_spec_check), "
                     "сделайте plc_generate и соберите в новый файл — другой out_file: прежний останется как был. "
                     "Есть ли в прежнем правки инженера и какой файл оставить, спросите у него.")
    else:
        lines.append("Устройства проекта берутся по project.controller спецификации"
                     + (f" (сейчас «{ctl}»)" if ctl else " (в project.json папки он не назван)")
                     + ": запишите в него все модули шкафа по порядку на шине (состав по схеме называет plc_units "
                       "{project_dir}), затем plc_spec_check, plc_generate и снова plc_project_build.")
    lines.append("Повтор сборки с теми же данными даст тот же отказ.")
    return "\n".join(lines)


def _controller_of(args) -> tuple:
    """The controller of plc_channels: named, or from the specification of the project (unit), or from the facts."""
    if str(args.get("controller") or "").strip():
        return str(args["controller"]).strip(), "controller"
    base, unit = args.get("project_dir") or "", str(args.get("unit") or "").strip()
    if not base:
        return "", ""
    spec_file = plcspec.path_of(base, unit)
    if os.path.isfile(spec_file):
        try:
            said = str((plcspec.load(spec_file).get("project") or {}).get("controller") or "").strip()
        except plcspec.SpecError:
            said = ""
        if said:
            return said, os.path.relpath(spec_file, base).replace(os.sep, "/")
    said = _decided(base, unit).get("controller", "")
    return (said, "pipeline.json facts") if said else ("", "")


def _project_of(path: str) -> str:
    """The project folder of a path inside it (the folder that holds _work), or ''."""
    d = os.path.abspath(path or "")
    while d and os.path.dirname(d) != d:
        if os.path.isdir(os.path.join(d, "_work")):
            return d
        d = os.path.dirname(d)
    return ""


def _spec_unit(root, spec_file):
    """Infer unit identity only from a canonical project file, not the spec payload."""
    try:
        relative = os.path.relpath(os.path.realpath(spec_file), root)
    except ValueError:  # different drives on Windows
        return ""
    stem, suffix = os.path.splitext(os.path.basename(relative))
    if os.path.dirname(relative) == os.path.dirname(plcspec.FILE) and suffix == ".json" and stem.endswith(".spec"):
        unit = stem[:-5]
        if relative != plcspec.FILE and plcspec.UNIT.fullmatch(unit):
            return unit
    return ""


def _spec_roots(project_dir, *paths):
    roots = set()
    if project_dir and os.path.isdir(project_dir):
        roots.add(os.path.realpath(project_dir))
    for path in filter(None, paths):
        for absolute in {os.path.abspath(path), os.path.realpath(path)}:
            candidate = absolute
            while candidate != os.path.dirname(candidate):
                if os.path.lexists(os.path.join(candidate, plcintake.STATE)):
                    roots.add(candidate)
                candidate = os.path.dirname(candidate)
    return sorted(roots)


def _guard_spec_ownership(project_dir, spec_file, unit="", out_dir=""):
    """Validate a managed spec even when called with only file paths."""
    data = None
    for root in _spec_roots(project_dir, spec_file, out_dir):
        inferred = _spec_unit(root, spec_file)
        # Unidentified/custom paths cannot use a claimed unit to bypass a project-wide hold.
        plcintake.require_ownership_ready(root, inferred or None)
        if data is None:
            data = plcspec.load(spec_file)
        plcspec.require_source_ownership(root, inferred or None, data)
        if inferred and "source_ownership" not in data and os.path.lexists(os.path.join(root, plcintake.STATE)):
            # The backend may treat previously pasted legacy unit IDs as unrelated.
            # That must not turn a caller-controlled filename into an intake bypass.
            raise plcspec.SpecError("спецификация не соответствует PLC текущего разбора документов")
        if inferred and unit and inferred.casefold() != unit.casefold() and "source_ownership" in data:
            raise plcspec.SpecError("unit не соответствует файлу спецификации PLC")
    if data is None:
        data = plcspec.load(spec_file)
        if "source_ownership" in data:
            raise plcspec.SpecError("для отмеченной спецификации не найдена папка проекта PLC")
    return data


def _folder_lines(rep: dict, source) -> list:
    """What the answer of a build says about folders: the objects moved to the folder of their file and the folders
    the written project shows its program in. Nothing to say — no lines."""
    lines = []
    if rep["moved"]:
        where = {x["name"]: x["folder"] for x in source.pous + source.gvls + source.types}
        lines.append("Перенесено в папку своего файла: " + ", ".join(f"{n} → {where[n]}" for n in rep["moved"][:30])
                     + ("…" if len(rep["moved"]) > 30 else "."))
    if rep["folders"]:
        lines.append("Папки проекта: " + ", ".join(f"{f} — {len(names)}" for f, names in rep["folders"].items()) + ".")
    return lines


def _tpl_diff(t: dict) -> str:
    d = t.get("diff") or {}
    parts = []
    if d.get("missing"):
        parts.append("нет " + ", ".join(d["missing"]))
    if d.get("extra"):
        parts.append("лишние " + ", ".join(d["extra"]))
    if d.get("order"):
        parts.append(d["order"])
    return "; ".join(parts) or "тот же состав"


def _auto_template(src_dir: str):
    """The library template for the controller of project.json in the ST folder, or None when it names none."""
    try:
        with open(os.path.join(src_dir, "project.json"), encoding="utf-8") as f:
            ctl = str((json.load(f) or {}).get("controller") or "")
    except (OSError, ValueError):
        return None
    if not ctl.strip():
        return None
    try:
        got = plcchan.channels(ctl)
    except plcchan.ChannelError:
        return None
    if got["program"] != "machine_expert":
        return None
    r = plctpl.pick(got["controller"], got["modules"], _project_of(src_dir))
    if not r["match"]:      # no project with this cabinet: put the device tree together from the kit
        stem = "_".join([plctpl.model(got["controller"])] + [plctpl.model(m) for m in got["modules"]])[:150]
        base = _project_of(src_dir) or os.path.dirname(os.path.abspath(src_dir))
        out = os.path.join(base, "_work", "templates", "kit_" + stem + ".project")
        try:
            built = mekit.compose(got["controller"], got["modules"], out, overwrite=True)
            r["match"] = {**plctpl.describe(out), "kit": True, "partial": built["partial"]}
        except mekit.KitError as exc:
            r["kit_error"] = str(exc)
    return r


_DRAWKIT = []


def _drawkit():
    """drawing-kit, which sits next to this kit in the hub — loaded once."""
    if not _DRAWKIT:
        import importlib.util
        here = os.path.dirname(os.path.abspath(__file__))
        kit = os.path.join(os.path.dirname(here), "drawing-kit", "drawkit.py")
        spec = importlib.util.spec_from_file_location("drawkit_for_plc", kit)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _DRAWKIT.append(mod)
    return _DRAWKIT[0]


def _draw_cache() -> str:
    """The same cache of read PDFs drawing-kit keeps: a scheme read by one kit is not read again by the other."""
    return os.environ.get("SYSAI_DRAWING_CACHE") or os.path.join(tempfile.gettempdir(), "sysai-drawing-kit")


def _drawn(path: str, project_dir: str = "") -> list:
    """The mechanisms of a scheme (PDF): from the one pass over the project (_work/drawing) when it holds this very file,
    else read with the cache of drawing-kit. Before, every plc_spec_check {drawing} read the 60 sheets anew."""
    dk = _drawkit()
    if project_dir:
        try:
            digest = dk.sha256(path)
        except OSError:
            digest = ""
        for f in dk.read_digest(project_dir).get("files", []):
            if f.get("sha256") == digest:
                return f["mechanisms"]
    return dk.mechanisms(dk.load(path, _draw_cache()))


def _picked_style(base: str, unit: str) -> tuple:
    """The style the owner picked in «Выбор» for this cabinet (units[].style, else facts.style). Before, the pick was
    written into the project and plc_generate never read it: the program came out without the house manner (owner 05.12).
    The cabinet is found without regard to case, as _decided and the window find it: «plc1» and «PLC1» are one
    cabinet. No pipeline.json — nothing was picked; a pipeline.json that does not read is an error with its name
    (plcstage.checked), not «nothing was picked»."""
    name = _picked(base, unit)["style"]
    return (name, "choice") if name else ("", "")


def _style_kind(name: str, folder: str = "", source: str = "") -> tuple:
    """Resolve a style by explicit provenance or by an unambiguous legacy ID."""
    low = name.lower()
    if source not in ('', 'saved', 'card', 'reference') or (folder and source not in ('', 'saved')):
        raise plcstyle.StyleError('style_source: saved, card или reference; style_folder только для saved')
    saved = [r['name'] for r in plcstyle.listing(folder)] if source in ('', 'saved') else []
    cards = plccard.ids() if not folder and source in ('', 'card') else []
    refs = []
    if not folder and source in ('', 'reference'):
        try:
            refs = [str(row.get('id') or '') for row in plcrefs.load()['projects']]
        except plcrefs.NoLibrary:
            pass
    matches = [(kind, candidate) for kind, names in (('saved', saved), ('card', cards), ('reference', refs))
               for candidate in dict.fromkeys(names) if candidate.lower() == low]
    if len(matches) == 1:
        return matches[0]
    if matches:
        raise plcstyle.StyleError(f'Неоднозначный стиль {name}: ' + ', '.join(f'{kind}:{value}' for kind, value in matches)
                                  + '. Укажите style_source или устраните дубликат ID.')
    have = [f"{title} — {', '.join(names)}" for title, names in (("сохранённые стили", saved), ("карточки стиля", cards),
                                                                ("проекты библиотеки образцов", refs)) if names]
    where = f"в папке {plcstyle.folder(folder)}" if folder else \
        "ни среди сохранённых стилей, ни среди карточек стиля, ни среди проектов библиотеки образцов"
    raise plcstyle.StyleError(
        f"стиля «{name}» нет {where}. " + ("Доступны: " + "; ".join(have) + ". " if have else "Доступных стилей нет. ")
        + "Проверьте имя или выберите стиль в «Выборе»; сохранить стиль готового проекта — plc_style_save.")


def _need_unit(base: str, unit: str, what: str) -> str:
    """Two cabinets — two programs: with several controllers in facts.units nothing is made for «the project» as a
    whole. Before, plc_spec_new, plc_spec_check and plc_generate without unit wrote one common specification and one
    common program for both cabinets, and the agent then undid it (owner 04.12)."""
    if not base or unit:
        return ""
    units = plcstage.read(base)["facts"].get("units") or []
    if len(units) < 2:
        return ""
    ids = ", ".join(u["id"] for u in units)
    first = units[0]["id"]
    return (f"Контроллеров на объекте {len(units)} ({ids}): {what} — у каждого шкафа своя. Назовите unit: "
            f"plc_spec_new {{project_dir, unit: {first}}}, потом plc_spec_check и plc_generate с тем же unit; затем то же "
            f"для {units[1]['id']}. Общей спецификации и общей программы на два шкафа не бывает.")


def _units_from_scheme(base: str) -> tuple:
    """The first pass by the schemes of the project: read them once (or take the last pass), propose the controllers."""
    dk = _drawkit()
    dig = dk.read_digest(base)
    if not dig.get("files"):
        dig = dk.project_digest(base, cache_dir=_draw_cache())
    return plcunits.from_digest(dig, plcfind.facts(base)), dig


def _no_spec(base: str, unit: str, file: str) -> str:
    """The specification is not there: what to call, with this very unit — not «give me a template»."""
    units = plcstage.read(base)["facts"].get("units") or []
    if not unit and len(units) > 1:
        ids = ", ".join(u["id"] for u in units)
        return (f"Контроллеров на объекте {len(units)} ({ids}): у каждого своя спецификация. Назовите unit — "
                f"plc_spec_new {{project_dir, unit: {units[0]['id']}}}, потом plc_spec_check и plc_generate с тем же unit.")
    rel = os.path.relpath(file, base).replace(os.sep, "/")
    return (f"Спецификации {rel} нет: создайте её — plc_spec_new {{project_dir" + (f", unit: {unit}" if unit else "")
            + "}, заполните по схемам (каналы — plc_channels) и проверьте plc_spec_check. Шаблон .project для этого не нужен.")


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
    return f"инструменту {name} нужны параметры: {said}"


def _call_intake(name, args):
    schema = INTAKE_SCHEMAS[name]
    if not isinstance(args, dict):
        return _text("Нужен объект параметров приёма ПЛК.", True)
    if said := _missing(name, args):
        return _text(said, True)
    if extra := set(args).difference(schema["properties"]):
        return _text(f"Лишние параметры приёма ПЛК: {', '.join(sorted(extra))}.", True)
    for key, prop in schema["properties"].items():
        if prop["type"] == "string" and (not isinstance(args[key], str) or not args[key].strip()):
            return _text(f"Нужна непустая строка: {key}.", True)
    if name == "plc_intake_clarify":
        answer = args["answers"]
        if not isinstance(answer, dict) or set(answer) not in ({"language"}, {"ide"}, {"cabinet_id", "line_id"}, {"question", "answer"}):
            return _text('Нужен один ответ инженера: {"language": "st"} или {"ide": "machine_expert"} или {"cabinet_id": "шкаф", "line_id": "линия"} или {"question": "ключ", "answer": значение}.', True)
        if "language" in answer and answer["language"] not in ("st", "ld"):
            return _text("В answers.language нужен код st или ld из текущей карточки.", True)
        if "ide" in answer and answer["ide"] not in ("machine_expert", "haiwell_happy"):
            return _text("В answers.ide нужен код среды из ide_options текущей карточки.", True)
        if "cabinet_id" in answer and any(not isinstance(v, str) or not v.strip() for v in answer.values()):
            return _text("В answers.cabinet_id и answers.line_id нужны непустые строки.", True)
        if "question" in answer:
            question, value = answer["question"], answer["answer"]
            if not isinstance(question, str) or not question.strip():
                return _text("В answers нужны ключ открытого вопроса и допустимый ответ из карточки.", True)
            # The backend validates the open key and exact expected_cpu atomically against the snapshot.
            if question.startswith("behavior-"):
                valid = bool(re.fullmatch(BEHAVIOR_QUESTION_PATTERN, question)) and (
                    value is None or (isinstance(value, str) and bool(re.fullmatch(BEHAVIOR_ANSWER_PATTERN, value))))
            elif re.match(OWNERSHIP_QUESTION_PATTERN, question):
                valid = value is None or (isinstance(value, str) and bool(value.strip()))
            elif question.startswith("cpu-binding:"):
                valid = isinstance(value, str) and bool(value.strip())
            else:
                valid = type(value) is int or (isinstance(value, list) and all(isinstance(x, str) for x in value))
            if not valid:
                return _text("В answers нужны ключ открытого вопроса и допустимый ответ из карточки.", True)

    try:
        if name == "plc_intake_start":
            result = plcintake.start(args["project_dir"], prepared=True)
        elif name == "plc_intake_read":
            result = plcintake.read(args["project_dir"])
        else:
            result = plcintake.clarify(args["project_dir"], args["unit"], args["snapshot"], args["answers"])
    except (plcintake.IntakeError, plcstage.StageError, plcunits.UnitError, OSError) as exc:
        return _text(str(exc), True, {"status": "error", "error": str(exc)})
    return _text(_json(result), data=result)


def _call(name, args):
    if name in INTAKE_SCHEMAS:
        return _call_intake(name, args)
    if name in (plccontracttools.VALIDATE, plccontracttools.TRACE, plccontracttools.DRAFT,
                plccontracttools.PLAN_REVIEW):
        if name == plccontracttools.DRAFT:
            dest = args.get("out_dir")
            if isinstance(dest, str) and "\0" not in dest and os.path.isabs(dest) and _spec_roots(None, dest):
                return _text("Offline contract drafts cannot be written inside a managed PLC project. "
                             "Choose an offline folder outside the project, or use plc_generate with "
                             "the current reviewed project specification.", True)
        text, error, data = plccontracttools.call(name, args)
        return _text(text if data is None else f"{text}\n{_json(data)}", error, data)
    said = _missing(name, args)
    if said:
        return _text(said, True)
    reviewed = None
    try:
        if name in {"plc_mechanism_plan_review", "plc_mechanism_save_draft", "plc_check"}:
            schema = next(tool["inputSchema"] for tool in TOOLS if tool["name"] == name)
            if set(args) - schema["properties"].keys():
                return _text("Unexpected tool arguments. Evidence paths are configured by the operator.", True)
        if name == "plc_mechanism_plan_review":
            result = plcmechanisms.review(args["plan"])
            return _text(_json(result), data=result)
        if name == "plc_mechanism_save_draft":
            result = plcmechanisms.save_draft(args["plan"], args["out_file"])
            return _text(_json(result), result["status"] == "blocked", result)
        if name == "plc_build":
            _reject_offline_haiwell_build(args["src_dir"])
            p = plcbuild.load_dir(args["src_dir"])
            issues = p.check()
            errors = [i for i in issues if i["level"] == "error"]
            if errors and not args.get("force"):
                lines = [f"{i['where']}{':' + str(i['line']) if i['line'] else ''} — {i['text']}" for i in errors[:60]]
                return _text("Проверка нашла ошибки, файл не записан:\n" + "\n".join(lines), True,
                             {"errors": errors[:200], "written": False})
            blob, skipped = plcbuild.to_plcopen(p)
            out = args["out_file"]
            os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
            with open(out, "wb") as f:
                f.write(blob)
            warn = [i for i in issues if i["level"] == "warning"]
            text = (f"Записано → {out}: POU {len(p.pous) - len(skipped)}, списков переменных {len(p.gvls)}, типов "
                    f"{len(p.types)}, задач {len(p.tasks)}. Ошибок {len(errors)}, предупреждений {len(warn)}. "
                    "Импорт: Machine Expert → выделить Application → «Проект → Импорт PLCopenXML…»; задачу проверьте "
                    "в «Конфигурации задач». Проект .project, компиляцию и ошибки компилятора даёт инструмент "
                    "machine-expert (me_create по папке ST, me_build).")
            return _text(text, data={"written": True, "out_file": out, "errors": errors[:200], "warnings": warn[:200],
                                     "skipped": skipped})
        if name == "plc_findings":
            base = args["project_dir"]
            got = plcfind.update(base, args.get("add"), args.get("ask"), args.get("answer"), args.get("checked"),
                                 bool(args.get("replace")))
            dk = _drawkit()
            dig = dk.read_digest(base)
            if not dig.get("files"):
                dig = dk.project_digest(base, cache_dir=_draw_cache())
            todo = plcfind.todo(base, dig)
            out = {k: got[k] for k in ("added", "same", "conflicts", "asked", "answered", "checked")}
            out.update({"known": len(got["data"]["facts"]), **{k: todo[k] for k in ("rows", "done", "doubtful", "sheets_left")},
                        "sheets": todo["sheets"], "questions": todo["questions"]})
            lines = []
            if got["conflicts"]:
                lines.append("Не записано — уже известно другое (проверьте, replace — если прежнее было ошибкой): " + "; ".join(
                    f"{c['key']}: было «{c['known']}» ({c['known_src']}), новое «{c['new']}»" for c in got["conflicts"]))
            lines.append(plcfind.text(todo))
            if todo["sheets"]:
                out["next"] = "прочитать только эти листы (draw_text), записать add и checked, вызвать снова"
            elif todo["questions"]:
                out["next"] = "спросить инженера карточкой открытые вопросы, ответ — answer"
            else:
                out["next"] = "по схемам всё выяснено: дописать спецификацию и plc_spec_check"
            lines.append("Дальше: " + out["next"] + ".")
            return _text("\n".join(lines), data=out)
        if name == "plc_units":
            base = args.get("project_dir") or ""
            units, found = args.get("units"), None
            if not units:
                if not base:
                    return _text("Назовите контроллеры (units) или папку проекта (project_dir): по её схемам они найдутся сами.", True)
                found, _ = _units_from_scheme(base)
                if found.get("questions"):    # asked once: the answer, kept in findings, settles it on the next call
                    plcfind.update(base, ask=found["questions"])
                units = found["units"]
                if not units:
                    return _text("\n".join(found["ask"]), True, data=found)
            before = plcstage.read(base)["facts"].get("units") or [] if base else []
            got = plcunits.plan(units, args.get("order") or "parallel", args.get("library") or "", before)
            if found:
                got["ask_scheme"] = found["ask"]
                got["modules_seen"] = found["modules"]
                got["bus"] = found["bus"]            # {src: [{device: Module_1, model, from}]} — what stands in controller
                got["read"] = found["read"]
            lines = [plcunits.text(got)]
            if found:
                lines.insert(0, "Контроллеры — по схемам проекта (_work/drawing, один прогон): проверьте по ТЗ.")
                lines += found["read"]
                lines += [f"? {a}" for a in found["ask"]]
            lines.append("Запишите facts этого ответа: plc_stage_update {project_dir, facts} — окно покажет карточки "
                         "выбора. id контроллеров не меняйте: PLC1 — всегда тот же шкаф.")
            return _text("\n".join(lines), data=got)
        if name == "hw_modules":
            need = {k: args.get(k) or 0 for k in ("di", "do", "ai", "ao")}
            reserve = args.get("reserve", 0.1)
            if args.get("given"):
                got = hwcat.compare_config(args["given"], need, reserve)
                prop = got["proposal"] or {}
                lines = [f"В документах: {args['given']} — каналы " + ", ".join(
                    f"{k.upper()} {v}" for k, v in (got["given"].get("io") or {}).items() if v)]
                if prop.get("config"):
                    lines.append(f"Экономно: {prop['config']}")
                lines += got["notes"] or ["названная конфигурация не больше нужного"]
                return _text("\n".join(lines), data=got)
            got = hwcat.pick_modules(args["controller"], need, reserve, args.get("output") or "")
            if not got.get("cpu"):
                return _text("\n".join(got["problems"]), True, data=got)
            lines = [got["config"], "каналы: " + ", ".join(
                f"{k.upper()} {got['io'][k]} (нужно {got['need'][k]}, запас +{got['spare'][k]})"
                for k in ("di", "do", "ai", "ao") if got["need"][k] or got["io"][k])]
            lines += [f"✗ {p}" for p in got["problems"]]
            if got.get("limit_source"):
                lines.append(f"Предел модулей ({got['limit']}) — {got['limit_source']}")
            return _text("\n".join(lines), data=got)
        if name == "plc_link":
            d = plclink.decide(args.get("controller") or "", args.get("panel") or "", args.get("wish") or "", args.get("text") or "")
            model = d["controller"]["model"]
            if model and not hwcat.find_controller(model)["cpu"]:
                hint = plcunits.program_of(model).get("family_hint")
                d.update(link="", link_ru="", sure=False, why=[], next=[], project_json=None,
                         controller={"model": model, "known": False, "family_hint": hint},
                         ask=[f"{model}: подтвердите точный артикул перед выбором связи"])
            head = (f"Связь: {d['link_ru']}" + ("" if d["sure"] else " (уточнить)") if d["link"] else "Связь решить нельзя")
            lines = [head] + [f"— {w}" for w in d["why"]] + [f"Спросить: {a}" for a in d["ask"]] + d["next"]
            return _text("\n".join(lines), data=d)
        if name == "plc_channels":
            config, where = _controller_of(args)
            if not config:
                return _text("Назовите контроллер: controller «TM241CE40T + 2×TM3DI32K + TM3DQ16T» или «T60S0T + H40DI» — "
                             "или project_dir, где он уже записан (project.controller спецификации или facts.controller; "
                             "у нескольких контроллеров — unit).", True)
            try:
                got = plcchan.channels(config)
            except plcchan.ChannelError as exc:
                return _text(f"{exc}. Модели и модули каталога — hw_plc без config.", True)
            got["from"] = where
            if not args.get("all"):
                got["rows_count"] = len(got.pop("rows"))
            text = plcchan.text(got) + ("\nШаблон для этого не нужен: пишите каналы в спецификацию (plc_spec_check сверит "
                                        "их с этим списком), затем plc_generate.")
            return _text(text, data=got)
        if name == "plc_generate":
            base = args.get("project_dir") or ""
            unit = str(args.get("unit") or "").strip()
            if not args.get("spec_file"):
                said = _need_unit(base, unit, "спецификация и программа")
                if said:
                    return _text(said, True)
            spec_file = args.get("spec_file") or (plcspec.path_of(base, unit) if base else "")
            out_dir = args.get("out_dir") or (os.path.join(base, "_work", "st", *([unit] if unit else [])) if base else "")
            if base and not args.get("spec_file") and not os.path.isfile(spec_file):
                return _text(_no_spec(base, unit, spec_file), True)
            if not spec_file or not out_dir:
                return _text("Назовите папку проекта (project_dir) или файл спецификации и папку (spec_file, out_dir).", True)
            spec_data = _guard_spec_ownership(base, spec_file, unit, out_dir)
            if "source_ownership" in spec_data:
                roots = [root for root in _spec_roots(base, spec_file, out_dir)
                         if os.path.lexists(os.path.join(root, plcintake.STATE))]
                if not base or not unit or roots != [os.path.realpath(base)]:
                    raise plcgen.GenError("Для проверенной генерации явно укажите исходные project_dir и unit.")
                if any(key in args for key in ("style", "style_source", "style_folder")):
                    raise plcgen.GenError("Подтвердите стиль в карточке механизма, а не параметром генерации.")
                # Only the managed generation route opts into the exact reviewed running adapter.
                plcspec.require_source_behavior(base, unit, spec_data, dependency_adapter="running_permit_v1")
                if not isinstance(args.get("schedule"), dict):
                    raise plcgen.GenError("Для проверенной генерации требуется явное расписание schedule.")
                rep = plcgen.generate_reviewed(spec_file, out_dir, project_dir=base,
                                               unit=unit, schedule=args["schedule"])
                return _text("Записан проверенный offline-черновик. Компиляция и загрузка не выполнялись.", data=rep)
            if "schedule" in args:
                raise plcgen.GenError("Расписание schedule доступно только для спецификации с подтверждёнными источниками.")
            picked = _picked(base, unit) if base else {}
            controller = picked.get("controller") or (spec_data.get("project") or {}).get("controller")
            cpu = hwcat.find_controller(controller)["cpu"] if controller else None
            if controller and not cpu:
                raise plcgen.GenError(f"{controller}: подтвердите точный артикул контроллера перед генерацией.")
            if cpu and cpu["vendor"] == "Haiwell":
                raise plcgen.GenError("Haiwell Happy: для LD используйте hawell_export, а не plc_generate.")
            plcgen.require_st(picked.get("language"))
            style_name = str(args.get("style") or "").strip()
            style_from = "args" if style_name else ""
            if not style_name and base:
                style_name, style_from = _picked_style(base, unit)
            style_changes, style_issues, ref_style, style_kind = [], [], "", ""
            if style_name:
                style_kind, style_name = _style_kind(style_name, args.get("style_folder") or "", args.get("style_source") or "")
                if style_kind != "saved":
                    # The pick is a reference project (a style card of plc-kit or a project of the library), not a
                    # saved style: its manner comes through its blocks (plc_refs_show); there is no profile to
                    # rename by.
                    ref_style, style_name = style_name, ""
            # the card of the picked style names the kinds of mechanism it has a block of its own for: the generator
            # does not write those with the general block
            card = plccard.load(ref_style) if style_kind == "card" else None
            if card:
                plcgen.require_st(card.get("language"))
            st = plcstyle.load(style_name, args.get("style_folder") or "") if style_name else None
            if st:
                for row in (st.get("programs") or []) + (st.get("classes") or []):
                    plcgen.require_st(row.get("language"))
            # the link picked for this cabinet is stronger than the one its specification was begun with: it is written
            # into the specification before the program is made from it
            link_now, link_was = _follow_link(base, unit, spec_file) if base else ("", "")
            if style_name:
                spec, style_changes = plcstyle.apply_to_spec(plcspec.load(spec_file), st)
                fd, styled = tempfile.mkstemp(suffix=".spec.json", prefix="sysai-style-")
                os.close(fd)
                try:
                    with open(styled, "w", encoding="utf-8", newline="\n") as f:
                        json.dump(spec, f, ensure_ascii=False, indent=1)
                    rep = plcgen.generate(styled, out_dir)
                finally:
                    try:
                        os.remove(styled)
                    except OSError:
                        pass
                style_issues = plcstyle.compare(plcbuild.load_dir(out_dir).style(), st)
            else:
                rep = plcgen.generate(spec_file, out_dir, card)
            issues = plcbuild.load_dir(out_dir).check()
            errors = [i for i in issues if i["level"] == "error"]
            rep["check"] = {"errors": len(errors), "warnings": sum(1 for i in issues if i["level"] == "warning"),
                            "issues": [f"{i['where']}{':' + str(i['line']) if i['line'] else ''} — {i['text']}" for i in errors[:40]]}
            changes = rep.pop("io_map")
            rep["io_map"] = {"count": len(changes), "changes": changes[:PAGE_MAX]}
            lines = [f"Программа по спецификации → {out_dir}: механизмов {rep['mechanisms']}, маршрутов {rep['routes']}, каналов "
                     f"{rep['channels']}; файлов {len(rep['written'])}. Проверка: ошибок {len(errors)}."]
            choice = _choice(base, unit, spec_file)
            if link_now:
                choice["link"]["spec_was"] = link_was
            if ref_style or style_name:
                choice["style"] = {"value": ref_style or style_name, "from": style_from}
            if choice["language"]["value"] != "st":  # the generator writes ST whatever was picked, and says so
                choice["language"]["written"] = "st"
            rep["choice"] = choice
            lines.append(_choice_said(choice))
            if ref_style:
                shows = ("покажет карточку стиля: его блоки по видам механизмов" if style_kind == "card" else
                         "перечислит его образцы (карточки стиля у этого проекта нет)")
                lines.append(f"Стиль «{ref_style}» — проект-образец" + (" из «Выбора»" if style_from == "choice" else "")
                             + f": пишите логику по нему — plc_refs_show {{id: {ref_style}}} {shows}; берите его "
                               "блоки, а не новые.")
                rep["style"] = {"name": ref_style, "kind": style_kind, "from": style_from}
            if style_name:
                if style_from == "choice":
                    lines.append(f"Стиль «{style_name}» взят из «Выбора» сам.")
                lines.append(f"Стиль «{style_name}»: переименовано имён — {len(style_changes)}." if style_changes
                             else f"Стиль «{style_name}»: имена уже в его манере.")
                lines += [f"Стиль: {i['text']}" for i in style_issues[:10]]
                rep["style"] = {"name": style_name, "changes": style_changes[:PAGE_MAX], "issues": style_issues}
            lines += _blocks_said(rep["blocks"], card, ref_style or style_name)
            if rep["outputs_nothing_drives"]:
                lines.append("Выходы, которыми ничто не управляет (напишите логику в своём файле): " + ", ".join(rep["outputs_nothing_drives"][:30]))
            if rep["signals_without_channel"]:
                lines.append("Сигналы без канала: " + ", ".join(rep["signals_without_channel"][:30]))
            lines += [f"Замечание: {n}" for n in rep["notes"][:20]]
            lines.append(f"Дальше — один шаг: plc_project_build {{src_dir: {out_dir}, out_file: plc/<имя>.project, "
                         "overwrite: true}. Шаблон и путь сборки он выбирает сам и сам ставит переменные на каналы "
                         "модулей (io_map.json в папке). Файлы не удаляйте и другие пути не пробуйте: если сборка "
                         "ответит ошибкой, исправьте именно её. Потом plc_io_list — IO-лист для инженера. Логику "
                         "защит и маршрутов проверяет инженер.")
            _CACHE.clear()
            rep["ok"] = not errors  # written either way: errors of the check are work for the agent, not a failed call
            return _text("\n".join(lines), data=rep)
        if name in ("plc_spec_new", "plc_spec_check"):
            unit = str(args.get("unit") or "").strip()
            if not args.get("out_file" if name == "plc_spec_new" else "file"):
                said = _need_unit(args.get("project_dir") or "", unit, "спецификация")
                if said:
                    return _text(said, True)
            file = args.get("out_file" if name == "plc_spec_new" else "file") or (
                plcspec.path_of(args["project_dir"], unit) if args.get("project_dir") else "")
            if not file:
                return _text("Назовите папку проекта (project_dir) или файл спецификации.", True)
            if name == "plc_spec_new":
                name_of = os.path.basename(os.path.normpath(args["project_dir"])) if args.get("project_dir") else ""
                decided = _decided(args.get("project_dir") or "", unit)
                if unit:
                    name_of = f"{name_of} · {decided.pop('title', '') or unit}".strip(" ·")
                decided.pop("title", None)
                roots = _spec_roots(args.get("project_dir"), file)
                managed = [root for root in roots if os.path.lexists(os.path.join(root, plcintake.STATE))]
                if len(managed) > 1:
                    raise plcspec.SpecError("назовите одну папку проекта PLC для новой спецификации")
                root = managed[0] if managed else None
                inferred = _spec_unit(root, file) if root else ""
                if root and (inferred and unit and inferred.casefold() != unit.casefold()
                             or not inferred and os.path.realpath(file) != os.path.join(root, plcspec.FILE)):
                    raise plcspec.SpecError("путь к спецификации не соответствует выбранному PLC")
                if root:
                    binding = plcintake.ownership_revision(root, inferred or None)
                    if binding is None or (unit and binding["unit"].casefold() != unit.casefold()):
                        raise plcspec.SpecError("назовите PLC из текущего разбора документов")
                made = plcspec.new(file, name_of, bool(args.get("overwrite")), decided,
                                   project_dir=root, unit=inferred or None)
                head = [f"Спецификация → {file}" + (f" (контроллер {decided['controller']})" if decided.get("controller") else "")
                        + ". Заполните project, expected (счёт по схеме), types, mechanisms, signals и проверьте plc_spec_check."]
                if made.get("kept"):
                    head.append("Прежняя спецификация сохранена в _work/spec/old: "
                                + os.path.basename(made["kept"]) + " — если замена была ошибкой, верните её оттуда.")
                if decided.get("controller"):
                    try:
                        got = plcchan.channels(decided["controller"])
                        head.append(f"Каналы — как называет их программа: {got['format']} (все — plc_channels"
                                    + (f" {{project_dir, unit: {unit}}}" if unit else "") + "). Шаблон .project не нужен.")
                    except plcchan.ChannelError as exc:
                        head.append(f"Каналы не подсказать: {exc}")
                else:
                    head.append("Запишите project.controller — модель с модулями по порядку на шине («TM241CE40T + "
                                "2×TM3DI32K + TM3DQ16T»): plc_channels по нему скажет имена каналов.")
                return _text("\n".join(head), data={"file": file, "project": decided})
            if args.get("project_dir") and not args.get("file") and not os.path.isfile(file):
                return _text(_no_spec(args["project_dir"], unit, file), True)
            data = _guard_spec_ownership(args.get("project_dir"), file, unit)
            channels = plcproj.io(args["template_file"]) if args.get("template_file") else None
            drawn, draw_note = None, ""
            if args.get("drawing"):
                try:
                    drawn = _drawn(args["drawing"], args.get("project_dir") or "")
                except Exception as exc:  # no scheme reader on this PC: the check runs without it and says so
                    draw_note = f"схему не прочитать ({exc}): сверка механизмов со схемой не сделана"
            got = plcspec.check(data, channels, drawn)
            part, meta = _page(got["issues"], args)
            out = {"file": file, "summary": got["summary"], **meta, "issues": part}
            if drawn is not None:
                out["drawing"] = {"mechanisms": len(drawn), "with_drive": sum(1 for r in drawn if r.get("drive"))}
            if draw_note:
                out["drawing_note"] = draw_note
            if got["summary"].get("errors"):
                out["next"] = ("исправьте ошибки в спецификации и проверьте снова; имена каналов — plc_channels "
                               "(шаблон для этого не нужен)")
            elif got["summary"].get("complete"):
                out["next"] = ("спецификация полная: этап materials — done, дальше plc_generate"
                               + (f" {{project_dir, unit: {unit}}}" if unit else " {project_dir}"))
            if args.get("io_map"):
                changes = plcspec.io_changes(data)
                out["io_map"] = {"count": len(changes), "changes": changes[:PAGE_MAX]}
            stale = _model_stale(args["project_dir"]) if args.get("project_dir") else ""
            if stale:
                out["model_note"] = stale
            return _text(_json(out))  # an incomplete specification is the answer the call asked for, not a failure
        if name == "plc_package":
            got = plcpackage.build(args["project_dir"], args.get("name") or "")
            return _text(_json(got))
        if name == "plc_stage_update":
            got = plcstage.update(args["project_dir"], args.get("stage") or "", args.get("state") or "",
                                  args.get("note"), args.get("facts"), args.get("unit") or "")
            unit_ids = [u["id"] for u in (got.get("facts") or {}).get("units") or []]
            specs = plcspec.files(args["project_dir"], unit_ids)
            for unit, spec_file in specs:  # the specification is what the stages after «materials» are made from
                key = "spec" if not unit else f"spec_{unit}"
                try:
                    _guard_spec_ownership(args["project_dir"], spec_file, unit)
                    # the modules of the cabinet follow the facts the agent has just written; the link follows on
                    # every call: the window writes a pick into pipeline.json itself, without facts in the call
                    now = (_follow_facts(args["project_dir"], unit, spec_file) if args.get("facts")
                           else {"link": _follow_link(args["project_dir"], unit, spec_file)[0]})
                    if now.get("controller"):
                        got.setdefault("spec_controller", {})[unit or "project"] = now["controller"]
                    if now.get("link"):
                        got.setdefault("spec_link", {})[unit or "project"] = now["link"]
                    summary = plcspec.check(plcspec.load(spec_file))["summary"]
                    got[key] = {k: summary[k] for k in ("mechanisms", "signals", "errors", "warnings", "complete")}
                    if not summary["complete"]:
                        got.setdefault("spec_note", "")
                        got["spec_note"] += (f"Спецификация {unit or 'проекта'} неполная: plc_spec_check"
                                             + (f" {{unit: {unit}}}" if unit else "") + " покажет, чего не хватает. ")
                except (plcintake.IntakeError, plcspec.SpecError) as exc:
                    got["spec_note"] = (got.get("spec_note") or "") + (
                        f"Спецификация {unit or 'проекта'} не прошла проверку: {exc}. ")
            missing = [u for u in unit_ids if len(unit_ids) > 1 and not any(x == u for x, _ in specs)]
            if specs and missing and not any(not x for x, _ in specs):
                got["spec_note"] = (got.get("spec_note") or "") + (
                    f"Нет спецификации у {', '.join(missing)}: plc_spec_new {{project_dir, unit}}.")
            elif args.get("stage") == "materials" and args.get("state") == "done" and not specs:
                got["spec_note"] = ("Спецификации проекта нет (_work/spec/project.spec.json): создайте plc_spec_new и "
                                    "выпишите в неё механизмы и сигналы — по ней делаются программа, каналы и экраны"
                                    + (f"; контроллеров несколько — по одной на каждый: plc_spec_new {{project_dir, unit: "
                                       f"{unit_ids[0]}}}" if len(unit_ids) > 1 else "") + ".")
            got.update(_stage_model(args["project_dir"], got))
            stray = plcstage.extra(args["project_dir"])
            if stray:  # the folders of results hold only results: the engineer opens plc/ and sees the file to take
                got["extra"] = stray[:30]
                got["extra_note"] = (f"В папках результата лишних файлов: {len(stray)}{'+' if len(stray) >= 200 else ''}. В plc/ — "
                                     "только .project, в hmi/ — только проект панели, в docs/ — только .docx: исходники, "
                                     "скрипты, таблицы и заметки перенесите в _work/ (st, hmi, docs, gen, notes).")
            return _text(_json(got))
        if name == "plc_export":
            fmt = plcformats.get(args.get("format") or "")
            if fmt["kind"] == "hmi":
                return _text(f"«{fmt['title']}» — это экраны панели, а не программа ПЛК. Программу пишут в me или "
                             f"hawell; экраны — отдельный инструмент oni-project (oni_screens, oni_write_window).", True,
                             {"format": fmt["id"], "kind": "hmi", "written": False})
            if fmt["bundle"] != "plc-kit":
                return _text(f"«{fmt['title']}» пишет свой инструмент — {fmt['bundle']}: {fmt['note']}. Здесь файл не "
                             "записан.", True, {"format": fmt["id"], "bundle": fmt["bundle"], "written": False})
            if not fmt["write"]:
                return _text(f"Формат «{fmt['title']}» ещё не разобран: {fmt['note']}. Файл не записан — "
                             "сначала нужен настоящий файл этого формата, чтобы снять структуру.",
                             True, {"format": fmt["id"], "ready": False, "note": fmt["note"], "written": False})
            name = "plc_project_build"      # me: тот же сборщик, что и раньше
        if name == "plc_project_build":
            _reject_offline_haiwell_build(args["src_dir"])
            p = plcbuild.load_dir(args["src_dir"])
            try:
                reviewed = _reviewed_build_metadata(args["src_dir"], p)
                reviewed_language = reviewed["language"].lower() if reviewed else None
                if reviewed:
                    io_map = plcgen.load_reviewed_io_map(args["src_dir"])
                    directions = _reviewed_io_directions(args["src_dir"], p, reviewed, io_map)
                else:
                    io_map = plcgen.load_io_map(args["src_dir"])
                    directions = None
            except (plcgen.GenError, plcme.PlcError, plcintake.IntakeError, plcspec.SpecError) as exc:
                return _text(str(exc), True, {"written": False})
            picked_language = reviewed_language or _picked_of_folder(args["src_dir"]).get("language", "").lower()
            issues = p.check()
            errors = [i for i in issues if i["level"] == "error"]
            if errors:  # a project that will not compile is not written: the .st is fixed first
                lines = [f"{i['where']}{':' + str(i['line']) if i['line'] else ''} — {i['text']}" for i in errors[:60]]
                return _text("Проверка нашла ошибки, файл не записан:\n" + "\n".join(lines), True,
                             {"errors": errors[:200], "written": False})
            out = args["out_file"]
            if args.get("template_file"):
                rep = plcproj.create(p, args["template_file"], out, bool(args.get("overwrite")), bool(args.get("keep_program")),
                                     str(args.get("io") or "keep"), io_map, reviewed_directions=directions)
                head = f"Новый проект → {out} (шаблон {os.path.basename(args['template_file'])}, контроллер {rep['controller'] or '—'})"
            else:
                auto = None if os.path.isfile(out) else _auto_template(args["src_dir"])
                if auto and auto["match"]:
                    tf = auto["match"]["file"]
                    rep = plcproj.create(p, tf, out, bool(args.get("overwrite")), bool(args.get("keep_program")),
                                         str(args.get("io") or "clear"), io_map, reviewed_directions=directions)
                    head = (f"Новый проект → {out} (" + ("контроллер и модули собраны с нуля по набору устройств " +
                            ("plc-kit — компиляция не выполнялась" if reviewed_language else
                             "plc-kit — Machine Expert откроет и скомпилирует, это проверка") + ("; в наборе не все каналы модулей: "
                            + "; ".join(auto["match"]["partial"]) + " — остальные каналы назначьте в Machine Expert"
                            if auto["match"].get("partial") else "") if auto["match"].get("kit") else
                            f"шаблон из библиотеки {os.path.basename(tf)}") + f", контроллер {rep['controller'] or '—'})")
                elif not os.path.isfile(out):
                    near = (auto or {}).get("closest") or []
                    near_txt = ("; ближайшие шаблоны в библиотеке: " + "; ".join(
                        f"{t['name']} ({_tpl_diff(t)})" for t in near[:3])) if near else ""
                    kit_err = (auto or {}).get("kit_error")
                    return _text(f"Файла {out} нет, а шаблона с тем же контроллером и модулями в библиотеке нет"
                                 f"{near_txt} (plc_templates)" + (f"; собрать с нуля нельзя: {kit_err}" if kit_err else "") + ". Без шаблона plc_project_build только обновляет готовый файл. "
                                 "Новый проект без шаблона: me_create {src_dir, out_file} на ПК с Machine Expert (me_find) — "
                                 "контроллер и модули он возьмёт из project.json папки. Есть готовый проект с тем же "
                                 "контроллером — plc_project_template, потом сюда с template_file. Нет ни того ни другого — "
                                 "программа в папке готова: этап build — problem («нужен ПК с Machine Expert или "
                                 "проект-образец»), работа идёт дальше, к экранам.", True,
                                 {"written": False, "closest": near[:3],
                                  "next": ["me_create", "plc_project_template", "plc_stage_update"]})
                else:
                    rep = plcproj.update(out, p, '', io_map, reviewed_directions=directions)
                    head = f"Проект обновлён → {out}"
            _CACHE.clear()
            lines = [head, f"создано {len(rep['created'])}, обновлено {len(rep['updated'])}, без изменений {len(rep['kept'])}"
                     + (f", вынуто из шаблона {len(rep['removed'])} ({', '.join(rep['removed'][:30])}"
                        f"{'…' if len(rep['removed']) > 30 else ''})" if rep["removed"] else "")
                     + (f"; задачи: {', '.join(rep['tasks'])}" if rep["tasks"] else "")
                     + (f"; в OPC UA опубликовано переменных: {rep['opcua']}" if "opcua" in rep else "")]
            lines += _folder_lines(rep, p)
            if picked_language in plcstage.LANGUAGES:
                rep["language"] = _language_split(p, picked_language)
                said = _language_said(p, rep["language"])
                if said:
                    lines.append(f"Язык: {said}.")
            if rep.get("left"):
                lines.append("В проекте остались объекты, которых нет в папке: " + ", ".join(rep["left"][:40]))
            if rep["skipped"]:
                lines.append("Не записаны (не ST): " + ", ".join(rep["skipped"][:40]))
            lines += [f"Замечание: {w}" for w in rep["warnings"]]
            lines.append("Сверка с папкой после записи: " + ("сходится." if not rep["verify"] else "; ".join(rep["verify"][:20])))
            io_rep = rep["io"]
            if rep["io_removed"]:
                lines.append(f"С каналов снято переменных: {len(rep['io_removed'])} ({', '.join(rep['io_removed'][:20])}"
                             f"{'…' if len(rep['io_removed']) > 20 else ''})")
            bind = rep.get("io_bind") or {"bound": [], "failed": []}
            if io_map:
                lines.append(f"Переменные программы поставлены на каналы: {len(bind['bound'])} из {len(io_map)}.")
            if bind["failed"]:
                lines.append("ОШИБКА: не поставлены на каналы: " + "; ".join(bind["failed"][:20]))
            lines.append(f"Каналы ввода-вывода: с переменной {io_rep['bound']}, свободных {io_rep['free']}.")
            no_io = io_rep["bound"] == 0
            if no_io:
                lines.append("ОШИБКА: ни на одном канале нет переменной — этап build не закрыт. " + (
                    "Каналы генератора не легли на модули: проверьте имена модулей и каналов (plc_io)." if io_map else
                    "В папке нет io_map.json от plc_generate: сгенерируйте программу заново или поставьте каналы plc_io_map."))
            if io_rep["undeclared"]:
                shown = ", ".join(f"{r['device']}.{r['channel']} → {r['variable']}" for r in io_rep["undeclared"][:20])
                lines.append(f"ОШИБКА привязок: {len(io_rep['undeclared'])} каналов называют переменные, которых в программе "
                             f"нет — Machine Expert не скомпилирует: {shown}{'…' if len(io_rep['undeclared']) > 20 else ''}. "
                             "Объявите эти переменные в списке переменных, переставьте каналы (plc_io_map) или соберите "
                             "снова с io: drop_undeclared.")
            if io_rep["duplicates"]:
                lines.append("Одна переменная на нескольких каналах: " + "; ".join(
                    f"{d['variable']} — {', '.join(d['channels'])}" for d in io_rep["duplicates"][:10]))
            if io_rep["types"]:
                lines.append("Тип переменной не подходит каналу: " + "; ".join(
                    f"{r['device']}.{r['channel']} ({r['channel_type']}) ← {r['variable']} ({r['variable_type']})"
                    for r in io_rep["types"][:10]))
            bad = bool(rep["verify"]) or bool(io_rep["undeclared"]) or no_io or bool(bind["failed"])
            lines.append("Дальше: " + ("сначала исправьте привязки каналов, затем " if io_rep["undeclared"] else "") +
                         "откройте файл в Machine Expert и скомпилируйте (machine-expert: me_build) — "
                         "ошибки компилятора исправьте в .st и повторите plc_project_build.")
            rep["written"] = True
            if reviewed_language:
                rep.update(assembly="offline_readback_verified", compiled=False, deployment_approved=False)
                reviewed = None  # Any later error must not claim the file was not written.
            rep["errors"] = errors[:200]
            for key in ("undeclared", "duplicates", "types"):  # the answer stays small; the numbers are whole
                io_rep[key + "_count"] = len(io_rep[key])
                io_rep[key] = io_rep[key][:50]
            rep["ok"] = not bad
            return _text("\n".join(lines), data=rep)
        if name == "plc_templates":
            ctl, src = ("", "")
            if args.get("controller") or args.get("project_dir"):
                try:
                    ctl, src = _controller_of(args)
                except Exception:
                    ctl, src = "", ""
            pd = str(args.get("project_dir") or "")
            if not ctl:
                rows = plctpl.scan(pd, str(args.get("folder") or ""))
                ok = [r for r in rows if not r.get("error")]
                lines = [f"Шаблонов в библиотеке: {len(ok)}" + (f" (не прочитано {len(rows) - len(ok)})" if len(rows) > len(ok) else "")]
                lines += [f"- {r['name']}: {r['controller']} + {', '.join(r['modules']) or 'без модулей'}"
                          + ("" if r["order_known"] else " (модули переименованы)") for r in ok[:40]]
                if not ok:
                    lines.append("Папки: " + "; ".join(plctpl.folders(pd, str(args.get("folder") or ""))) +
                                 ". Положите туда шаблоны (plc_project_template с to_library) — тогда сборка берёт их сама.")
                return _text("\n".join(lines), data={"templates": rows, "folders": plctpl.folders(pd, str(args.get("folder") or ""))})
            got = plcchan.channels(ctl)
            if got["program"] != "machine_expert":
                return _text(f"{got['controller']} — Haiwell: шаблон Machine Expert не нужен, программу пишет hawell_export.",
                             data={"match": None})
            r = plctpl.pick(got["controller"], got["modules"], pd, str(args.get("folder") or ""))
            kit = mekit.kits()
            can_kit = plctpl.model(got["controller"]) in kit and not [m for m in got["modules"] if plctpl.model(m) not in
                                                                       mekit.BUS_ONLY and plctpl.model(m) not in mekit.models()["modules"]]
            r["kit"] = can_kit
            want = got["controller"] + (" + " + ", ".join(got["modules"]) if got["modules"] else "")
            if r["match"]:
                txt = (f"Подходит {r['match']['name']} ({r['match']['file']}): {want}. plc_project_build без template_file "
                       "возьмёт его сам.")
            else:
                txt = (f"Шаблона для {want} в библиотеке нет (шаблонов {r['count']})."
                       + ("" if not r["closest"] else " Ближайшие: " + "; ".join(f"{t['name']} — {_tpl_diff(t)}" for t in r["closest"][:3]) + ".")
                       + (" Не страшно: plc_project_build соберёт контроллер и модули с нуля по набору устройств plc-kit."
                          if can_kit else " Набор устройств plc-kit (" + ", ".join(mekit.models()["controllers"] +
                          mekit.models()["modules"]) + ") этого состава не покрывает: me_create на ПК с Machine Expert, "
                          "иначе этап build — problem, дальше экраны."))
            return _text(txt, data={**r, "want": want})
        if name == "plc_project_template":
            out_t, clear = str(args.get("out_file") or ""), bool(args.get("clear_io"))
            if args.get("to_library") and not out_t:
                d = plctpl.describe(args["path"])
                lib = plctpl.library_dir(_project_of(args["path"]))
                if not lib:
                    return _text("Папки библиотеки нет: задайте SYSAI_ME_TEMPLATES или out_file.", True)
                os.makedirs(lib, exist_ok=True)
                stem = "_".join([plctpl.model(d["controller"]) or "ME"] + [plctpl.model(m) for m in d["modules"]])
                out_t, clear = os.path.join(lib, stem[:150] + ".project"), True
            if not out_t:
                return _text("Нужен out_file или to_library: true.", True)
            rep = plcproj.template(args["path"], out_t, bool(args.get("overwrite")), clear)
            left = rep["channels_with_variables"]
            return _text(f"Шаблон → {rep['out_file']}: контроллер {rep['controller'] or '—'}, устройств {len(rep['devices'])}, "
                         f"задачи {', '.join(rep['tasks']) or '—'}, каналов ввода-вывода {rep['channels']}; вынуто объектов "
                         f"программы: {len(rep['removed'])} ({', '.join(rep['removed'][:30])}{'…' if len(rep['removed']) > 30 else ''}). "
                         + (f"С каналов снято переменных: {rep['io_cleared']}." if rep["io_cleared"] else
                            f"На {left} каналах остались переменные прежней программы: объявите их в новой, переставьте "
                            "(plc_io_map) или сделайте шаблон с clear_io — иначе проект не скомпилируется." if left else
                            "Каналы свободны."), data=rep)
        if name == "plc_io":
            rows = plcproj.io(args["path"])
            dev = (args.get("device") or "").lower()
            flt = (args.get("filter") or "").lower()
            rows = [r for r in rows if (not dev or r["device"].lower() == dev) and (not args.get("free") or not r["variable"])
                    and (not flt or any(flt in str(r.get(k) or "").lower() for k in ("channel", "variable", "description")))]
            part, meta = _page(rows, args)
            return _text(_json({**meta, "channels": part}))
        if name == "plc_io_list":
            rows = plcgen.load_io_map(args["src_dir"])
            if not rows:
                return _text("В папке нет io_map.json: сначала plc_generate.", True, {"written": False})
            n = plciolist.write(rows, args["out_file"])
            return _text(f"IO-лист → {args['out_file']}: сигналов {n}.", data={"out_file": args["out_file"], "rows": n})
        if name == "plc_refs_build":
            got = plcrefs.build(args.get("sources") or None, args.get("library") or "", args.get("numbers") or {})
            lines = [f"Образцы → {got['library']}: проектов {len(got['projects'])}, "
                     f"образцов {sum(len(p['examples']) for p in got['projects'])}", ""]
            for p in got["projects"]:
                kinds = ", ".join(f"{k} {n}" for k, n in sorted(p["languages"].items()))
                lines.append(f"- {p['id']} — {p['name']} ({p['controller'] or 'контроллер ?'}): {len(p['examples'])} "
                             f"образцов, {kinds}" + ("" if p["numbered"] else " · номера объекта в пути нет — "
                                                     "дайте его в numbers"))
            for s in got["skipped"]:
                lines.append(f"- пропущен {s['file']}: {s['why']}")
            data = {"library": got["library"], "skipped": got["skipped"],
                    "projects": [{k: p[k] for k in ("id", "name", "file", "controller", "language", "languages",
                                                     "numbered")} | {"examples": len(p["examples"])}
                                 for p in got["projects"]]}
            return _text("\n".join(lines), data=data)
        if name == "plc_refs_find":
            rows = plcrefs.find(args.get("mechanism") or "", args.get("query") or "", args.get("language") or "",
                                args.get("library") or "", args.get("limit") or 20, args.get("style") or "")
            if not rows:
                return _text("Образцов нет: механизм новый — пиши сам и пометь «новое, проверь».",
                             data={"examples": []})
            lines = [f"- {r['id']} · {r['name']} · {r['kind']} · {r['language']} · {r['project_name']} "
                     f"({', '.join(r['tags']) or '—'}; {r['lines']} строк)" for r in rows]
            return _text("\n".join(lines), data={"examples": rows})
        if name == "plc_refs_show":
            ref, lib = str(args["id"]).strip(), args.get("library") or ""
            card_id = plccard.find(ref)
            if card_id:     # the number of a project: its style card, which needs no library on this PC
                card = plccard.load(card_id)
                return _text(plccard.markdown(card), data={
                    "kind": "card", "id": card["id"], "language": card["language"], "controller": card["controller"],
                    "blocks": [{k: b[k] for k in ("name", "kind", "kind_source")} for b in card["blocks"]],
                    "undetermined": plccard.undetermined(card)})
            proj = plcrefs.project(ref, lib)
            if proj:        # a project of the library no card was made for: what it holds, by number
                rows = proj.get("examples") or []
                lines = [f"Проект-образец {proj['id']}: язык {proj.get('language') or '?'}, контроллер "
                         f"{proj.get('controller') or '?'}, образцов {len(rows)}. Карточки стиля у него нет — его блоки "
                         "по видам механизмов не размечены. Текст образца — plc_refs_show с номером образца:"]
                lines += [f"- {e['id']} · {e['name']} · {e['kind']} · {e['language']} ({', '.join(e['tags']) or '—'}; "
                          f"{e['lines']} строк)" for e in rows[:PAGE]]
                if len(rows) > PAGE:
                    lines.append(f"… и ещё {len(rows) - PAGE}: plc_refs_find {{style: \"{proj['id']}\"}}")
                return _text("\n".join(lines), data={
                    "kind": "reference", "id": proj["id"], "language": proj.get("language") or "",
                    "controller": proj.get("controller") or "",
                    "examples": [{k: e[k] for k in ("id", "name", "kind", "language", "tags", "lines")} for e in rows[:PAGE]]})
            e = plcrefs.show(ref, lib)
            return _text(e["text"], data={k: e[k] for k in ("id", "name", "kind", "language", "tags", "project",
                                                             "project_name")})
        if name == "plc_io_map":
            rep = plcproj.set_io(args["path"], args["changes"], args["out_file"])
            _CACHE.clear()
            return _text(f"Каналов изменено: {len(rep['changed'])} → {rep['out_file']}", data=rep)
        if name == "plc_style_list":
            rows = plcstyle.listing(args.get("folder") or "")
            if not rows:
                return _text("Стилей ещё нет: снимите первый через plc_style_save на готовом проекте.",
                             data={"styles": [], "folder": plcstyle.folder(args.get("folder") or "")})
            lines = [f"Стилей: {len(rows)} · папка {plcstyle.folder(args.get('folder') or '')}", ""]
            for r in rows:
                lines.append(f"- {r['name']} — из {r['from'] or '—'}, программ {r['programs']}, классов {r['classes']}, "
                             f"имена {r['case'] or '—'}, суффикс классов {r['class_suffix'] or 'нет'}"
                             + (f"; {r['note']}" if r["note"] else "")
                             + ("" if r["in_menu"] else " · в меню «Выбор» не попадёт: в имени должны быть только "
                                f"{plcstyle.NAME_RULE} — сохраните стиль заново под таким именем (plc_style_save)"))
            return _text("\n".join(lines), data={"styles": rows})
        if name == "plc_style_show":
            st = plcstyle.load(args["name"], args.get("folder") or "")
            md = plcme.style_markdown(st)
            if args.get("out_file"):
                os.makedirs(os.path.dirname(os.path.abspath(args["out_file"])), exist_ok=True)
                with open(args["out_file"], "w", encoding="utf-8", newline="\n") as f:
                    f.write(md)
            return _text(md, data=st)
        if name == "plc_formats":
            def _state(f):
                if f["read"] and f["write"]:
                    return "читаем и пишем"
                return "читаем, писать ещё не умеем" if f["read"] else "не разобран"
            fmts = plcformats.listing(args.get("kind") or "")
            return _text("\n".join(f"- {f['id']} ({f['kind_title']}): {f['title']} — {_state(f)}; {f['note']}"
                                   for f in fmts),
                         data={"formats": fmts})
        if name == "hw_panel":
            if args.get("model"):
                r = hwcat.find_panel(args["model"])
                if r["found"]:
                    pn = r["panel"]
                    head = (f"{pn['vendor']} {pn['model']} ({pn['program']}): {pn.get('inch') or '?'}\", "
                            f"{pn.get('resolution') or 'разрешение проекта на выбор: ' + ', '.join(pn.get('resolutions') or [])}"
                            f" — {pn.get('source')}")
                    return _text(head + (f"\n{r['note']}" if r["note"] else ""), data=r)
                lines = [r["note"]] + [f"- {c['vendor']} {c['model']}: {c.get('inch') or '?'}\", "
                                       f"{c.get('resolution') or '?'}" for c in r["candidates"]]
                return _text("\n".join(lines), data=r)
            v = (args.get("vendor") or "").lower()
            rows = [x for x in hwcat.panels() if not v or v in (x["vendor"] or "").lower()]
            rows = [{k: x.get(k) for k in ("vendor", "model", "aliases", "inch", "resolution", "resolutions")}
                    for x in rows]
            part, meta = _page(rows, args)
            return _text(_json({"rows": part, **meta}), data={"rows": part, **meta})
        if name == "me_devices":
            try:
                t = hwcat.me_device_tree(args["controller"], args.get("modules") or [])
            except hwcat.MeDeviceError as e:
                return _text(str(e), is_error=True)
            lines = [f"{t['controller']['model']}: type {t['controller']['type']}, id {t['controller']['id']}, "
                     f"version {t['controller']['version']}"]
            lines += [f"  {m['slot']}. {m['model']}: type {m['type']}, id {m['id']}, version {m['version']}" for m in t["io_bus"]]
            return _text("\n".join(lines), data=t)
        if name == "hw_plc":
            if args.get("config"):
                r = hwcat.find_controller(args["config"])
                cpu = r["cpu"]
                head = (f"{cpu['vendor']} {cpu['model']}" if cpu else "процессор не найден") + \
                    f", модулей {len(r['modules'])}" + (f" из {r['limit']} возможных" if r["limit"] is not None else "") + \
                    f"; каналы DI {r['io']['di']}, DO {r['io']['do']}, AI {r['io']['ai']}, AO {r['io']['ao']}"
                said = f"\nПредел модулей — {cpu['limit_source']}" if cpu and cpu.get("limit_source") else ""
                return _text(head + "".join(f"\n✗ {x}" for x in r["problems"]) + said,
                             is_error=not r["ok"] and not cpu, data=r)
            v = (args.get("vendor") or "").lower()
            rows = [x for x in hwcat.controllers() if not v or v in (x["vendor"] or "").lower()]
            rows = [{k: x.get(k) for k in ("vendor", "role", "model", "kind", "di", "do", "ai", "ao", "max_modules",
                                           "max_modules_with_bus_expansion", "limit_source")} for x in rows]
            part, meta = _page(rows, args)
            return _text(_json({"rows": part, **meta}), data={"rows": part, **meta})
        choice, spec_of_unit = None, ""
        if name == "plc_check":
            if not args.get("path") and not args.get("project_dir"):
                return _text("инструменту plc_check нужны параметры: path — проект ПЛК (файл или папка с файлами .st); либо "
                             "project_dir — папка проекта (и unit, когда шкафов несколько): тогда проверяется программа "
                             "шкафа из _work/st и сверяется с его выбором", True)
            path, choice, spec_of_unit = _checked_program(args)
            args = {**args, "path": path}
        p = _open(args["path"])
        if name == "plc_info":
            if str(args["path"]).lower().endswith((".project", ".projectarchive")):
                d = plcproj.probe(str(args["path"]))
                d["program"] = p.info()
                return _text(d["note"] + "\n" + _json({k: d[k] for k in d if k != "note"}), data=d)
            return _text(_json(p.info()))
        if name == "plc_pous":
            import plcst
            rows = []
            for x in p.pous:
                d = plcst.parse_declaration(x["declaration"])
                rows.append({"name": x["name"], "kind": x["kind"], "language": x["language"], "folder": x["folder"],
                             "lines": len(x["body"].splitlines()),
                             "inputs": sum(1 for v in d["vars"] if v["section"] == "VAR_INPUT"),
                             "outputs": sum(1 for v in d["vars"] if v["section"] == "VAR_OUTPUT"),
                             "parts": [c["name"] for c in x.get("children", [])]})
            return _text(_json({"pous": rows, "global_lists": [g["name"] for g in p.gvls], "types": [t["name"] for t in p.types]}))
        if name == "plc_pou":
            want = str(args["name"]).lower()
            for g in p.gvls + p.types:
                if g["name"].lower() == want:
                    return _text(g["declaration"])
            x = p.pou(args["name"])
            if x["language"] != "st":
                uses = "\n".join(x.get("uses", [])[:600])
                return _text(x["declaration"] + "\n\n// Графический язык: кода текстом нет. Имена в схеме:\n" + uses)
            parts = "".join(f"\n\n// --- {c['part']} {c['name']}\n{c['declaration']}\n{c['body']}" for c in x.get("children", []))
            return _text(x["declaration"].rstrip("\n") + "\n\n" + x["body"] + parts)
        if name == "plc_variables":
            flt, scope = (args.get("filter") or "").lower(), (args.get("scope") or "").lower()
            rows = [v for v in p.variables()
                    if (not flt or flt in v["name"].lower() or flt in (v["comment"] or "").lower())
                    and (not scope or v["scope"].lower() == scope) and (not args.get("addressed") or v["address"])]
            part, meta = _page(rows, args)
            return _text(_json({**meta, "variables": [_public(v) for v in part]}))
        if name == "plc_addresses":
            a = p.addresses()
            return _text(_json({"bit_numbering": a["bit_numbering"], "ranges": a["ranges"], "free": a["free"],
                                "conflicts": a["conflicts"][:500], "addressed": len(a["variables"])}))
        if name == "plc_hmi_tags":
            flt = (args.get("filter") or "").lower()
            link = "opcua" if (args.get("link") or p.link.get("kind") or "") == "opcua" else "modbus"
            rows = [t for t in p.hmi_tags(link) if not flt or flt in t["name"].lower() or flt in t["comment"].lower() or flt in t["group"].lower()]
            note = ""
            if args.get("out_file"):
                buf = io.StringIO()
                w = csv.writer(buf, delimiter=";", lineterminator="\n")
                if link == "opcua":
                    w.writerow(["name", "type", "kind", "node", "group", "comment"])
                    for t in rows:
                        w.writerow([t["name"], t["type"], t["kind"], t["node"], t["group"], t["comment"]])
                else:
                    w.writerow(["name", "type", "kind", "address", "register", "bit", "weintek_type", "weintek_address", "group", "comment"])
                    for t in rows:
                        w.writerow([t["name"], t["type"], t["kind"], t["address"], t["register"], "" if t["bit"] is None else t["bit"],
                                    t["weintek"]["type"], t["weintek"]["address"], t["group"], t["comment"]])
                os.makedirs(os.path.dirname(os.path.abspath(args["out_file"])), exist_ok=True)
                with open(args["out_file"], "w", encoding="utf-8-sig", newline="") as f:
                    f.write(buf.getvalue())
                note = f" CSV со всеми {len(rows)} тегами → {args['out_file']}"
            part, meta = _page(rows, args)
            if link == "opcua":
                return _text(_json({**meta, "link": "opcua",
                                    "note": "теги OPC UA: имя «Список.Переменная», node — s:имя (ns возьмёт таблица панели); "
                                            "node_m241 — номер, которым ту же переменную называет сервер контроллера "
                                            "M241 / M251 (ns:2;i:N, считается по имени): если в таблице панели теги "
                                            "с номерами, cmtp_edit add_tags посчитает его сам. add_tags — готовая "
                                            "правка для cmtp_edit." + note,
                                    "add_tags": [{"name": t["name"], "type": t["panel_type"]} for t in part],
                                    "tags": part}))
            return _text(_json({**meta, "link": "modbus", "note": "регистры Modbus с нуля; у Weintek с единицы." + note,
                                "tags": part}))
        if name == "plc_tag_check":
            tags = args.get("tags") or []
            if args.get("tags_file"):
                with open(args["tags_file"], encoding="utf-8-sig") as f:
                    data = json.load(f)
                tags = list(tags) + list(data.get("tags", data) if isinstance(data, dict) else data)
            if not tags:
                return _text("Нужны tags (имена или {name, type, node} из cmtp_tags) либо tags_file.", True)
            r = p.tag_check(tags)
            r["summary"] = (f"тегов панели: {r['ok'] + len(r['missing']) + len(r['type']) + len(r['node']) + len(r['not_plain'])}; "
                            f"сходятся с программой: {r['ok']}; нет в программе: {len(r['missing'])}; другой тип: {len(r['type'])}; "
                            f"не тот номер node: {len(r['node'])}; не простой тип: {len(r['not_plain'])}")
            return _text(_json(r))
        if name == "plc_check":
            issues = p.check() + (_off_choice(p, choice) if choice else []) \
                + (_kinds_apart(p, spec_of_unit) if spec_of_unit else [])
            binding = {}
            if "mechanism_plan" in args:
                report = plcmechanisms.review(args["mechanism_plan"])
                issues += [{"level": "error" if row["level"] == "error" else "warning",
                            "where": "mechanism binding", "line": None,
                            "text": f'{row["subject"]}: {row["message"]}'} for row in report["issues"]]
                issues += plcmechanisms.program_issues(p, report, args.get("mechanism_controller"))
                binding = {"mechanism_review": {k: report[k] for k in
                           ("status", "plan_sha256", "counts", "generation_allowed")}}
            levels = {k: sum(1 for i in issues if i["level"] == k) for k in ("error", "warning", "info")}
            order = {"error": 0, "warning": 1, "info": 2}
            issues = sorted(issues, key=lambda i: order.get(i["level"], 3))  # the errors first: they are what stops the build
            part, meta = _page(issues, args)
            # named by the project: the answer says which folder was read and what the cabinet was picked to be
            named = {"path": args["path"], "choice": choice} if choice else {}
            return _text(_json({"summary": levels, **meta, **named, **binding, "issues": part}))
        if name == "plc_style":
            st = p.style()
            md = plcme.style_markdown(st)
            if args.get("out_file"):
                os.makedirs(os.path.dirname(os.path.abspath(args["out_file"])), exist_ok=True)
                with open(args["out_file"], "w", encoding="utf-8", newline="\n") as f:
                    f.write(md)
            return _text(md, data=st)
        if name == "plc_style_save":
            st = p.style()
            got = plcstyle.save(st, args["name"], args.get("note") or "", args.get("folder") or "")
            return _text(f"Стиль «{got['name']}» сохранён: {got['file']}\n"
                         f"Проект {st.get('project') or ''}, программ {len(st.get('programs') or [])}, "
                         f"классов {len(st.get('classes') or [])}, регистр имён {(st.get('naming') or {}).get('case') or '—'}.\n"
                         f"Дальше: plc_generate(style=\"{got['name']}\") — программа в этой же манере.",
                         data={"name": got["name"], "file": got["file"], "style": st})
        if name == "plc_export_st":
            files = plcbuild.write_dir(p, args["out_dir"])
            return _text(f"Записано файлов: {len(files)} → {args['out_dir']}", data={"files": files})
        return _text(f"нет инструмента {name}", True)
    except plcproj.AbsentDevices as exc:
        return _text(_absent_said(exc, args), True, {"written": False, "absent_devices": exc.absent,
                                                     "next": ["plc_units", "plc_spec_check", "plc_generate"]})
    except (plcintake.IntakeError, plcunits.UnitError, plcme.PlcError, plcproj.ProjectFileError, plcstage.StageError, plcspec.SpecError, plcgen.GenError,
            plcpackage.PackageError, plcrefs.RefsError, plcstyle.StyleError, plccard.CardError, plcmechanisms.BindingError) as exc:
        return _text(str(exc), True, {"written": False} if reviewed else None)
    except KeyError as exc:
        return _text(f"не хватает поля {exc}", True)
    except OSError as exc:
        return _text(f"файл: {exc}", True, {"written": False} if reviewed else None)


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
                  "serverInfo": {"name": "plc-kit", "title": "ПЛК: Machine Expert, ST и LD", "version": VERSION},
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
