"""The synchronizer updates itself, but only to what SYSAI signed: the signed document carries the version SYSAI
gives out and the sha256 of its wheel (`synchronizer`, app/net/access.py), and the setting «обновлять сами» of the
network. A newer version is downloaded, checked against that sha256 and installed from the checked file by a helper
that outlives the loop: on Windows a running program holds its files, so the loop leaves, the helper waits for it,
installs the wheel with uv (as the installer did) and starts the loop again. The first try stops nothing; when the
files are held — Hermes keeps the hub MCP servers (`sysai-agent mcp …`) running all the time, so in practice they always
are — the helper stops the synchronizer's processes the way the installer does and tries again, and the new version
restarts Hermes (`restart_pending`) so the hub tools come back from the new build. Failed — tried again after RETRY,
the old version keeps working."""
import hashlib
import os
import re
import subprocess
import sys
import time
from pathlib import Path

from . import __version__, fsutil, paths

RETRY = 6 * 3600
SCRIPT = "update_helper.py"
FOLDER = "updates"
DETACHED = 0x00000008 | 0x00000200 | 0x08000000  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW
BREAKAWAY = 0x01000000  # CREATE_BREAKAWAY_FROM_JOB


class UpdateError(Exception):
    pass


def _parts(version: str) -> tuple:
    return tuple(int(x) for x in re.findall(r"\d+", str(version or ""))[:4])


def newer(candidate: str, current: str = __version__) -> bool:
    return bool(_parts(candidate)) and _parts(candidate) > _parts(current)


_local: dict = {}


def local_build() -> str:
    """The build of this copy: sha256 of its own sources, counted exactly as SYSAI counts the one it gives out
    (app/net/installer._key). Two builds of one version number differ here — that is how a computer notices a new
    one even when the version was not bumped."""
    if "build" not in _local:
        root = Path(__file__).resolve().parent
        files = sorted(((p.relative_to(root.parent).as_posix(), p.read_bytes()) for p in root.rglob("*.py")
                        if "__pycache__" not in p.parts), key=lambda kv: kv[0])
        _local["build"] = hashlib.sha256(b"".join(n.encode() + b"\0" + d for n, d in files)).hexdigest()
    return _local["build"]


def key_of(got: dict) -> str:
    """What «уже пробовали» refers to: the version and, when SYSAI names it, the build."""
    build = str((got or {}).get("build") or "")
    return f"{got.get('version', '')}@{build[:12]}" if build else str(got.get("version", ""))


def behind(got: dict) -> bool:
    """Is the offer another build than this one: a newer version, or the same version with other sources."""
    version = str(got.get("version") or "")
    if newer(version):
        return True
    build = str(got.get("build") or "")
    return bool(build) and _parts(version) == _parts(__version__) and build != local_build()


def wheel_name(version: str) -> str:
    return f"sysai_agent-{version}-py3-none-any.whl"


def offer(doc: dict) -> dict:
    """What the signed document offers: {"version", "sha256", "build", "auto_update"} or {}."""
    got = doc.get("synchronizer") if isinstance(doc, dict) else None
    if not isinstance(got, dict) or not re.fullmatch(r"[0-9a-f]{64}", str(got.get("sha256") or "")):
        return {}
    build = str(got.get("build") or "")
    return {"version": str(got.get("version") or ""), "sha256": str(got["sha256"]),
            "build": build if re.fullmatch(r"[0-9a-f]{64}", build) else "",
            "auto_update": bool(got.get("auto_update", True))}


def due(state: dict, now: float | None = None) -> dict:
    """The offer to install now ({} — nothing): automatic updates on (or «обновить сейчас» from SYSAI), another build
    than this one — a newer version or the same version built from other sources — not tried within RETRY."""
    got = state.get("offer") if isinstance(state.get("offer"), dict) else {}
    if not (got.get("auto_update") or state.get("update_force")) or not behind(got):
        return {}
    now = time.time() if now is None else now
    tried = float(state.get("update_at") or 0)
    if state.get("update_to") == key_of(got) and tried and now - tried < RETRY:
        return {}
    return got


def fetch(home: Path, client, got: dict) -> Path:
    """The wheel of the offer, downloaded and checked against the signed sha256; kept in «updates»."""
    name = wheel_name(got["version"])
    data, _ = client.get_bytes(f"/agents/api/sync/{name}")
    if hashlib.sha256(data).hexdigest() != got["sha256"]:
        raise UpdateError(f"обновление {got['version']} не совпало с подписанным SYSAI (sha256): не установлено")
    folder = Path(home) / FOLDER
    folder.mkdir(parents=True, exist_ok=True)
    for old in folder.glob("*.whl"):
        if old.name != name:
            old.unlink(missing_ok=True)
    path = folder / name
    fsutil.atomic_write(path, data)
    return path


