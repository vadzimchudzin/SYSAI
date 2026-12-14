"""«Обновить сейчас» и установщик в один клик (TASKBAR T7–T8): the .exe SYSAI gives out with the server and the
one-time code inside, the button «Обновить всех / выбранных», the revision in the pulse and the synchronizer
updating at once instead of waiting for its retry."""
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agents" / "sync"))

from sysai_agent import core, desktop as D, hermes, update  # noqa: E402

from app.net import agents, installer  # noqa: E402


# --------------------------------------------------------------------------------------------- the one-click .exe
def test_the_installer_exe_carries_the_server_and_the_code():
    blob = installer.exe("https://sysai.example", "7K2M-9QXA")
    assert blob[:2] == b"MZ", "это настоящий исполняемый файл Windows"
    at = blob.find(installer.MARKER)
    assert at > 0
    block = blob[at + len(installer.MARKER):at + len(installer.MARKER) + installer.BLOCK]
    assert block[:installer.FIELD].rstrip(b"\0") == b"https://sysai.example"
    assert block[installer.FIELD:].rstrip(b"\0") == b"7K2M-9QXA"
    # всё остальное — байт в байт тот же файл: подменяется только блок настроек
    original = installer.EXE.read_bytes()
    assert len(blob) == len(original)
    assert blob[:at] == original[:at]
    tail = at + len(installer.MARKER) + installer.BLOCK
    assert blob[tail:] == original[tail:]


def test_the_exe_without_a_code_asks_for_it_on_the_pc():
    blob = installer.exe("https://sysai.example")
    at = blob.find(installer.MARKER)
    block = blob[at + len(installer.MARKER):at + len(installer.MARKER) + installer.BLOCK]
    assert block[:installer.FIELD].rstrip(b"\0") == b"https://sysai.example"
    assert block[installer.FIELD:].strip(b"\0") == b""


def test_the_exe_downloads_from_the_agents_page(client, net_agent):
    r = client.get("/agents/download/SYSAI-Setup.exe")
    assert r.status_code == 200 and r.content[:2] == b"MZ"
    assert "SYSAI-Setup.exe" in r.headers["content-disposition"]
    issued_code = agents.issue_code(net_agent["id"])
    r = client.get(f"/agents/{net_agent['id']}/setup.exe", params={"code": issued_code})
    assert r.status_code == 200 and r.content[:2] == b"MZ"
    assert net_agent["name"] in r.headers["content-disposition"]
    at = r.content.find(installer.MARKER)
    code = r.content[at + len(installer.MARKER) + installer.FIELD:at + len(installer.MARKER) + installer.BLOCK]
    assert code.rstrip(b"\0") == issued_code.encode("ascii")


def test_a_new_build_of_the_same_version_reaches_the_computers():
    """Версию забыли поднять — компьютеры всё равно обновляются: SYSAI называет сборку, а не только номер (B9).

    Так и вышло 19.11: три правки синхронизатора 0.4.9 ушли без бампа, и ни один компьютер обновление не получил:
    номер тот же — «новее нет». Сборка считается по исходникам, поэтому другие исходники — другая сборка."""
    state = {"offer": {"version": update.__version__, "sha256": "a" * 64,
                       "build": "b" * 64, "auto_update": True}}
    got = update.due(state, now=1000.0)
    assert got and got["build"] == "b" * 64


def test_the_build_the_computer_already_has_is_not_installed_again():
    same = update.local_build()
    state = {"offer": {"version": update.__version__, "sha256": "a" * 64, "build": same, "auto_update": True}}
    assert update.due(state, now=1000.0) == {}
    # уже пробовали эту сборку — не раньше RETRY, что бы ни делал помощник
    other = {"version": update.__version__, "sha256": "a" * 64, "build": "c" * 64, "auto_update": True}
    state = {"offer": other, "update_to": update.key_of(other), "update_at": 1000.0}
    assert update.due(state, now=1001.0) == {}
    state["offer"] = {"version": update.__version__, "sha256": "a" * 64, "build": "d" * 64, "auto_update": True}
    assert update.due(state, now=1001.0)["build"] == "d" * 64       # другая сборка — можно сразу


