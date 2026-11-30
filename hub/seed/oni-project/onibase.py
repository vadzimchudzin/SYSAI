"""The base of a new ONI project: the template ONI Visual Studio itself starts «New project» from.

A project that ONI opens without complaint is not guessable: it is a folder of ~400 files (system windows, keyboards,
user and alarm settings) that the program unpacks from its own template of the panel model. So a new project is
made the same way: the template of the chosen model is taken from the installed ONI Visual Studio and unpacked, and
only then the screens are added. Nothing of it is kept in this repository — the template is read on the engineer's
PC, where ONI is installed.

Where it is in the installation (ONI Visual Studio 3.x):

* `Device/HMI/HMI_index_new.CFG` (older builds: `HMI_index.CFG`) — every panel model: `ID`, `Name` (FE4070…),
  `DisplaySizeX/Y`, `LCD_Size`;
* `Device/HMI/Custom/<oem>.xml` — the ONI articles (ETG-CP-070…) of each model ID and the name ONI shows
  (`Resistive7"`), the brand mapping of the Russian build;
* `Template/HMI/<Name>.tpl` — the project template of the model, a zip; `Template/HMI/Custom/<oem>/<ID>.ptpl` —
  the splash screen of the brand.

What a project gets from here: the model in `HMI/System/ConnectInfo.cfg` (`ID` and `Name` — what ONI shows as the
panel and downloads to), the screen size, the system windows. What is not done here: the screens themselves —
`oniscreens` draws them on top.
"""
import os
import re
import shutil
import xml.etree.ElementTree as ET
import uuid
import zipfile
from pathlib import Path

import onitpl

NS_URI = "http://schemas.flexem.com/fs/model/1"
NS = "{%s}" % NS_URI
XSI_URI = "http://www.w3.org/2001/XMLSchema-instance"
SYSTEM_WINDOWS = 29000

# Where ONI Visual Studio installs itself. SYSAI_ONI_HOME (one or several folders through «;») comes first.
INSTALLED = (
    r"C:\Program Files (x86)\ONI Visual Studio 3.x",
    r"C:\Program Files\ONI Visual Studio 3.x",
    r"C:\Program Files (x86)\ONI\ONI Visual Studio 3.x",
)


class BaseError(ValueError):
    pass


def install_dirs(folder=None) -> list:
    """Installed ONI Visual Studio folders: `folder` (one or several through «;»), SYSAI_ONI_HOME, the usual places.
    A folder counts when it holds `Template/HMI` — that is what a new project is made from."""
    out = [d.strip() for d in str(folder).split(";")] if folder else []
    env = os.environ.get("SYSAI_ONI_HOME")
    if env:
        out += [d.strip() for d in env.split(";")]
    out += list(INSTALLED)
    seen, found = set(), []
    for d in out:
        if d and d not in seen and os.path.isdir(os.path.join(d, "Template", "HMI")):
            seen.add(d)
            found.append(d)
    return found


def _attrs(tag: str) -> dict:
    return dict(re.findall(r'(\w+)="([^"]*)"', tag))


def models(home) -> dict:
    """{ID: {id, name, w, h, inch}} from the model index of the installation."""
    hmi = Path(home) / "Device" / "HMI"
    for fn in ("HMI_index_new.CFG", "HMI_index.CFG"):
        f = hmi / fn
        if f.is_file():
            text = f.read_text(encoding="utf-8", errors="replace")
            out = {}
            for tag in re.findall(r"<HMIType\s([^>]*)>", text):
                a = _attrs(tag)
                if not a.get("ID") or not a.get("Name"):
                    continue
                try:
                    w, h = int(a.get("DisplaySizeX", 0)), int(a.get("DisplaySizeY", 0))
                except ValueError:
                    w = h = 0
                try:
                    inch = float(a.get("LCD_Size") or 0) or None
                except ValueError:
                    inch = None
                out[a["ID"]] = {"id": a["ID"], "name": a["Name"], "w": w, "h": h, "inch": inch}
            return out
    raise BaseError(f"в установке ONI нет списка моделей (Device/HMI/HMI_index_new.CFG): {home}")


def _pairs(block: str) -> list:
    return re.findall(r"<(?:\w+:)?Key>([^<]*)</(?:\w+:)?Key>\s*<(?:\w+:)?Value>([^<]*)</(?:\w+:)?Value>", block)


def brands(home) -> list:
    """The brand files of the installation: [{oem, articles: {article: ID}, names: {ID: shown name}}]."""
    custom = Path(home) / "Device" / "HMI" / "Custom"
    out = []
    for f in sorted(custom.glob("*.xml")) if custom.is_dir() else ():
        text = f.read_text(encoding="utf-8", errors="replace")
        desc, _, rest = text.partition("<NameMappings")
        articles = {}
        for key, value in _pairs(desc):
            for art in value.split(","):
                if art.strip():
                    articles[art.strip().upper()] = key.strip()
        names = {k.strip(): v for k, v in _pairs(rest)}
        out.append({"oem": f.stem, "articles": articles, "names": names})
    return out


