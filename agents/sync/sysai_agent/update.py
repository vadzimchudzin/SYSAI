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
import time
from pathlib import Path

from . import __version__, fsutil, paths

RETRY = 6 * 3600
SCRIPT = "update.ps1"
FOLDER = "updates"
DETACHED = 0x00000008 | 0x00000200 | 0x08000000  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW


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


def _ps(text) -> str:
    return "'" + str(text).replace("'", "''") + "'"


def script(home: Path, wheel: Path, version: str, pid: int) -> str:
    """The helper in PowerShell 5.1: wait for the loop, install the checked wheel, start the loop again."""
    home = Path(home)
    return f"""$ErrorActionPreference = 'Continue'
$ProgressPreference = 'SilentlyContinue'
$log = {_ps(home / 'logs' / 'update.log')}
function Log([string]$t) {{ Add-Content -Path $log -Value ((Get-Date -Format 's') + ' ' + $t) -Encoding UTF8 }}
Log {_ps(f'обновление синхронизатора {__version__} -> {version}')}
try {{ Wait-Process -Id {int(pid)} -Timeout 120 -ErrorAction SilentlyContinue }} catch {{}}
# Hermes keeps the hub tools (sysai-agent mcp ...) and hooks running: they hold the files uv replaces. The installer
# stops them the same way; Hermes is restarted by the new version (restart_pending), which starts them again.
function Stop-Held {{
  & taskkill /F /T /IM sysai-agent.exe *> $null
  & taskkill /F /T /IM sysai-agentw.exe *> $null
  Start-Sleep -Seconds 2
}}
$env:Path = @([Environment]::GetEnvironmentVariable('Path', 'Machine'), [Environment]::GetEnvironmentVariable('Path', 'User'),
              (Join-Path $env:USERPROFILE '.local\\bin')) -join ';'
$uv = (Get-Command uv -ErrorAction SilentlyContinue).Source
if (-not $uv) {{ Log 'нет uv: обновление отложено' }}
else {{
  $ok = $false
  for ($i = 0; ($i -lt 3) -and (-not $ok); $i++) {{
    if ($i -gt 0) {{ Stop-Held }}
    & $uv tool install --force --python 3.12 {_ps(wheel)} *>> $log
    $ok = ($LASTEXITCODE -eq 0)
    if (-not $ok) {{ Start-Sleep -Seconds 20 }}
  }}
  if ($ok) {{ Log {_ps('установлен ' + version)} }}
  else {{ Log 'не установился (файлы заняты другой программой?) - повторю позже, работает прежняя версия' }}
}}
$runner = Get-Command 'sysai-agentw' -ErrorAction SilentlyContinue
if (-not $runner) {{ $runner = Get-Command 'sysai-agent' -ErrorAction SilentlyContinue }}
if ($runner) {{ Start-Process -FilePath $runner.Source -ArgumentList 'run' -WindowStyle Hidden; Log 'синхронизатор запущен' }}
"""


def start(home: Path, wheel: Path, version: str, state: dict, popen=None, build: str = "") -> bool:
    """Hands the checked wheel to the helper; True — the loop must leave now (the helper waits for it)."""
    popen = popen or subprocess.Popen
    if not paths.WINDOWS:
        return False  # elsewhere the synchronizer is updated by whoever installed it
    home = Path(home)
    (home / "logs").mkdir(parents=True, exist_ok=True)
    path = home / SCRIPT
    fsutil.atomic_write(path, "\ufeff" + script(home, wheel, version, os.getpid()))  # BOM: PowerShell 5.1 reads UTF-8
    state.update(update_to=key_of({"version": version, "build": build}), update_at=time.time())  # not again before RETRY
    state.pop("update_force", None)  # «обновить сейчас» is spent: the next try is the usual one
    state["restart_pending"] = True  # the helper stops the hub tools Hermes runs: the new version restarts Hermes
    fsutil.write_json(home / "state.json", state)
    try:
        popen(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden", "-File", str(path)],
              creationflags=DETACHED, close_fds=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
              stderr=subprocess.DEVNULL, cwd=str(home))
    except OSError:
        return False
    return True
