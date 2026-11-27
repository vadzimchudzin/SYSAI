"""Форматы, в которых работа уходит заказчику. Их два разных вида, и путать их нельзя:

* **ПЛК** — программа контроллера. Machine Expert (LD и ST), Haiwell Happy (только LD).
* **Панель** — экраны оператора. ONI Visual Studio (это русская сборка Flexem Studio), EasyBuilder (Weintek).

Один реестр, у каждого формата — свой адаптер. `read` и `write` — разные вещи: формат можно научиться
читать и ещё не уметь писать. «Готово» здесь значит «проверено на настоящем файле», а не «код написан».

У панелей разное разрешение экрана, и экран под 1024×768 на 800×480 не влезает. Поэтому разрешение — это
выбор инженера при создании проекта, а не константа; подробности и список — у инструмента панели (`bundle`).

Реестр нужен, чтобы агент спросил «в каком формате», и чтобы было видно, какой инструмент за формат отвечает:
экраны ONI это `oni-project`, экраны EasyBuilder это `ebpro-cmtp`, Haiwell Happy это `haiwell-happy`.
"""

FORMATS = (
    {"id": "me", "bundle": "plc-kit", "title": "Machine Expert", "kind": "plc", "icon": "img/format-me.svg", "ext": ".project",
     "read": True, "write": True,
     "note": "настоящий .project: plc_project_build собирает его из папки ST и шаблона с тем же контроллером; "
             "языки — ST и LD, схема CFC читается и сохраняется"},
    {"id": "hawell", "bundle": "haiwell-happy", "title": "Haiwell Happy", "kind": "plc", "icon": "img/format-hawell.svg", "ext": ".gpc",
     "read": True, "write": True,
     "note": "язык у Haiwell только LD. .gpc разобран (docs/opo/HAIWELL_GPC_FORMAT.md) и пишется инструментом "
             "haiwell-happy: hawell_export собирает из спецификации готовый проект <проект>.gpc (программа, подписи "
             "адресов, заголовки сетей), hawell_write — из списка сетей, hawell_info читает. Записанное открывает "
             "Haiwell Happy V2.2.13"},
    {"id": "oni", "bundle": "oni-project", "title": "ONI", "kind": "hmi", "icon": "img/format-oni.svg", "ext": ".fsprj",
     "read": True, "write": True,
     "note": "экраны: проект — папка с <имя>.fsprj и HMI/Frame/**/*.wcfg, окна и объекты это открытый XML "
             "(45 окон и 1206 объектов Достоево разобраны). Окно перезаписывается без потерь — проверено на всех "
             "45 окнах Достоево, расхождений 0. Новый проект собирается по образцу, но открытие в ONI Visual "
             "Studio не проверено: программы нет"},
    {"id": "easybuilder", "bundle": "ebpro-cmtp", "title": "EasyBuilder", "kind": "hmi", "icon": "img/format-easybuilder.svg", "ext": ".cmtp",
     "read": True, "write": True,
     "note": "экраны Weintek: ebpro-cmtp читает и правит проект .cmtp (окна, объекты, картинки)"},
)

KINDS = {"plc": "программа контроллера", "hmi": "экраны панели"}


class FormatError(Exception):
    pass


def listing(kind: str = "") -> list:
    """Все форматы: id, название, вид (ПЛК или панель), лого, что умеем, что нужно.

    По этому списку агент спрашивает «в каком формате»: у панелей рядом с вариантом ещё и разрешение.
    """
    out = []
    for f in FORMATS:
        if kind and f["kind"] != kind:
            continue
        one = dict(f)
        one["kind_title"] = KINDS.get(f["kind"], f["kind"])
        out.append(one)
    return out


def get(name: str) -> dict:
    key = str(name or "").strip().lower()
    for f in FORMATS:
        if key in (f["id"], f["title"].lower()):
            one = dict(f)
            one["kind_title"] = KINDS.get(f["kind"], f["kind"])
            return one
    raise FormatError(f"формат «{name}» неизвестен: бывают {', '.join(f['id'] for f in FORMATS)}")


def need(name: str) -> dict:
    """Что нужно, чтобы формат заработал: читаем ли, пишем ли и чем именно не готов."""
    f = get(name)
    if f["write"]:
        return {"format": f["id"], "kind": f["kind"], "read": True, "write": True, "note": f["note"]}
    return {"format": f["id"], "kind": f["kind"], "read": f["read"], "write": False, "note": f["note"],
            "blocked_by": ("структура файла ещё не снята: нужен разбор настоящего файла"
                           if not f["read"] else "чтение есть, запись ещё не сделана")}