def _norm(s) -> str:
    return re.sub(r"[\s_\-]+", "", str(s or "")).upper()


def pick(panel: str, folder=None) -> dict:
    """The template of a panel model: by ONI article (ETG-CP-070) or by the model name of the index (FE4070).

    -> {home, template, id, model, name, w, h, inch, oem, splash}. `name` is what ONI shows as the panel
    (`Resistive7"` for an ONI article), `model` is the index name the template file is called by.
    """
    homes = install_dirs(folder)
    if not homes:
        raise BaseError("не найдена установка ONI Visual Studio (папка с Template\\HMI): укажите её в oni_home "
                        "или в SYSAI_ONI_HOME. Без неё проект собирается без шаблона модели — ONI может его не открыть")
    want = _norm(panel)
    if not want:
        raise BaseError("не указана модель панели (артикул ONI, например ETG-CP-070)")
    misses = []
    for home in homes:
        index = models(home)
        found = None
        for b in brands(home):
            for art, mid in b["articles"].items():
                if _norm(art) == want and mid in index:
                    found = dict(index[mid], oem=b["oem"], shown=b["names"].get(mid) or index[mid]["name"])
                    break
            if found:
                break
        if not found:
            for one in index.values():
                if _norm(one["name"]) == want:
                    found = dict(one, oem="", shown=one["name"])
                    break
        if not found:
            misses.append(f"{home}: модели «{panel}» нет")
            continue
        tdir = Path(home) / "Template" / "HMI"
        tpl = next((p for p in tdir.glob("*.tpl") if p.stem.upper() == found["name"].upper()), None)
        if tpl is None:
            misses.append(f"{home}: нет шаблона {found['name']}.tpl")
            continue
        splash = tdir / "Custom" / found["oem"] / f"{found['id']}.ptpl" if found["oem"] else None
        return {"home": home, "template": str(tpl), "id": found["id"], "model": found["name"],
                "name": found["shown"], "w": found["w"], "h": found["h"], "inch": found["inch"],
                "oem": found["oem"], "splash": str(splash) if splash and splash.is_file() else ""}
    raise BaseError("; ".join(misses) + ". Проверьте артикул (hw_panel в plc-kit) или укажите папку ONI в oni_home")


def _extract(zip_path, root: Path) -> list:
    """Unpack a template zip. Names may come with «\\» (the .ptpl files do); nothing may land outside `root`."""
    names = []
    base = root.resolve()
    with zipfile.ZipFile(zip_path) as z:
        for info in z.infolist():
            rel = info.filename.replace("\\", "/").lstrip("/")
            if not rel or rel.endswith("/"):
                continue
            target = (root / rel).resolve()
            if base not in target.parents:
                raise BaseError(f"в шаблоне {Path(zip_path).name} путь за пределами проекта: {info.filename}")
            target.parent.mkdir(parents=True, exist_ok=True)
            with z.open(info) as src, open(target, "wb") as dst:
                shutil.copyfileobj(src, dst)
            names.append(rel)
    return names


def _set(root_el, tag: str, value: str):
    e = root_el.find(NS + tag)
    if e is None:
        e = ET.SubElement(root_el, NS + tag)
    e.text = value


def serialize(root_el) -> bytes:
    """XML as ONI writes it: no declaration, the `i` prefix for xsi, `\\r` kept as `&#13;`."""
    ET.register_namespace("", NS_URI)
    ET.register_namespace("i", XSI_URI)
    return ET.tostring(root_el, encoding="utf-8", xml_declaration=False).replace(b"\r", b"&#13;")


def unpack(chosen: dict, out, name: str) -> dict:
    """Unpack the template of `chosen` (from `pick`) into `out` as the project `name`.

    -> {project, fsprj, files, model, id, name}. The `.fsprj` of the template is renamed to `<name>.fsprj`;
    `ConnectInfo.cfg` gets the model (ID and the name ONI shows); the brand splash screen goes over the default.
    """
    root = Path(str(out))
    if root.exists() and any(root.iterdir()):
        raise BaseError(f"папка проекта не пустая: {root}")
    root.mkdir(parents=True, exist_ok=True)
    files = _extract(chosen["template"], root)
    if chosen.get("splash"):
        _extract(chosen["splash"], root)
    projects = sorted(root.glob("*.fsprj"))
    if len(projects) != 1:
        raise BaseError(f"в шаблоне {Path(chosen['template']).name} должен быть один .fsprj, а их {len(projects)}")
    fsprj = root / f"{name}.fsprj"
    if projects[0] != fsprj:
        projects[0].rename(fsprj)
    conn = root / "HMI" / "System" / "ConnectInfo.cfg"
    if not conn.is_file():
        raise BaseError(f"в шаблоне {Path(chosen['template']).name} нет HMI/System/ConnectInfo.cfg")
    r = ET.parse(conn).getroot()
    _set(r, "ID", str(chosen["id"]))
    _set(r, "Name", str(chosen["name"]))
    conn.write_bytes(serialize(r))
    return {"project": str(root), "fsprj": str(fsprj), "files": len(files), "model": chosen["model"],
            "id": chosen["id"], "name": chosen["name"], "template": chosen["template"]}


