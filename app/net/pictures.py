"""Пак картинок оборудования в хранилище: индекс строится при первом подключении и живёт рядом с паком.

Пак — папка хранилища «ОПО/Картинки» (раздел отдела ОПО — там же его ищет агент на ПК: pic-index, plc-project). Индекс — файл `_index.json` в той же папке: что где лежит,
что это за механизм (нория, муз, шнек, триер…), какие у него состояния и сколько их (3, 4, 5 — сколько есть на
самом деле), чем состояния отличаются. Агент сначала ищет картинку здесь и только потом рисует свою.

Правила разбора имён — те же, что у `pic-index` на ПК инженера (`hub/seed/pic-index/picindex.py`): один пак
понимается одинаково и в хранилище, и в локальной папке.
"""
import base64
import json
import os
import sys

from .. import config
from . import files

PACK = "ОПО/Картинки"
FALLBACK = "Общее/Картинки"  # where there is no department ОПО (and where the pack lay before)
INDEX_NAME = "_index.json"
MAX_PICTURES = 20000


class PicturesError(Exception):
    pass


def pack(rights) -> str:
    """The pack folder: «ОПО/Картинки» when the section ОПО exists (as the engineer and the agent look for it), else
    «Общее/Картинки»."""
    try:
        files.listing(rights, PACK.split("/")[0], limit=1)
        return PACK
    except files.FilesError:
        return FALLBACK


def _picindex():
    """The picture index of the hub seed, imported once: the same rules as on the engineer's PC."""
    if "picindex" not in sys.modules:
        seed = os.path.join(str(config.BASE_DIR.parent), "hub", "seed", "pic-index")
        if seed not in sys.path:
            sys.path.insert(0, seed)
    import picindex
    return picindex


def _walk(rights, folder: str, depth: int = 0) -> list:
    """Every file of the pack, folders first: [{path, name, size}] — pictures only, the index itself skipped."""
    if depth > 12:
        return []
    out = []
    try:
        got = files.listing(rights, folder, limit=MAX_PICTURES)
    except files.FilesError:
        return out
    for item in got.get("items") or []:
        if item.get("is_folder"):
            out.extend(_walk(rights, item["path"], depth + 1))
        elif item.get("name") != INDEX_NAME:
            out.append({"path": item["path"], "name": item["name"], "size": item.get("size") or 0})
    return out


def build(rights, folder: str = "") -> dict:
    """Read the pack and write its index next to it. -> {index, stats}"""
    folder = folder or pack(rights)
    pic = _picindex()
    rows, skipped = [], []
    for one in _walk(rights, folder):
        if os.path.splitext(one["name"])[1].lower() not in pic.EXTENSIONS:
            continue
        try:
            found = files.blob(rights, one["path"])
            data = files.read_bytes(found["stored"], limit=pic.MAX_FILE_BYTES + 1)
        except (files.FilesError, OSError):
            skipped.append(one["path"])
            continue
        if len(data) > pic.MAX_FILE_BYTES:
            skipped.append(one["path"])
            continue
        rel = one["path"][len(folder):].lstrip("/") if one["path"].startswith(folder) else one["path"]
        rows.append(pic.record_of(rel, data))
    index = pic.index_of(rows)
    sets = pic.sets_of(index["pictures"])
    stats = {"folder": folder, "pictures": len(index["pictures"]), "sets": len(sets),
             "equipment": len({s["equipment"] for s in sets if s["equipment"]}),
             "unrecognized": sum(1 for r in index["pictures"] if not r["equipment"]),
             "skipped": skipped[:50], "updated": index["updated"]}
    try:
        files.put_inline(rights, f"{folder}/{INDEX_NAME}", text=json.dumps(index, ensure_ascii=False),
                         note=f"индекс пака картинок: {stats['pictures']} картинок, {stats['sets']} наборов")
    except files.FilesError as exc:
        stats["saved"] = False
        stats["error"] = str(exc)
        return {"index": index, "stats": stats}
    stats["saved"] = True
    return {"index": index, "stats": stats}


def load(rights, folder: str = "", rebuild: bool = False) -> dict:
    """The index of the pack; built on the first call (that is the «first connection»), then read as is."""
    folder = folder or pack(rights)
    if not rebuild:
        try:
            got = files.read_text(rights, f"{folder}/{INDEX_NAME}")
            doc = json.loads(got.get("text") or "")
            if isinstance(doc, dict) and isinstance(doc.get("pictures"), list):
                return doc
        except (files.FilesError, ValueError):
            pass
    return build(rights, folder)["index"]