def test_the_server_and_the_computer_count_the_build_the_same_way(client, net_agent):
    """Сборка считается одной и той же функцией с обеих сторон — иначе сравнение ничего не значит."""
    from app.net import access as A
    offered = A.document(net_agent["id"])["doc"]["synchronizer"]
    assert offered["build"] == installer.build() == update.local_build()
    assert offered["version"] == installer.version() == update.__version__
    named, _, sha = installer.wheel()
    assert named == f"sysai_agent-{update.__version__}-py3-none-any.whl" and sha == offered["sha256"]
    # исходники изменились — сборка другая (так и ловится забытый бамп версии)
    before = installer.build()
    src = installer.SYNC / "sysai_agent" / "update.py"
    saved = src.read_bytes()
    try:
        src.write_bytes(saved + "\n# правка без бампа версии\n".encode("utf-8"))
        assert installer.build() != before
    finally:
        src.write_bytes(saved)
    assert installer.build() == before


def test_the_agents_page_shows_the_version_the_computer_reports(client, net_agent):
    """Ключ версии у синхронизатора — «sysai-agent» (core.versions), а страница читала «sync»: колонка «Версии»
    была пустой у всех, а метка «есть обновление» не появлялась никогда. Теперь видно и версию, и отставание."""
    client.post("/agents/api/heartbeat", headers=net_agent["headers"],
                json={"versions": {"sysai-agent": "0.1.0", "python": "3.12.7"}})
    page = client.get("/agents").text
    assert "синхр. 0.1.0" in page
    assert "обновляется" in page                      # SYSAI отдаёт новее — компьютер догонит сам
    client.post("/agents/api/heartbeat", headers=net_agent["headers"],
                json={"versions": {"sysai-agent": installer.version()}})
    page = client.get("/agents").text
    assert f"синхр. {installer.version()}" in page and "обновляется</span>" not in page


def test_the_agent_gets_the_address_the_app_is_really_mounted_under(client, net_agent):
    """Адрес агента — тот, что действительно доходит до приложения.

    Hostless монтирует приложение под путём (`/apps/sysai`), а `request.base_url` этот путь теряет, если платформа
    не задаёт root_path: агент получал `https://host/v1` и каждый вызов модели кончался страницей платформы
    «404 — Resource not found» вместо шлюза SYSAI. `X-Forwarded-Prefix` (и root_path) возвращают путь на место.
    """
    from starlette.requests import Request
    from app.net import routes as net_routes
    from app import config

    def scope(prefix="", root=""):
        headers = [(b"x-forwarded-prefix", prefix.encode())] if prefix else []
        return {"type": "http", "method": "GET", "path": "/agents", "root_path": root, "scheme": "https",
                "server": ("sysai.example", 443), "headers": headers, "query_string": b""}

    public = config.PUBLIC_URL
    config.PUBLIC_URL = ""
    try:
        assert net_routes._server(Request(scope())) == "https://sysai.example"
        assert net_routes._server(Request(scope(prefix="/apps/sysai"))) == "https://sysai.example/apps/sysai"
        assert net_routes._server(Request(scope(root="/apps/sysai"))) == "https://sysai.example/apps/sysai"
        assert net_routes._server(Request(scope(prefix="apps/sysai"))) == "https://sysai.example/apps/sysai"
        config.PUBLIC_URL = "https://public.example/apps/sysai"
        assert net_routes._server(Request(scope(prefix="/other"))) == "https://public.example/apps/sysai", \
            "PUBLIC_URL главнее заголовков"
    finally:
        config.PUBLIC_URL = public

    health = client.get("/health").json()
    assert health["public"].startswith("http"), "адрес, который получит агент, виден в /health"
    page = client.get(f"/agents/{net_agent['id']}").text
    assert "/v1/models" in page and "401" in page, "страница агента говорит, каким должен быть ответ шлюза"


