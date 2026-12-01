"""ONI Visual Studio (Flexem Studio) — the screens of the panel, not the PLC.

The fixture is a small project written by hand in the same XML the real one uses, so the test does not need
the 1479-file Dostoevo project on disk. The real project is checked separately by `scripts/oni_report.py`.
"""
import importlib.util
import json
import subprocess
import sys
import uuid
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
KIT = ROOT / "hub" / "seed" / "oni-project"


def _load(name, path):
    """Load a module by path without touching sys.path: several seed folders have a `server.py`, and a path
    left in sys.path makes another test file import the wrong one."""
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


oniproj = _load("oniproj", KIT / "oniproj.py")
# `oniscreens` сделан как обычный модуль рядом (`import oniproj`), поэтому нужные ему имена кладём в sys.modules —
# так его можно загрузить по пути и при этом не трогать sys.path (иначе он перебьёт `server` у других тестов).
sys.modules.setdefault("oniproj", oniproj)
onitpl = _load("onitpl", KIT / "onitpl.py")
sys.modules.setdefault("onitpl", onitpl)
onibase = _load("onibase", KIT / "onibase.py")
sys.modules.setdefault("onibase", onibase)
oniscreens = _load("oniscreens", KIT / "oniscreens.py")

NS = "http://schemas.flexem.com/fs/model/1"
XSI = "http://www.w3.org/2001/XMLSchema-instance"


def _window(uid, name, width, height, objects):
    return f'''<?xml version="1.0" encoding="utf-8"?>
<HMIWindowInfo xmlns="{NS}" xmlns:xsi="{XSI}">
  <UniqueId>{uid}</UniqueId>
  <Name>{name}</Name>
  <Width>{width}</Width>
  <Height>{height}</Height>
  <GraphicsName />
{objects}
</HMIWindowInfo>'''


def _text(uid, label, x, y, w, h):
    return f'''  <GraphicsBase xsi:type="StaticTextInfo">
    <GraphicsName>Static Text</GraphicsName><UniqueId>{uid}</UniqueId><ZIndex>1</ZIndex>
    <NormalInfo><Position><X>{x}</X><Y>{y}</Y><Width>{w}</Width><Height>{h}</Height></Position>
      <StaticTextContentInfos><StaticTextContentInfo><LabelContent>{label}</LabelContent></StaticTextContentInfo></StaticTextContentInfos>
    </NormalInfo>
  </GraphicsBase>'''


def _switch(uid, x, y, w, h, abbreviation="", main="", register="", sub=""):
    raw = ""
    if main:
        raw = (f'<Raw><AddressWidth>Word</AddressWidth><DeviceId>dev-1</DeviceId>'
               f'<MainAddress>{main}</MainAddress><RegisterId>{register}</RegisterId>'
               f'<SubAddress>{sub}</SubAddress><Length>1</Length></Raw>')
    return f'''  <GraphicsBase xsi:type="SwitchInfo">
    <GraphicsName>Switch/Indicator Light</GraphicsName><UniqueId>{uid}</UniqueId><ZIndex>2</ZIndex>
    <NormalInfo><Position><X>{x}</X><Y>{y}</Y><Width>{w}</Width><Height>{h}</Height></Position></NormalInfo>
    <DynamicGraphInfo><BitAddressInfo><Abbreviation>{abbreviation}</Abbreviation>
      <DeviceAndAbbreviation>Device1:[Ethernet ПЛК:Modbus_TCP]:{abbreviation}</DeviceAndAbbreviation>
      <AddressType>Bit</AddressType>{raw}</BitAddressInfo></DynamicGraphInfo>
  </GraphicsBase>'''


def _number(uid, x, y, w, h, main, register, abbreviation=""):
    return f'''  <GraphicsBase xsi:type="NumericCharInfo">
    <GraphicsName>Numerical Value/Characters</GraphicsName><UniqueId>{uid}</UniqueId><ZIndex>3</ZIndex>
    <DisplaySettings><Position><X>{x}</X><Y>{y}</Y><Width>{w}</Width><Height>{h}</Height></Position></DisplaySettings>
    <CommunicationSettingNew><ReadAddress><AddressType>Word</AddressType>
      <Raw><AddressWidth>Word</AddressWidth><DeviceId>dev-1</DeviceId><MainAddress>{main}</MainAddress>
        <RegisterId>{register}</RegisterId><Length>1</Length></Raw>
      <Abbreviation>{abbreviation}</Abbreviation></ReadAddress></CommunicationSettingNew>
  </GraphicsBase>'''


