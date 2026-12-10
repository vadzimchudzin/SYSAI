"""Downloadable starter packages (EasyBuilder Pro, PLC) shipped with the server.

These are separate from the Hub database: downloading never publishes or changes a version.
"""
from pathlib import Path
import hashlib

from . import hub

ROOT = Path(__file__).resolve().parents[2] / "hub" / "seed"
BUNDLES = {
    "ebpro-cmtp": "EasyBuilder Pro — инструмент MCP",
    "ebpro-mnemoscheme": "EasyBuilder Pro — умение сборки мнемосхем",
    "ebpro-gui": "EasyBuilder Pro — работа в программе (Windows)",
    "plc-equipment": "Каталог контроллеров и модулей расширения ПЛК — инструмент MCP",
    "plc-equipment-engineering": "Инженерный разбор оборудования ПЛК — умение",
    "plc-mechanisms": "Библиотека стилей механизмов ПЛК — инструмент MCP",
    "plc-mechanism-engineering": "Инженерный разбор механизмов ПЛК — умение",
    "plc-kit": "ПЛК Machine Expert (ST) — инструмент MCP",
    "oni-project": "Экраны панели ONI — инструмент MCP",
    "haiwell-happy": "ПЛК Haiwell Happy (.gpc, LD) — инструмент MCP",
    "machine-expert": "Machine Expert: проект .project, компиляция, контроллер (Windows) — инструмент MCP",
    "pic-index": "Библиотека картинок оборудования: индекс и поиск — инструмент MCP",
    "doc-kit": "Документация в Word по образцу — инструмент MCP",
    "drawing-kit": "Схемы и чертежи в PDF: устройства, механизмы, каналы — инструмент MCP",
    "plc-live": "Контроллер по сети через OPC UA: только чтение — инструмент MCP",
    "plc-project": "Проект под ключ с нуля: ПЛК, Machine Expert, экраны — умение",
    "project-docs": "Документация проекта: руководство и паспорт — умение",
    "asutp-kb": "База знаний АСУ ТП: среда по контроллеру, Haiwell, раздел «АСУ ТП» в общей памяти — умение",
}


def _pack_plc_equipment(files: dict) -> dict:
    """Keep the MCP's relative catalog layout inside a single install directory."""
    doc = files.get(hub.TOOL_DOC, b"")
    run = b"\nrun: python server.py\n"
    if run not in doc:
        raise hub.HubError("Некорректная команда запуска пакета plc-equipment")
    packed = {f"plc-equipment/{path}": data for path, data in files.items() if path != hub.TOOL_DOC}
    packed[hub.TOOL_DOC] = doc.replace(run, b"\nrun: python plc-equipment/server.py\n", 1)
    catalog = ROOT / "plc-kit" / "catalog"
    if catalog.is_symlink() or catalog.parent.is_symlink():
        raise hub.HubError("Ссылки в пакете не допускаются")
    for filename in ("plc_haiwell.json", "plc_schneider.json"):
        path = catalog / filename
        if path.is_symlink() or not path.is_file():
            raise hub.HubError(f"Недоступен файл каталога: {filename}")
        packed[f"plc-kit/catalog/{filename}"] = path.read_bytes()
    return packed


# Explicit release contents: never pick up local evidence maps, donor projects,
# or test artifacts that happen to live beside these seeds.
_MECHANISM_FILES = {
    "plc-mechanisms": (hub.TOOL_DOC, "server.py", "contracts.py", "inventory.py", "scheme.py", "scheme-coverage.json", "behavior.py", "catalog.json"),
    "plc-mechanism-engineering": (hub.SKILL_DOC, "references/review.md", "references/implementation.md"),
}


# Server modules only. The operator library and evidence registries must never ship.
_PLC_LIBRARY_RUNTIME = ("deep_evidence.py", "deep-evidence.schema.json", "family_library.py")
_EXECUTABLE_CONTRACT_RUNTIME = ("executable_contracts.py", "executable-contracts.schema.json")
# Reviewed ME LD needs both the adapter and the native typed LD source codec.
_REVIEWED_ME_LD_RUNTIME = {"plcreviewedmeld.py", "meldtyped.py"}
_REVIEWED_HH_ADAPTER = {"plcreviewedhaiwell.py", "plccontractgen.py"}
_REVIEWED_HH_RUNTIME = {
    "gpcprog.py", "gpchw.py", "gpcops.py", "gpc.py", "gpcaddress.py",
    "templates/empty_ac10s0r.gpc", "templates/cpu_s1.json",
}


def _require_reviewed_hh(present, required):
    missing = required.difference(present)
    if missing:
        raise hub.HubError("Неполный пакет Haiwell Happy LD: " + ", ".join(sorted(missing)))


def _mechanism_files(root: Path, names: tuple[str, ...]) -> dict:
    files = {}
    for name in names:
        path = root / name
        if any(p.is_symlink() for p in (path, *path.parents) if root in p.parents):
            raise hub.HubError("Ссылки в пакете не допускаются")
        if not path.is_file():
            raise hub.HubError(f"Недоступен файл пакета: {name}")
        files[name] = path.read_bytes()
    return files