def test_a_reinstall_needs_no_code_and_keeps_the_connection(client, net_agent):
    """Переустановка — путь для машины, которая не может обновиться сама.

    Код подключения одноразовый, и старый установщик требовал его даже там, где компьютер уже подключён, а на
    «код не принят» обрывал всю установку. Теперь код нужен только новому компьютеру: install.ps1 видит
    agent.json, оставляет прежнее подключение и переустанавливает файлы.
    """
    assert installer.one_liner("https://sysai.example") == \
        "irm https://sysai.example/agents/api/install.ps1 | iex", "переустановка — без кода"
    assert installer.one_liner("https://sysai.example", "7K2M-9QXA").startswith("$env:SYSAI_CODE='7K2M-9QXA';")
    script = installer.script("https://sysai.example")
    assert "$Joined = Test-Path (Join-Path $SysaiHome 'agent.json')" in script
    assert "оставляю прежнее подключение" in script, "уже подключённый компьютер не теряет подключение"
    assert "если он открыт, и запустите установщик снова" in script  # прежняя подсказка на месте

    client.post("/agents/api/heartbeat", headers=net_agent["headers"],
                json={"versions": {"sysai-agent": "0.4.9"}})
    page = client.get(f"/agents/{net_agent['id']}").text
    assert "Переустановить на компьютере без нового кода" in page
    assert "irm http://testserver/agents/api/install.ps1 | iex" in page, "строка переустановки — без кода"
    assert f"/agents/{net_agent['id']}/setup.exe" in page
    assert "health" in page, "страница говорит, где смотреть, если служба отдаёт старое"


# --------------------------------------------------------------------------------------------- «обновить сейчас»
def test_update_all_bumps_the_revision_and_the_pulse_carries_it(client, net_agent):
    assert client.post("/agents/api/heartbeat", headers=net_agent["headers"], json={}).json()["update_rev"] == 0
    r = client.post("/agents/update", data={"scope": "all"}, follow_redirects=False)
    assert r.status_code == 303
    assert client.post("/agents/api/heartbeat", headers=net_agent["headers"], json={}).json()["update_rev"] == 1
    # второе нажатие — новая ревизия: компьютер обновится ещё раз
    client.post("/agents/update", data={"scope": "all"}, follow_redirects=False)
    assert client.post("/agents/api/heartbeat", headers=net_agent["headers"], json={}).json()["update_rev"] == 2


def test_update_picked_agents_only(client, net_agent):
    from app.db import SessionLocal, User
    from app.net import agents
    with SessionLocal() as s:
        admin = s.query(User).filter(User.role == "superuser").first()
        admin_id = admin.id
    other = agents.create(admin_id, "opo-second", None, None, "hermes", "", by="test")
    client.post("/agents/update", data={"scope": "picked", "ids": [str(net_agent["id"])]}, follow_redirects=False)
    assert client.post("/agents/api/heartbeat", headers=net_agent["headers"], json={}).json()["update_rev"] == 1
    with SessionLocal() as s:
        from app.net.models import NetAgent
        assert int(s.get(NetAgent, other.id).update_rev or 0) == 0, "невыбранный агент не тронут"


def test_update_without_a_choice_asks_to_choose(client, net_agent):
    r = client.post("/agents/update", data={"scope": "picked"}, follow_redirects=False)
    assert r.status_code == 303 and "error=" in r.headers["location"]


# --------------------------------------------------------------------------------------------- the synchronizer
class _FakeClient:
    def __init__(self, answer):
        self.answer = answer

    def json(self, method, path, data=None):
        return self.answer