def _picture(uid, x, y, w, h):
    return f'''  <GraphicsBase xsi:type="StaticPictureInfo">
    <GraphicsName>Static Picture</GraphicsName><UniqueId>{uid}</UniqueId><ZIndex>0</ZIndex>
    <NormalInfo><Position><X>{x}</X><Y>{y}</Y><Width>{w}</Width><Height>{h}</Height></Position>
      <ImageData>iVBORw0KGgo=</ImageData></NormalInfo>
  </GraphicsBase>'''


@pytest.fixture
def oni(tmp_path):
    """A project with two windows: the main one 1024×768 and a popup 800×480."""
    root = tmp_path / "Line"
    (root / "HMI" / "Frame" / "Basic").mkdir(parents=True)
    (root / "HMI" / "System").mkdir(parents=True)
    (root / "Line.fsprj").write_text(
        f'<?xml version="1.0"?><Project xmlns="{NS}"><Version>1.7</Version>'
        f'<SoftwareVersion>2.8.11916.0</SoftwareVersion></Project>', encoding="utf-8")
    main = _window("win-main", "Basic Window", 1024, 768, "\n".join([
        _text("t1", "Нория 1", 20, 20, 200, 30),
        _switch("s1", 20, 60, 80, 40, abbreviation="4X_bit3.13"),
        _switch("s2", 20, 120, 80, 40, main="13", register="257"),          # SRB13
        _number("n1", 20, 180, 120, 30, main="799999", register="65791"),   # LW799999
        _number("n2", 20, 220, 120, 30, main="70", register="65792"),       # SRW70
        _picture("p1", 300, 60, 64, 64),
        _switch("s3", 20, 300, 80, 40),                                     # ни к чему не привязан
        _text("t2", "За окном", 1100, 800, 200, 40),                        # целиком за окном
    ]))
    (root / "HMI" / "Frame" / "Basic" / "win-main.wcfg").write_text(main, encoding="utf-8")
    popup = _window("win-popup", "Popup", 800, 480, _text("t3", "Ручной режим", 10, 10, 200, 30))
    (root / "HMI" / "Frame" / "Basic" / "win-popup.wcfg").write_text(popup, encoding="utf-8")
    (root / "HMI" / "System" / "ConnectInfo.cfg").write_text(
        f'<?xml version="1.0"?><ConnectInfo xmlns="{NS}"><InternetPLCInfo>'
        f'<DeviceAlias>Device1</DeviceAlias><PLCName>Modbus_TCP</PLCName><PLCID>400</PLCID>'
        f'<DefaultStation>1</DefaultStation></InternetPLCInfo></ConnectInfo>', encoding="utf-8")
    (root / "HMI" / "System" / "GlobalConfigInfo.cfg").write_text(
        f'<?xml version="1.0"?><GlobalConfigInfo xmlns="{NS}">'
        f'<InitWindow>win-main</InitWindow></GlobalConfigInfo>', encoding="utf-8")
    return root


def test_the_project_is_read_from_the_folder_the_fsprj_or_the_hmi_dir(oni):
    """Инженер показывает папку проекта, сам .fsprj или HMI — разбор находит проект в любом случае."""
    for given in (oni, oni / "Line.fsprj", oni / "HMI"):
        p = oniproj.load(given)
        assert p.root == oni and len(p.windows) == 2


def test_windows_carry_their_size_and_a_name_from_the_first_text(oni):
    """У окон нет своих имён: имя — первый текст на окне, личность — GUID."""
    got = oniproj.windows(oni)
    assert got["version"] == "1.7" and got["software"] == "2.8.11916.0"
    assert got["init_window"] == "win-main"
    assert got["devices"] == [{"name": "Device1", "plc": "Modbus_TCP", "id": "400", "station": "1"}]
    main = next(w for w in got["windows"] if w["id"] == "win-main")
    assert (main["width"], main["height"]) == (1024, 768)
    assert main["name"] == "Нория 1" and main["objects"] == 8


