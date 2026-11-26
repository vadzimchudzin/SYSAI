"""The watchdog: a task of the Windows Task Scheduler that starts «sysai-agentw run --watchdog» at logon and every five
minutes. The loop is one per computer (run.lock), so a start while it runs leaves at once; when the loop is gone — a
crash, an update whose helper never ran, a process killed by hand or by an antivirus — the next start brings it back
within five minutes, and the computer is on the pulse and the live channel again without anyone touching it.

Before, only the Run key started the loop, once at logon: a loop that left mid-day stayed gone until the next logon
(on SYSAT-16 an update left at 09:58 and nothing came back). The task is per user, without elevation, and has no time
limit (the default of Task Scheduler stops a task after three days). «sysai-agent stop» pauses the watchdog until the
next plain «sysai-agent run» (the installer, the update helper, the logon), so an installer's work is not interrupted."""
import hashlib
import os
import subprocess
import tempfile
import time
from pathlib import Path
from xml.sax.saxutils import escape

from . import fsutil, paths

NAME = "SYSAI Agent"
EVERY = "PT5M"
PAUSED = "paused"
NO_WINDOW = 0x08000000


def user() -> str:
    name = os.environ.get("USERNAME", "").strip()
    domain = os.environ.get("USERDOMAIN", "").strip()
    return f"{domain}\\{name}" if domain and name else name


def xml(command: str, who: str) -> str:
    """The task, as Task Scheduler takes it: logon + every five minutes, one instance, no time limit, not on battery
    rules, hidden; the loop itself decides whether there is anything to do."""
    who_xml = f"<UserId>{escape(who)}</UserId>" if who else ""
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo><Description>SYSAI: синхронизатор агента всегда на связи (поднимает его, если он остановился)</Description></RegistrationInfo>
  <Triggers>
    <LogonTrigger><Enabled>true</Enabled>{who_xml}</LogonTrigger>
    <TimeTrigger>
      <Repetition><Interval>{EVERY}</Interval><StopAtDurationEnd>false</StopAtDurationEnd></Repetition>
      <StartBoundary>2024-01-01T00:00:00</StartBoundary>
      <Enabled>true</Enabled>
    </TimeTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author">{who_xml}<LogonType>InteractiveToken</LogonType><RunLevel>LeastPrivilege</RunLevel></Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowHardTerminate>true</AllowHardTerminate>
    <StartWhenAvailable>true</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>
    <IdleSettings><StopOnIdleEnd>false</StopOnIdleEnd><RestartOnIdle>false</RestartOnIdle></IdleSettings>
    <AllowStartOnDemand>true</AllowStartOnDemand>
    <Enabled>true</Enabled>
    <Hidden>true</Hidden>
    <RunOnlyIfIdle>false</RunOnlyIfIdle>
    <WakeToRun>false</WakeToRun>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <Priority>7</Priority>
  </Settings>
  <Actions Context="Author">
    <Exec><Command>{escape(command)}</Command><Arguments>run --watchdog</Arguments></Exec>
  </Actions>
</Task>
"""


def ensure(home: Path, command: str, state: dict, run=None) -> str:
    """Registers the task (again) when it is missing or names another program; "" — in place, else the reason.
    Never raises: without the watchdog the loop still works, as it always did."""
    if not paths.WINDOWS or not command:
        return ""
    run = run or subprocess.run
    text = xml(command, user())
    sha = hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]
    try:
        there = run(["schtasks", "/Query", "/TN", NAME], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL, creationflags=NO_WINDOW, timeout=30).returncode == 0
    except (OSError, subprocess.SubprocessError):
        there = False
    if there and (state.get("watchdog") or {}).get("sha") == sha:
        return ""
    fd, tmp = tempfile.mkstemp(suffix=".xml", dir=str(home))
    os.close(fd)
    try:
        Path(tmp).write_text(text, encoding="utf-16")
        done = run(["schtasks", "/Create", "/TN", NAME, "/XML", tmp, "/F"], stdin=subprocess.DEVNULL,
                   capture_output=True, creationflags=NO_WINDOW, timeout=60)
        why = "" if done.returncode == 0 else (_text(done.stderr) or _text(done.stdout) or f"код {done.returncode}")
    except (OSError, subprocess.SubprocessError) as exc:
        why = str(exc)
    finally:
        Path(tmp).unlink(missing_ok=True)
    state["watchdog"] = {"sha": "" if why else sha, "at": time.time(), "error": why[:300]}
    fsutil.write_json(Path(home) / "state.json", state)
    return why


def _text(data) -> str:
    if isinstance(data, bytes):
        for enc in ("utf-8", "cp866", "cp1251"):
            try:
                return data.decode(enc).strip()
            except UnicodeDecodeError:
                continue
        return data.decode("utf-8", "replace").strip()
    return str(data or "").strip()


def pause(home: Path) -> None:
    """«sysai-agent stop»: the watchdog does not bring the loop back until a plain «run» (installer, update, logon)."""
    Path(home).mkdir(parents=True, exist_ok=True)
    (Path(home) / PAUSED).write_text("paused", encoding="utf-8")


def paused(home: Path) -> bool:
    return (Path(home) / PAUSED).exists()


def resume(home: Path) -> None:
    (Path(home) / PAUSED).unlink(missing_ok=True)