def test_the_pulse_turns_a_new_revision_into_an_immediate_update(tmp_path, monkeypatch):
    monkeypatch.setattr(hermes, "version", lambda: "")
    state = {"offer": {"version": "9.9.9", "sha256": "a" * 64, "auto_update": False},
             "update_to": "9.9.9", "update_at": 1000.0}
    assert update.due(state, now=1001.0) == {}, "автообновление выключено и попытка уже была"
    core.pulse(tmp_path, _FakeClient({"update_rev": 3}), state)
    assert state["update_force"] == 3 and "update_at" not in state
    assert update.due(state, now=1001.0)["version"] == "9.9.9", "«обновить сейчас» сильнее выключенного автообновления"


def test_the_window_is_installed_at_once_when_sysai_asks(tmp_path, monkeypatch):
    got = D.offer({"desktop": {"version": "0.7.0", "file": "sysai-desktop-0.7.0.zip", "sha256": "a" * 64,
                               "auto_update": False,
                               "electron": {"version": "44.10.2", "file": "electron-v44.10.2-win32-x64.zip",
                                            "sha256": "b" * 64, "urls": ["https://github.com/e.zip"]}}})
    monkeypatch.setattr(D.paths, "WINDOWS", True)
    state = {"desktop_offer": got}
    assert D.due(tmp_path, state) == {}
    state["update_force"] = 1
    assert D.due(tmp_path, state) == got


def test_a_new_build_is_announced_in_the_running_window(tmp_path, monkeypatch):
    heard = []
    monkeypatch.setattr(D, "notify", lambda home, text, kind="info", timeout=5: heard.append((text, kind)) or True)
    monkeypatch.setattr(D, "installed", lambda home: {"exe": "e", "app": "a", "sha256": "old"})
    monkeypatch.setattr(D, "_electron", lambda *a, **k: tmp_path / "electron")
    monkeypatch.setattr(D, "_app", lambda *a, **k: tmp_path / "app")
    monkeypatch.setattr(D, "_shortcuts", lambda *a, **k: {"done": []})
    monkeypatch.setattr(D, "_cleanup", lambda *a, **k: None)
    monkeypatch.setattr(D, "_lock", lambda home: tmp_path / "lock")
    monkeypatch.setattr(D.paths, "WINDOWS", True)
    (tmp_path / "app").mkdir()
    (tmp_path / "electron").mkdir()
    got = {"version": "0.7.0", "file": "sysai-desktop-0.7.0.zip", "sha256": "new",
           "electron": {"version": "44.10.2", "sha256": "b" * 64}}
    D.install(tmp_path, None, got, say=lambda *a: None)
    assert heard and heard[0][1] == "update" and "0.7.0" in heard[0][0]


def test_the_update_helper_stops_what_holds_the_files_before_installing(tmp_path):
    """На ПК обновление синхронизатора не ставилось никогда: Hermes держит запущенными инструменты хаба
    (`sysai-agent mcp …`) и хуки — это тот же sysai-agent.exe, и `uv tool install --force` не мог заменить занятые
    файлы. Помощник ждал только цикл, падал и повторял через 6 часов, по кругу; ставил только установщик (он их
    останавливает). Теперь помощник останавливает их перед каждой попыткой, как установщик."""
    text = update.script(tmp_path, tmp_path / "w.whl", "9.9.9", 4242)
    compile(text, "update_helper.py", "exec")
    stop = text.index('for exe in ("sysai-agent.exe", "sysai-agentw.exe")')
    install = text.index('"tool", "install", "--force"')
    loop = text.index("for i in range(3):")
    assert loop < text.index("if i:\n                stop_held()", loop) < install, "первая попытка мягкая, дальше — останавливает"
    assert stop < install and '"taskkill", "/F", "/T", "/IM", exe' in text