def test_an_address_is_the_abbreviation_or_is_built_from_the_register(oni):
    """Адрес — Abbreviation, а если её нет, то RegisterId + MainAddress: 257 → SRB13, 65791 → LW799999."""
    got = oniproj.addresses(oni)
    by = {a["address"]: a for a in got["addresses"]}
    assert "4X_bit3.13" in by and by["4X_bit3.13"]["type"] == "Bit"
    assert "SRB13" in by and by["SRB13"]["count"] == 1
    assert "LW799999" in by and "SRW70" in by
    assert by["SRB13"]["windows"] == ["win-main"]


def test_objects_show_what_they_are_and_what_they_read(oni):
    """Объект: тип словами, подпись, координаты, привязка и есть ли картинка."""
    got = oniproj.objects(oni, "Нория 1")
    items = {o["id"]: o for o in got["window"]["items"]}
    assert items["s1"]["kind"] == "клавиша / индикатор"
    assert items["s1"]["addresses"][0]["address"] == "4X_bit3.13"
    assert items["n1"]["addresses"][0]["address"] == "LW799999"
    assert items["p1"]["picture"] is True and items["t1"]["picture"] is False
    assert (items["t1"]["x"], items["t1"]["y"], items["t1"]["w"]) == (20, 20, 200)
    assert items["s3"]["addresses"] == []


def test_the_panel_resolution_is_the_biggest_window(oni):
    """Разрешение панели — самое большое окно: всплывающие меньше и экран не задают."""
    got = oniproj.panel(oni)
    assert got["panel"]["id"] == "1024x768" and got["panel"]["window"] == "win-main"
    assert "800×480" in got["panel"]["sizes"]
    assert [r["id"] for r in got["resolutions"]][:3] == ["800x480", "1024x600", "1024x768"]
    assert oniproj.resolution_of(800, 480)["id"] == "800x480"
    assert oniproj.resolution_of(1234, 567)["id"] == "1234x567"      # не из списка — честно говорим


def test_check_names_the_window_and_counts_the_objects(oni):
    """Проверка — по строке на окно: за окном, за краем больше 20 точек, ни к чему не привязан."""
    got = oniproj.check(oni)
    assert got["summary"]["error"] == 1
    assert got["windows"] == 2 and got["objects"] == 9 and got["addresses"] == 4
    errors = [i for i in got["issues"] if i["level"] == "error"]
    assert len(errors) == 1 and "целиком за окном" in errors[0]["text"]
    assert "Нория 1" in errors[0]["text"]
    warnings = " ".join(i["text"] for i in got["issues"] if i["level"] == "warning")
    assert "ни к чему не привязаны" in warnings


def test_a_new_project_is_created_at_the_chosen_resolution(tmp_path):
    """Разрешение — выбор инженера: проект под 800×480 получает окно 800×480, а не 1024×768 из константы."""
    got = oniproj.new_project(tmp_path / "Line", "Line", "800x480", title="Линия приёмки")
    assert got["panel"]["id"] == "800x480" and got["panel"]["w"] == 800
    assert got["devices"] == [{"name": "Device1", "plc": "Modbus_TCP", "id": "400", "station": "1"}]
    assert (tmp_path / "Line" / "Line.fsprj").is_file()
    back = oniproj.load(tmp_path / "Line")
    assert len(back.windows) == 1 and (back.windows[0].width, back.windows[0].height) == (800, 480)
    assert back.windows[0].name == "Линия приёмки"
    assert back.init_window == got["init_window"] == back.windows[0].id
    uuid.UUID(back.init_window)   # ONI opens windows by GUID: «win-main» is not one
    assert got["base"]["from_template"] is False and "не открыть" in got["base"]["note"]
    with pytest.raises(oniproj.OniError, match="уже есть"):
        oniproj.new_project(tmp_path / "Line", "Line", "800x480")
    with pytest.raises(oniproj.OniError, match="не понято"):
        oniproj.new_project(tmp_path / "X", "X", "большой")