HELPER = r'''"""SYSAI: the synchronizer's update helper. Runs on the base Python (not the tool's folder uv replaces), waits
for the loop, installs the checked wheel with uv, starts the loop again. Standard library only."""
import ctypes
import os
import shutil
import subprocess
import sys
import time
import traceback

ARGS = __ARGS__
NO_WINDOW = 0x08000000
DETACHED = 0x00000008 | 0x00000200 | NO_WINDOW
BREAKAWAY = 0x01000000
QUIET = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def log(text):
    with open(ARGS["log"], "a", encoding="utf-8") as out:
        out.write(time.strftime("%Y-%m-%dT%H:%M:%S") + " " + text + "\n")


def wait(pid, seconds):
    try:
        k = ctypes.windll.kernel32
        h = k.OpenProcess(0x00100000, False, int(pid))  # SYNCHRONIZE
        if h:
            k.WaitForSingleObject(h, int(seconds * 1000))
            k.CloseHandle(h)
    except Exception:  # noqa: BLE001
        time.sleep(5)


def path():
    """PATH as a new logon would see it (the installer put uv and sysai-agent there), plus ~/.local/bin."""
    parts = []
    try:
        import winreg
        for root, key in ((winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"),
                          (winreg.HKEY_CURRENT_USER, "Environment")):
            try:
                with winreg.OpenKey(root, key) as k:
                    parts.append(os.path.expandvars(winreg.QueryValueEx(k, "Path")[0]))
            except OSError:
                pass
    except ImportError:
        pass
    parts += [os.path.join(os.path.expanduser("~"), ".local", "bin"), os.environ.get("PATH", "")]
    return os.pathsep.join(p for p in parts if p)


def spawn(args):
    """Out of any job object of the parent when Windows allows it, so nothing takes the new loop down with it."""
    for flags in (DETACHED | BREAKAWAY, DETACHED):
        try:
            subprocess.Popen(args, creationflags=flags, close_fds=True, **QUIET)
            return True
        except OSError:
            continue
    return False


def stop_held():
    """Hermes keeps the hub tools (sysai-agent mcp ...) and hooks running: they hold the files uv replaces. The
    installer stops them the same way; the new version restarts Hermes (restart_pending), which starts them again."""
    for exe in ("sysai-agent.exe", "sysai-agentw.exe"):
        subprocess.run(["taskkill", "/F", "/T", "/IM", exe], creationflags=NO_WINDOW, **QUIET)
    time.sleep(2)


def main():
    log("обновление синхронизатора %s -> %s" % (ARGS["from"], ARGS["to"]))
    wait(ARGS["pid"], 120)
    os.environ["PATH"] = path()
    uv = shutil.which("uv")
    if not uv:
        log("нет uv: обновление отложено")
    else:
        ok = False
        for i in range(3):
            if i:
                stop_held()
            with open(ARGS["log"], "a", encoding="utf-8") as out:
                done = subprocess.run([uv, "tool", "install", "--force", "--python", "3.12", ARGS["wheel"]],
                                      stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
                                      creationflags=NO_WINDOW)
            ok = done.returncode == 0
            if ok:
                break
            time.sleep(20)
        log("установлен " + ARGS["to"] if ok else
            "не установился (файлы заняты другой программой?) - повторю позже, работает прежняя версия")
    runner = shutil.which("sysai-agentw") or shutil.which("sysai-agent")
    if runner and spawn([runner, "run"]):
        log("синхронизатор запущен")
    else:
        log("синхронизатор не запущен отсюда: его поднимет сторож (задача «SYSAI Agent») в течение 5 минут")


try:
    main()
except Exception:  # noqa: BLE001 — whatever happens, the reason is in update.log and the watchdog brings the loop back
    try:
        log("помощник обновления упал: " + traceback.format_exc().replace("\n", " | "))
    except Exception:  # noqa: BLE001
        pass
'''


def script(home: Path, wheel: Path, version: str, pid: int) -> str:
    """The helper in Python: wait for the loop, install the checked wheel, start the loop again. Before it was a
    PowerShell script started with «-ExecutionPolicy Bypass -WindowStyle Hidden»: a policy set by the domain or an
    antivirus stops exactly that, the helper never ran (no update.log at all) and the loop that left for it was gone."""
    args = {"log": str(Path(home) / "logs" / "update.log"), "wheel": str(wheel), "from": __version__, "to": str(version),
            "pid": int(pid)}
    return HELPER.replace("__ARGS__", repr(args))


def interpreter() -> str:
    """The base Python (uv's managed one), not the tool's folder: `uv tool install --force` replaces that folder, and
    a helper running from it would hold the very files it replaces. pythonw — no console."""
    base = Path(getattr(sys, "_base_executable", "") or sys.executable)
    quiet = base.with_name("pythonw.exe")
    return str(quiet if quiet.exists() else base)


def start(home: Path, wheel: Path, version: str, state: dict, popen=None, build: str = "") -> bool:
    """Hands the checked wheel to the helper; True — the loop must leave now (the helper waits for it)."""
    popen = popen or subprocess.Popen
    if not paths.WINDOWS:
        return False  # elsewhere the synchronizer is updated by whoever installed it
    home = Path(home)
    (home / "logs").mkdir(parents=True, exist_ok=True)
    path = home / SCRIPT
    fsutil.atomic_write(path, script(home, wheel, version, os.getpid()))
    state.update(update_to=key_of({"version": version, "build": build}), update_at=time.time())  # not again before RETRY
    state.pop("update_force", None)  # «обновить сейчас» is spent: the next try is the usual one
    state["restart_pending"] = True  # the helper stops the hub tools Hermes runs: the new version restarts Hermes
    fsutil.write_json(home / "state.json", state)
    args = [interpreter(), "-I", "-X", "utf8", str(path)]
    for flags in (DETACHED | BREAKAWAY, DETACHED):  # out of the launcher's job object when Windows allows it
        try:
            popen(args, creationflags=flags, close_fds=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                  stderr=subprocess.DEVNULL, cwd=str(home))
            return True
        except OSError:
            continue
    return False