def test_the_update_helper_is_python_on_the_base_interpreter_not_powershell(tmp_path, monkeypatch):
    """SYSAT-16: цикл ушёл на обновление («Обновляюсь до 0.4.16»), а update.log так и не появился — помощник на
    PowerShell с «-ExecutionPolicy Bypass -WindowStyle Hidden» не запустился (политика домена или антивирус режут именно
    это), и компьютер был не на связи до следующего входа в Windows. Теперь помощник — Python из базового
    интерпретатора uv (не из папки инструмента, которую uv заменяет), отдельно от job-объекта лаунчера."""
    monkeypatch.setattr(update.paths, "WINDOWS", True)
    calls = []

    def popen(args, **kw):
        calls.append((args, kw))
        if kw["creationflags"] & update.BREAKAWAY:
            raise PermissionError("job does not allow breakaway")
    state = {}
    assert update.start(tmp_path, tmp_path / "w.whl", "9.9.9", state, popen=popen)
    assert len(calls) == 2, "без breakaway — вторая попытка, обычный запуск"
    args, kw = calls[-1]
    assert args[1:] == ["-I", "-X", "utf8", str(tmp_path / update.SCRIPT)] and "powershell" not in " ".join(args).lower()
    assert kw["creationflags"] == update.DETACHED
    helper = (tmp_path / update.SCRIPT).read_text(encoding="utf-8")
    assert "ExecutionPolicy" not in helper and "'pid': %d" % os.getpid() in helper
    assert "поднимет сторож" in helper, "не смог запустить цикл — говорит, кто поднимет"
    assert update.start(tmp_path, tmp_path / "w.whl", "9.9.9", {}, popen=lambda *a, **k: (_ for _ in ()).throw(OSError())) \
        is False


def test_the_new_version_restarts_hermes_after_the_helper(tmp_path, monkeypatch):
    """Помощник останавливает инструменты хаба, которые держит Hermes — новая версия перезапускает шлюз Hermes,
    иначе инструменты не поднимутся до его следующего перезапуска."""
    monkeypatch.setattr(update.paths, "WINDOWS", True)
    started = []
    state = {}
    ok = update.start(tmp_path, tmp_path / "w.whl", "9.9.9", state, popen=lambda *a, **k: started.append(a))
    assert ok and started
    assert state["restart_pending"] is True
    import json
    assert json.loads((tmp_path / "state.json").read_text(encoding="utf-8"))["restart_pending"] is True


def test_the_agent_card_names_the_window_sysai_gives_out(client, net_agent):
    """Карточка агента писала «окно агента 0.12.1, SYSAI отдаёт : поставится само» и у актуального окна: версию
    окна, что отдаёт SYSAI, в неё не передавали."""
    from app.net import desktop as W
    client.post("/agents/api/heartbeat", headers=net_agent["headers"],
                json={"versions": {"sysai-agent": installer.version(), "desktop": W.version()}})
    page = client.get(f"/agents/{net_agent['id']}").text
    assert "SYSAI отдаёт :" not in page
    assert "поставится само" not in page
    client.post("/agents/api/heartbeat", headers=net_agent["headers"],
                json={"versions": {"sysai-agent": installer.version(), "desktop": "0.0.1"}})
    page = client.get(f"/agents/{net_agent['id']}").text
    assert f"окно агента 0.0.1, SYSAI отдаёт {W.version()}" in page