def test_a_window_is_written_back_without_losing_anything(oni):
    """Перезапись окна: разобранное окно до и после совпадает — объекты, типы, координаты, адреса."""
    p = oniproj.load(oni)
    w = p.window("Нория 1")
    before = [o.as_dict() for o in w.objects]
    got = oniproj.write_window(w)
    assert got["same"] is True and got["objects"] == len(before)
    assert (got["width"], got["height"]) == (1024, 768)
    back = oniproj.load(oni).window("Нория 1")
    assert [o.as_dict() for o in back.objects] == before


def test_a_carriage_return_survives_a_rewrite(tmp_path):
    """`\r\n` в подписи не превращается в `\n`: XML-парсер нормализует сырой CR, поэтому он экранируется."""
    root = tmp_path / "P"
    (root / "HMI" / "Frame" / "Basic").mkdir(parents=True)
    (root / "P.fsprj").write_text(f'<Project xmlns="{NS}"><Version>1</Version></Project>', encoding="utf-8")
    win = _window("w1", "Basic Window", 800, 480, _text("t1", "Перевести в &#13;&#10;ручной режим", 10, 10, 200, 30))
    (root / "HMI" / "Frame" / "Basic" / "w1.wcfg").write_text(win, encoding="utf-8")
    p = oniproj.load(root)
    assert p.windows[0].objects[0].label == "Перевести в \r\nручной режим"
    assert oniproj.write_window(p.windows[0])["same"] is True
    assert oniproj.load(root).windows[0].objects[0].label == "Перевести в \r\nручной режим"


def test_a_folder_that_is_not_an_oni_project_says_so(tmp_path):
    """Не проект ONI — понятная ошибка, а не пустой список окон."""
    with pytest.raises(oniproj.OniError, match="нет проекта ONI"):
        oniproj.load(tmp_path)
    (tmp_path / "x.txt").write_text("не проект", encoding="utf-8")
    with pytest.raises(oniproj.OniError, match="не проект ONI"):
        oniproj.load(tmp_path / "x.txt")


def test_the_mcp_server_serves_the_screens(oni):
    """Инструменты MCP: окна, объекты, адреса, проверка, разрешение — и ошибка на чужой папке."""
    code = f'''
import json, sys
sys.path.insert(0, {str(KIT)!r})
import server
out = []
for name, args in [("oni_windows", {{"path": {str(oni)!r}}}),
                   ("oni_objects", {{"path": {str(oni)!r}, "window": "Нория 1"}}),
                   ("oni_addresses", {{"path": {str(oni)!r}}}),
                   ("oni_check", {{"path": {str(oni)!r}}}),
                   ("oni_panel", {{"path": {str(oni)!r}}}),
                   ("oni_write_window", {{"path": {str(oni)!r}, "window": "Нория 1"}}),
                   ("oni_new_project", {{"path": {str(oni / "new")!r}, "name": "New", "resolution": "1280x800"}}),
                   ("oni_windows", {{"path": {str(oni / "nope")!r}}})]:
    r = server._call(name, args)
    out.append({{"name": name, "text": r["content"][0]["text"], "error": bool(r.get("isError"))}})
print(json.dumps(out, ensure_ascii=False))
'''
    res = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120)
    assert res.returncode == 0, res.stderr
    out = json.loads(res.stdout)
    assert [o["error"] for o in out] == [False] * 7 + [True]
    assert json.loads(out[0]["text"])["windows"][0]["id"] == "win-main"
    assert json.loads(out[1]["text"])["window"]["name"] == "Нория 1"
    assert len(json.loads(out[2]["text"])["addresses"]) == 4
    assert json.loads(out[3]["text"])["summary"]["error"] == 1
    assert json.loads(out[4]["text"])["panel"]["id"] == "1024x768"
    assert json.loads(out[5]["text"])["same"] is True
    assert json.loads(out[6]["text"])["panel"]["id"] == "1280x800"
    assert "нет такой папки" in out[7]["text"]