def find(rights, query: str, state: str = "", limit: int = 10, folder: str = "") -> dict:
    """Sets by meaning, best first — over the pack in the storage."""
    folder = folder or pack(rights)
    pic = _picindex()
    index = load(rights, folder)
    try:
        return pic.find_in(index, query, state, limit, where=folder)
    except pic.PicError as exc:
        raise PicturesError(str(exc)) from None


def missing(rights, equipment: str, states: list, folder: str = "") -> dict:
    """Чего в паке не хватает для механизма: каких состояний нет ни у одного набора.

    По этому списку агент рисует недостающее (на прозрачном фоне) и кладёт в пак — второй раз не рисует.
    """
    folder = folder or pack(rights)
    pic = _picindex()
    index = load(rights, folder)
    want = [str(s).strip().lower() for s in (states or []) if str(s).strip()]
    have = set()
    sets = []
    for one in pic.sets_of(index["pictures"]):
        if one["equipment"] != equipment:
            continue
        sets.append({"base": one["base"], "states": sorted(one["states"])})
        have |= set(one["states"])
    return {"equipment": equipment, "folder": folder, "sets": sets,
            "have": sorted(have), "missing": [s for s in want if s not in have],
            "complete": bool(want) and all(s in have for s in want)}


def placeholder(state: str = "unknown", size: int = 0) -> bytes:
    """Заглушка: ноль в цвете состояния на прозрачном фоне. Экран не врёт картинкой, которой нет.

    Рисуется тем же кодом, что и на ПК инженера (`picindex.placeholder`): пак и локальная папка дают
    одинаковые картинки.
    """
    pic = _picindex()
    return pic.placeholder(state, size or pic.PLACEHOLDER_SIZE)


def ensure(rights, equipment: str, states: list, folder: str = "") -> dict:
    """Дорисовать в пак то, чего в нём нет: по нулю на каждое недостающее состояние.

    Кладёт `{папка}/{механизм}/{механизм}_{состояние}.png` и пересобирает индекс. Второй раз то же самое не
    рисуется: после пересборки состояние уже есть в паке.
    """
    folder = folder or pack(rights)
    equipment = str(equipment or "").strip()
    if not equipment:
        raise PicturesError("Не сказано, для какого механизма рисовать")
    got = missing(rights, equipment, states, folder)
    made, failed = [], []
    for state in got["missing"]:
        path = f"{folder}/{equipment}/{equipment}_{state}.png"
        try:
            files.put_inline(rights, path, b64=base64.b64encode(placeholder(state)).decode("ascii"),
                             note=f"заглушка: {equipment}, {state}")
        except files.FilesError as exc:
            failed.append({"state": state, "error": str(exc)})
            continue
        made.append({"state": state, "path": path})
    if made:
        build(rights, folder)
    after = missing(rights, equipment, states, folder)
    return {"equipment": equipment, "folder": folder, "made": made, "failed": failed,
            "have": after["have"], "missing": after["missing"], "complete": after["complete"]}


def overview(rights, equipment: str = "", folder: str = "") -> dict:
    """What the pack holds: kinds of equipment, how many sets and pictures, and the states each set has."""
    folder = folder or pack(rights)
    pic = _picindex()
    index = load(rights, folder)
    sets = pic.sets_of(index["pictures"])
    kinds = {}
    for one in sets:
        row = kinds.setdefault(one["equipment"], {"equipment": one["equipment"], "sets": 0, "pictures": 0,
                                                  "states": set()})
        row["sets"] += 1
        row["pictures"] += len(one["files"])
        row["states"] |= set(one["states"])
    rows = []
    for name, row in sorted(kinds.items(), key=lambda kv: (-kv[1]["pictures"], kv[0])):
        if equipment and name != equipment:
            continue
        rows.append({"equipment": name, "sets": row["sets"], "pictures": row["pictures"],
                     "states": sorted(row["states"])})
    return {"folder": folder, "pictures": len(index["pictures"]), "sets": len(sets), "kinds": rows,
            "updated": index.get("updated") or ""}