def _esc(text) -> str:
    return (str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;"))


def window_guid(project: str, key: str) -> str:
    """GUID окна. ONI открывает окна по GUID (`UniqueId`, `Window` у клавиши, `InitWindow`), и строка вроде
    «win-main» туда не годится. GUID выводится из имени проекта и механизма: пересборка даёт те же окна."""
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"sysai:oni:{project}:{key}"))


def numbers_in_use(root: Path, skip=()) -> set:
    """Номера пользовательских окон (папка Basic, ниже 29000: с 29001 идут системные окна шаблона)."""
    used = set()
    basic = root / "HMI" / "Frame" / "Basic"
    for f in basic.glob("*.wcfg") if basic.is_dir() else ():
        if f.stem in skip:
            continue
        try:
            e = ET.parse(f).getroot().find(NS + "Id")
            if e is not None and str(e.text or "").isdigit() and int(e.text) < SYSTEM_WINDOWS:
                used.add(int(e.text))
        except ET.ParseError:
            continue
    return used


def start_window(root: Path) -> str:
    """GUID стартового окна шаблона, если его файл есть в Basic: главный экран ложится на него (номер 1), как в
    настоящем проекте, а не рядом пустым «Basic Window»."""
    g = root / "HMI" / "System" / "GlobalConfigInfo.cfg"
    if not g.is_file():
        return ""
    try:
        uid = (ET.parse(g).getroot().findtext(NS + "InitWindow") or "").strip()
    except ET.ParseError:
        return ""
    return uid if uid and (root / "HMI" / "Frame" / "Basic" / f"{uid}.wcfg").is_file() else ""


def plc_xml(alias: str, proto: str, plc_id: str, hmi_id: str, ip: str, port: int) -> str:
    return onitpl.PLC_TCP.format(g1=uuid.uuid4(), g2=uuid.uuid4(), g3=uuid.uuid4(), g4=uuid.uuid4(),
                                 g5=uuid.uuid4(), station=1, adv=uuid.uuid4(), plcid=400, proto=_esc(proto),
                                 alias=_esc(alias), plc=plc_id, ip=_esc(ip), port=int(port), hmi=hmi_id)


def write_system(root: Path, main_id: str, device_id: str, device: str, plc_ip: str, plc_port: int):
    """`.fsprj`, ПЛК в ConnectInfo и стартовое окно. Из шаблона — правка его файлов; без шаблона — минимальные."""
    if not list(root.glob("*.fsprj")):
        (root / f"{root.name}.fsprj").write_bytes(onitpl.FSPRJ.encode("utf-8"))

    conn_file = root / "HMI" / "System" / "ConnectInfo.cfg"
    if conn_file.is_file():
        conn = ET.parse(conn_file).getroot()
    else:
        conn = ET.Element(NS + "HMIProjectInfo")
        ET.SubElement(conn, NS + "DeviceId").text = str(uuid.uuid4())
    hmi_id = (conn.findtext(NS + "DeviceId") or "").strip() or str(uuid.uuid4())
    eth = conn.find(NS + "EthernetConnectionInfo")
    if eth is None:
        eth = ET.Element(NS + "EthernetConnectionInfo")
        conn.insert(1, eth)
        for tag in ("EthernetHMIInfos", "EthernetPLCInfos"):
            ET.SubElement(eth, NS + tag)
    plcs = eth.find(NS + "InternetPLCInfos")
    if plcs is None:
        plcs = ET.SubElement(eth, NS + "InternetPLCInfos")
    for old in list(plcs):
        plcs.remove(old)
    wrapped = ET.fromstring('<w xmlns="%s" xmlns:i="%s">%s</w>'
                            % (NS_URI, XSI_URI, plc_xml("Device1", device, device_id, hmi_id, plc_ip, plc_port)))
    plcs.append(wrapped[0])
    conn_file.write_bytes(serialize(conn))

    glob_file = root / "HMI" / "System" / "GlobalConfigInfo.cfg"
    g = ET.parse(glob_file).getroot() if glob_file.is_file() else ET.Element(NS + "GlobalConfigInfo")
    for tag in ("InitWindow", "HomeWindowId"):
        e = g.find(NS + tag)
        if e is None:
            e = ET.SubElement(g, NS + tag)
        e.text = main_id
    glob_file.write_bytes(serialize(g))