def _spec():
    """Спецификация в том виде, в каком её отдаёт `plcspec`: механизмы, объектные сигналы, каналы ввода-вывода."""
    return {
        "project": {"name": "Линия протравливания", "controller": "M241", "panel": "ONI"},
        "mechanisms": [
            {"id": "N1", "type": "noria", "title": "Нория 1",
             "in": {"speed": "DI.I0", "belt": "!DI.I1", "local_stop": ""},
             "out": {"run": "DQ.Q0"}, "params": {"start_delay_s": 5}},
            {"id": "C1", "type": "conveyor", "title": "Конвейер 1",
             "in": {"speed": "DI.I3"}, "out": {"run": "DQ.Q1"}},
        ],
        "signals": [{"id": "EStop", "title": "Аварийный стоп", "role": "estop", "channel": "!DI.I5"}],
    }


def test_screens_are_drawn_from_the_specification(tmp_path):
    out = tmp_path / "HMI"
    made = oniscreens.build(_spec(), out)
    assert set(w["name"] for w in made["windows"]) == {"Линия протравливания", "Нория 1", "Конвейер 1"}
    project = oniproj.load(out)
    assert project.check()["summary"] == {"error": 0, "warning": 0, "info": 0}
    assert project.panel()["id"] == "1024x768"


def test_every_signal_gets_its_own_modbus_register(tmp_path):
    made = oniscreens.build(_spec(), tmp_path / "HMI")
    bits = [m for m in made["map"] if m["kind"] == "bit"]
    words = [m for m in made["map"] if m["kind"] == "word"]
    assert len({m["address"] for m in bits}) == len(bits), "два сигнала на одном бите"
    assert all(m["address"].startswith("4X_bit") for m in bits)
    assert [m["address"] for m in words] == ["4X1001"], "число должно идти в регистр хранения 4X"
    assert {m["role"] for m in bits} >= {"speed", "belt", "run", "estop", "cmd_start", "cmd_stop"}


def test_a_key_shows_its_caption_and_writes_its_command(tmp_path):
    out = tmp_path / "HMI"
    oniscreens.build(_spec(), out)
    noria = oniproj.load(out).window("Нория 1")
    start = [o for o in noria.objects if o.label == "Пуск"]
    assert len(start) == 1, "у клавиши «Пуск» должна быть подпись"
    assert start[0].addresses and start[0].addresses[0]["address"].startswith("4X_bit")


def test_a_navigation_key_opens_a_window_and_reads_nothing(tmp_path):
    out = tmp_path / "HMI"
    oniscreens.build(_spec(), out)
    project = oniproj.load(out)
    back = [o for o in project.window("Нория 1").objects if o.label == "Назад"]
    assert back, "на экране механизма должна быть клавиша возврата"
    assert back[0].navigates and back[0].addresses == [], "у перехода не должно быть адреса"
    assert project.check()["summary"]["warning"] == 0, "переход не должен считаться мёртвой клавишей"


def test_a_signal_without_a_channel_is_named_not_hidden(tmp_path):
    made = oniscreens.build(_spec(), tmp_path / "HMI")
    assert "N1.local_stop" in made["unwired"]
    assert "N1.cmd_start" not in made["unwired"], "своя команда — не пропавший канал"


def test_the_emergency_stop_sits_on_the_main_screen_not_inside_a_tile(tmp_path):
    out = tmp_path / "HMI"
    oniscreens.build(_spec(), out)
    project = oniproj.load(out)
    assert "Аварийный стоп" in [o.label for o in project.window(project.init_window).objects]
    assert "Аварийный стоп" not in [o.label for o in project.window("Нория 1").objects]


def test_screens_refuse_a_folder_that_already_holds_screens(tmp_path):
    out = tmp_path / "HMI"
    oniscreens.build(_spec(), out)
    with pytest.raises(oniscreens.ScreenError, match="уже есть"):
        oniscreens.build(_spec(), out)


def test_an_unknown_resolution_is_refused(tmp_path):
    with pytest.raises(oniscreens.ScreenError, match="разрешение"):
        oniscreens.build(_spec(), tmp_path / "HMI", resolution="1024x768x2")