def test_the_watchdog_task_brings_a_stopped_loop_back(tmp_path, monkeypatch):
    """SYSAT-16: цикл ушёл на обновление в 09:58, помощник не запустился — и до следующего входа в Windows никто его не
    поднял (Run-ключ срабатывает только при входе). Теперь цикл сам ставит задачу планировщика «SYSAI Agent»: при входе
    и каждые 5 минут `sysai-agentw run --watchdog`, без лимита в 3 дня, одна копия."""
    from xml.etree import ElementTree as ET
    from sysai_agent import watchdog
    monkeypatch.setattr(watchdog.paths, "WINDOWS", True)
    monkeypatch.setenv("USERDOMAIN", "SYSAT-16")
    monkeypatch.setenv("USERNAME", "user")
    seen = []

    class Done:
        def __init__(self, code):
            self.returncode, self.stdout, self.stderr = code, b"", b""

    def run(args, **kw):
        seen.append(args)
        if args[1] == "/Create":
            text = Path(args[args.index("/XML") + 1]).read_text(encoding="utf-16")
            seen.append(text)
        return Done(1 if args[1] == "/Query" and len(seen) == 1 else 0)
    state = {}
    exe = r"C:\Users\user\.local\bin\sysai-agentw.exe"
    assert watchdog.ensure(tmp_path, exe, state, run=run) == ""
    text = next(s for s in seen if isinstance(s, str))
    ns = {"t": "http://schemas.microsoft.com/windows/2004/02/mit/task"}
    task = ET.fromstring(text.split("\n", 1)[1])
    assert task.find(".//t:Exec/t:Command", ns).text == exe
    assert task.find(".//t:Exec/t:Arguments", ns).text == "run --watchdog"
    assert task.find(".//t:Repetition/t:Interval", ns).text == "PT5M"
    assert task.find(".//t:LogonTrigger", ns) is not None
    assert task.find(".//t:ExecutionTimeLimit", ns).text == "PT0S", "по умолчанию задачу снимают через 3 дня"
    assert task.find(".//t:MultipleInstancesPolicy", ns).text == "IgnoreNew"
    assert task.find(".//t:StopIfGoingOnBatteries", ns).text == "false"
    assert task.find(".//t:Principal/t:UserId", ns).text == "SYSAT-16\\user"
    assert state["watchdog"]["sha"] and not list(tmp_path.glob("*.xml")), "временный XML убран"
    creates = [a for a in seen if isinstance(a, list) and a[1] == "/Create"]
    assert len(creates) == 1
    assert watchdog.ensure(tmp_path, exe, state, run=run) == "" and \
        len([a for a in seen if isinstance(a, list) and a[1] == "/Create"]) == 1, "задача на месте — не трогаем"
    assert watchdog.ensure(tmp_path, exe.replace("user", "other"), state, run=run) == ""
    assert len([a for a in seen if isinstance(a, list) and a[1] == "/Create"]) == 2, "другая программа — перерегистрация"


def test_the_watchdog_start_is_quiet_and_respects_stop(tmp_path, monkeypatch):
    """Сторож запускает `run --watchdog` каждые 5 минут: пока цикл идёт — молча выходит; после «sysai-agent stop»
    (и пока установщик работает) — не поднимает; обычный `run` (установщик, помощник обновления, вход) снимает паузу."""
    monkeypatch.setattr(core.paths, "WINDOWS", False)
    (tmp_path / "run.lock").write_text(str(os.getppid()), encoding="utf-8")  # a live loop, not this process
    assert core.run(tmp_path, watchdog=True, cycles=1) == 0
    assert (tmp_path / "run.lock").exists(), "чужой цикл не тронут"
    (tmp_path / "run.lock").unlink()
    assert core.stop(tmp_path) is True and (tmp_path / "paused").exists()
    started = []
    monkeypatch.setattr(core, "_lock", lambda home: started.append(home))
    assert core.run(tmp_path, watchdog=True, cycles=1) == 0 and started == [], "на паузе сторож ничего не запускает"
    assert core.run(tmp_path, cycles=1) == 0 and started == [tmp_path] and not (tmp_path / "paused").exists()


def test_the_loop_registers_its_watchdog_and_survives_when_it_cannot(tmp_path, monkeypatch, caplog):
    monkeypatch.setattr(core.paths, "WINDOWS", True)
    asked = []
    core._keep_alive(tmp_path, lambda home, command, state: asked.append(command) or "")
    assert asked, "цикл ставит сторожа при каждом запуске (ensure сам решает, нужно ли)"

    def broken(*a):
        raise RuntimeError("Отказано в доступе")
    core._keep_alive(tmp_path, broken)  # never raises: the loop works without the watchdog
    core._keep_alive(tmp_path, lambda *a: "ERROR: Access is denied.")
    assert "Сторож синхронизатора не поставлен" in caplog.text