def package(name: str):
    if name not in BUNDLES:
        return None
    root = ROOT / name
    if not root.is_dir() or root.is_symlink():
        return None
    if name in _MECHANISM_FILES:
        names = _MECHANISM_FILES[name]
        if name == "plc-mechanisms":
            metadata, _ = hub.parse_skill_md(_mechanism_files(root, (hub.TOOL_DOC,))[hub.TOOL_DOC].decode())
            tools = {tool.strip() for tool in str(metadata.get("tools", "")).split(",")}
            if "plc_mechanism_family_list" in tools:
                names += _PLC_LIBRARY_RUNTIME
            elif "plc_mechanism_observation" in tools:
                names += _PLC_LIBRARY_RUNTIME[:2]
            if "plc_mechanism_implementation_plan" in tools:
                names += ("implementation_plan.py",) + _EXECUTABLE_CONTRACT_RUNTIME
        files = _mechanism_files(root, names)
    else:
        files = {}
        for path in root.rglob("*"):
            rel = path.relative_to(root)
            if any(part.startswith(".") or part == "__pycache__" for part in rel.parts) or path.suffix == ".pyc":
                continue
            if path.is_symlink():
                raise hub.HubError("Ссылки в пакете не допускаются")
            if path.is_file():
                files[rel.as_posix()] = path.read_bytes()
    if name == "plc-equipment":
        files = _pack_plc_equipment(files)
    if name == "plc-kit":
        reviewed_ld = _REVIEWED_ME_LD_RUNTIME.intersection(files)
        if reviewed_ld and reviewed_ld != _REVIEWED_ME_LD_RUNTIME:
            raise hub.HubError("Неполный пакет адаптера Machine Expert LD")
        runtime = ROOT / "plc-mechanisms"
        if runtime.is_symlink():
            raise hub.HubError("Ссылки в пакете не допускаются")
        for path, data in _mechanism_files(runtime, _EXECUTABLE_CONTRACT_RUNTIME).items():
            files[f"_contract_runtime/{path}"] = data
    files = hub.safe_files(files)
    doc = hub.doc_of(files)
    meta, checks = hub.check(files)
    if meta.get("name") != name or checks["errors"] or not hub.VERSION_RE.fullmatch(str(meta.get("version") or "")):
        raise hub.HubError("Некорректный встроенный пакет")
    version = hub.vkey(meta["version"])
    if name == "plc-kit" and ("plcreviewedhaiwell.py" in files or version >= (2, 23, 0)):
        _require_reviewed_hh(files, _REVIEWED_HH_ADAPTER)
        # Validate the sibling seed, but keep the two ZIPs independently installable.
        sibling = ROOT / "haiwell-happy"
        if sibling.is_symlink():
            raise hub.HubError("Ссылки в пакете не допускаются")
        _mechanism_files(sibling, tuple(sorted(_REVIEWED_HH_RUNTIME)))
    if name == "haiwell-happy" and version >= (1, 12, 0):
        _require_reviewed_hh(files, _REVIEWED_HH_RUNTIME)
    blob = hub.build_zip(files)
    # Apply exactly the same archive limits as a manual Hub upload.
    hub.read_zip(blob)
    return {"name": name, "title": BUNDLES[name], "version": meta["version"], "blob": blob,
            "sha256": hashlib.sha256(blob).hexdigest(), "doc": doc}


# What a package means for this Hub, most pressing first: (state, label, colour of the badge)
STATES = {
    "update": ("Новая версия", "amber"),
    "new": ("Нет в Hub", "blue"),
    "pending": ("Ждёт публикации", "amber"),
    "current": ("Установлена", "green"),
    "older": ("В Hub новее", "gray"),
}
ORDER = ("update", "new", "pending", "current", "older")


def state_of(version: str, known: dict | None) -> dict:
    """The package against the Hub: nothing there yet, a newer version than the Hub has, this very version waiting for
    publication, already published, or the Hub is ahead."""
    if not known or not known["versions"]:
        return {"state": "new", "hub": ""}
    current, status = known["current"], known["versions"].get(version)
    if status in ("draft", "review"):
        return {"state": "pending", "hub": current, "status": status}
    if current == version:
        return {"state": "current", "hub": current}
    if current and hub.vkey(current) > hub.vkey(version):
        return {"state": "older", "hub": current}
    return {"state": "update" if current else "new", "hub": current}


def install(name: str, user: dict) -> dict:
    """Put the package into the Hub in one step: upload it for review and, when this person may publish it, publish.
    -> {'name', 'version', 'published', 'note'}."""
    item = package(name)
    if item is None:
        raise hub.HubError("Нет такого пакета")
    state = state_of(item["version"], hub.version_states().get(name))
    version = item["version"]
    if state["state"] == "current":
        raise hub.HubError(f"{item['title']} {version} уже установлена")
    if state["state"] == "older":
        raise hub.HubError(f"В Hub версия новее ({state['hub']}): пакет {version} не ставится поверх неё")
    if state["state"] != "pending":
        _, version = hub.submit(hub.read_zip(item["blob"]), user=user, review=True,
                                changelog=f"Готовый пакет SYSAI {item['version']}")
    try:
        hub.publish(name, version, user, note="Готовый пакет SYSAI")
    except hub.HubError as exc:
        return {"name": name, "version": version, "published": False, "note": str(exc)}
    return {"name": name, "version": version, "published": True, "note": ""}


def listing():
    result = []
    try:
        known = hub.version_states()
    except Exception:  # noqa: BLE001 — the list must still show when the Hub tables cannot be read
        known = {}
    for name in BUNDLES:
        try:
            item = package(name)
        except (OSError, hub.HubError):
            continue
        if item:
            row = {key: item[key] for key in ("name", "title", "version")}
            row.update(state_of(item["version"], known.get(name)))
            row["label"], row["colour"] = STATES[row["state"]]
            row["kind"] = "умение" if item["doc"] == hub.SKILL_DOC else "инструмент"
            result.append(row)
    result.sort(key=lambda r: ORDER.index(r["state"]))        # stable: the order of BUNDLES inside a state
    return result