def test_a_specification_without_mechanisms_is_refused(tmp_path):
    with pytest.raises(oniscreens.ScreenError, match="ни одного механизма"):
        oniscreens.build({"mechanisms": []}, tmp_path / "HMI")


# --- the installed ONI Visual Studio: a new project starts from the template of the panel model -------------------
#
# The fixture is a tiny installation written here in the same form ONI Visual Studio 3.x keeps on disk: the model
# index (Device/HMI/HMI_index_new.CFG), the ONI brand file (Device/HMI/Custom/315.xml) with the articles of each
# model, and the template of one model (Template/HMI/FE4070.tpl, a zip). Nothing of the real installation is in
# the repository; `SYSAI_ONI_HOME` on a PC with ONI points at the real one.

_START = "ad16075d-af58-45b3-8b28-deba24a30061"


def _oni_install(root: Path) -> Path:
    hmi = root / "Device" / "HMI"
    (hmi / "Custom").mkdir(parents=True)
    (hmi / "HMI_index_new.CFG").write_text(
        '<?xml version="1.0" encoding="utf-8"?><HMITypes>'
        '<HMIType ID="1005" Name="FE4070" LCD_Size="7.0" DisplaySizeX="800" DisplaySizeY="480" SubType=""></HMIType>'
        '<HMIType ID="1050" Name="FE4097" LCD_Size="9.7" DisplaySizeX="1024" DisplaySizeY="768"></HMIType>'
        '</HMITypes>', encoding="utf-8")
    arr = "http://schemas.microsoft.com/2003/10/Serialization/Arrays"
    (hmi / "Custom" / "315.xml").write_text(
        f'<?xml version="1.0" encoding="utf-8"?><HmiOemConfig xmlns="http://schemas.gongkongfan.net/studio/hmiconfig/oem">'
        f'<DescriptionMappings xmlns:d2p1="{arr}"><d2p1:KeyValueOfintstring><d2p1:Key>1005</d2p1:Key>'
        f'<d2p1:Value>ETG-CP-070,ETG-A8TS-HSSN-S-070</d2p1:Value></d2p1:KeyValueOfintstring>'
        f'<d2p1:KeyValueOfintstring><d2p1:Key>1050</d2p1:Key><d2p1:Value>ETG-CP-097</d2p1:Value>'
        f'</d2p1:KeyValueOfintstring></DescriptionMappings><NameMappings xmlns:d2p1="{arr}">'
        f'<d2p1:KeyValueOfintstring><d2p1:Key>1005</d2p1:Key><d2p1:Value>Resistive7"</d2p1:Value>'
        f'</d2p1:KeyValueOfintstring></NameMappings></HmiOemConfig>', encoding="utf-8")
    tdir = root / "Template" / "HMI"
    (tdir / "Custom" / "315").mkdir(parents=True)
    with zipfile.ZipFile(tdir / "FE4070.tpl", "w") as z:
        z.writestr("FE4070.fsprj", onitpl.FSPRJ)
        z.writestr(f"HMI/Frame/Basic/{_START}.wcfg",
                   onitpl.WINDOW.format(uid=_START, objects="", h=480, w=800, id=1, name="Basic Window"))
        z.writestr("HMI/Frame/Basic/sys-login.wcfg",
                   onitpl.WINDOW.format(uid="sys-login", objects="", h=200, w=300, id=29005, name="User login"))
        z.writestr("HMI/Frame/Keyboard/kb.wcfg",
                   onitpl.WINDOW.format(uid="kb", objects="", h=200, w=300, id=1, name="Keyboard"))
        z.writestr("HMI/System/ConnectInfo.cfg",
                   f'<HMIProjectInfo xmlns="{NS}" xmlns:i="{XSI}"><DeviceId>11111111-1111-1111-1111-111111111111'
                   '</DeviceId><EthernetConnectionInfo><EthernetHMIInfos/><EthernetPLCInfos/><InternetPLCInfos/>'
                   '</EthernetConnectionInfo><ID>1020</ID><Name>FE6070C</Name><Version>8</Version></HMIProjectInfo>')
        z.writestr("HMI/System/GlobalConfigInfo.cfg",
                   f'<GlobalConfigInfo xmlns="{NS}" xmlns:i="{XSI}"><InitWindow>{_START}</InitWindow>'
                   f'<HomeWindowId>{_START}</HomeWindowId></GlobalConfigInfo>')
    with zipfile.ZipFile(tdir / "Custom" / "315" / "1005.ptpl", "w") as z:
        z.writestr("HMI\\Frame\\Startup\\Startup.sscfg", "<SplashScreenConfig/>")
    return root


def test_the_fsprj_has_the_root_oni_writes(tmp_path):
    """Regression: the project file was `<Project>`; ONI Visual Studio writes and reads `<FsProject>` with the
    language and the HMI switch (Dostoevo.fsprj and every template of ONI 3.x)."""
    oniproj.new_project(tmp_path / "P", "P", "800x480")
    r = ET.parse(tmp_path / "P" / "P.fsprj").getroot()
    assert r.tag == f"{{{NS}}}FsProject"
    assert r.findtext(f"{{{NS}}}CurrentLanguageId") == "1" and r.findtext(f"{{{NS}}}EnableHMI") == "true"
    made = oniscreens.build(_spec(), tmp_path / "S")
    assert ET.parse(tmp_path / "S" / "S.fsprj").getroot().tag == f"{{{NS}}}FsProject"


def test_windows_are_opened_by_guid_and_hold_their_objects_in_graphicses(tmp_path):
    """Regression: windows were called «win-main» and kept objects straight under the window. ONI refers to a
    window by GUID (keys, the start window) and keeps the objects in `<Graphicses>` with a window number."""
    made = oniscreens.build(_spec(), tmp_path / "S")
    project = oniproj.load(tmp_path / "S")
    ids = {w.id for w in project.windows}
    for w in project.windows:
        uuid.UUID(w.id)
        assert w.root.find(f"{{{NS}}}Graphicses") is not None
        assert w.root.findtext(f"{{{NS}}}Id").isdigit()
    assert project.init_window == made["init_window"] in ids
    targets = [e.text for w in project.windows for e in w.root.iter(f"{{{NS}}}Window")]
    assert targets and all(t in ids for t in targets)
    numbers = [w.root.findtext(f"{{{NS}}}Id") for w in project.windows]
    assert len(set(numbers)) == len(numbers)
    assert oniscreens.build.__defaults__ and made["base"]["from_template"] is False


def test_a_panel_article_picks_the_model_template_of_the_installed_oni(tmp_path):
    home = _oni_install(tmp_path / "ONI")
    got = onibase.pick("ЕTG CP 070".replace("Е", "E"), str(home))
    assert (got["id"], got["model"], got["name"], got["w"], got["h"]) == ("1005", "FE4070", 'Resistive7"', 800, 480)
    assert got["splash"].endswith("1005.ptpl")
    assert onibase.pick("fe4070", str(home))["id"] == "1005"
    with pytest.raises(onibase.BaseError, match="нет шаблона FE4097.tpl"):
        onibase.pick("ETG-CP-097", str(home))
    with pytest.raises(onibase.BaseError, match="модели «XX-1» нет"):
        onibase.pick("XX-1", str(home))


def test_screens_on_a_template_take_its_start_window_and_model(tmp_path):
    """With the panel model the project is the template of that model: the system windows stay, the main screen
    lies on the template's start window (number 1), the model and the PLC are in ConnectInfo, the screen size is the
    model's — not the `resolution` given."""
    home = _oni_install(tmp_path / "ONI")
    out = tmp_path / "Line"
    made = oniscreens.build(_spec(), out, resolution="1920x1080", panel="ETG-CP-070", oni_home=str(home),
                            plc_ip="10.0.0.7")
    assert made["base"]["from_template"] is True and made["base"]["model"] == "FE4070"
    assert made["init_window"] == _START
    assert (out / "Line.fsprj").is_file() and not (out / "FE4070.fsprj").exists()
    assert (out / "HMI" / "Frame" / "Startup" / "Startup.sscfg").is_file()
    project = oniproj.load(out)
    assert project.window("sys-login") is not None and project.window("kb") is not None
    main = project.window(_START)
    assert main.name == "Линия протравливания" and (main.width, main.height) == (800, 480)
    assert main.root.findtext(f"{{{NS}}}Id") == "1"
    mech = project.window("Нория 1")
    assert mech.root.findtext(f"{{{NS}}}Id") == "2" and (mech.width, mech.height) == (800, 480)
    conn = ET.parse(out / "HMI" / "System" / "ConnectInfo.cfg").getroot()
    assert conn.findtext(f"{{{NS}}}ID") == "1005" and conn.findtext(f"{{{NS}}}Name") == 'Resistive7"'
    plc = conn.find(f".//{{{NS}}}InternetPLCInfo")
    assert plc.findtext(f"{{{NS}}}PLCName") == "Modbus_TCP"
    assert plc.findtext(f"{{{NS}}}IPAddressInputInfo/{{{NS}}}Fixed") == "10.0.0.7"
    assert plc.findtext(f"{{{NS}}}IPPort/{{{NS}}}Constant") == "502"
    device = plc.findtext(f"{{{NS}}}DeviceId")
    lamps = [a for o in mech.objects for a in o.addresses]
    assert lamps and all(device in ET.tostring(mech.root, encoding="unicode") for _ in lamps[:1])
    assert project.devices == [{"name": "Device1", "plc": "Modbus_TCP", "id": "400", "station": "1"}]
    assert project.check()["summary"]["error"] == 0


def test_a_new_project_from_a_template_needs_no_resolution(tmp_path):
    home = _oni_install(tmp_path / "ONI")
    got = oniproj.new_project(tmp_path / "P", "P", "", title="Склад", panel="ETG-CP-070", oni_home=str(home))
    assert got["panel"]["id"] == "800x480" and got["base"]["from_template"] is True
    assert got["windows"][0]["name"] == "Склад"
    with pytest.raises(oniproj.OniError, match="не пустая|уже есть"):
        oniproj.new_project(tmp_path / "P", "P", "", panel="ETG-CP-070", oni_home=str(home))


def test_without_an_installed_oni_a_panel_is_refused_with_what_to_do(tmp_path, monkeypatch):
    monkeypatch.delenv("SYSAI_ONI_HOME", raising=False)
    monkeypatch.setattr(onibase, "INSTALLED", ())
    with pytest.raises(oniscreens.ScreenError, match="oni_home"):
        oniscreens.build(_spec(), tmp_path / "S", panel="ETG-CP-070")


def test_a_template_cannot_write_outside_the_project(tmp_path):
    bad = tmp_path / "bad.tpl"
    with zipfile.ZipFile(bad, "w") as z:
        z.writestr("../evil.txt", "x")
    with pytest.raises(onibase.BaseError, match="за пределами"):
        onibase._extract(bad, tmp_path / "out")
    assert not (tmp_path / "evil.txt").exists()


def test_keys_of_the_template_system_windows_are_not_dead_keys(tmp_path):
    """Regression: a project from the ONI template got ten «keys that read nothing» warnings from its own
    keyboards and system windows. Their keys do the panel's own functions; a dead key on a user window still counts."""
    dead = onitpl.BUTTON.format(uid="k1", z=1, x=10, y=10, w=60, h=30, text="Enter", raw="", actions="")
    root = tmp_path / "P"
    for folder, uid, number in (("Keyboard", "kb", 1), ("Basic", "sys-login", 29005), ("Basic", "user", 3)):
        (root / "HMI" / "Frame" / folder).mkdir(parents=True, exist_ok=True)
        (root / "HMI" / "Frame" / folder / f"{uid}.wcfg").write_text(
            onitpl.WINDOW.format(uid=uid, objects=dead, h=480, w=800, id=number, name=uid), encoding="utf-8")
    (root / "P.fsprj").write_text(onitpl.FSPRJ, encoding="utf-8")
    p = oniproj.load(root)
    assert {w.id: w.system for w in p.windows} == {"kb": True, "sys-login": True, "user": False}
    dead_said = [i for i in p.check()["issues"] if "ни к чему не привязаны" in i["text"]]
    assert [i["window"] for i in dead_said] == ["user"]
