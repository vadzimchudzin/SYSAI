"""Drive Haiwell Happy V2.2.13 on the wine stand (DISPLAY=:99, 1600x1000; tools/re/haiwell_wine.sh run).

    .venv/bin/python tools/re/haiwell_gui.py try 'C:\\stand\\stand.gpc'            # OPEN | DAMAGED
    .venv/bin/python tools/re/haiwell_gui.py open 'C:\\stand\\stand.gpc' [shot.png]
    .venv/bin/python tools/re/haiwell_gui.py block <y of the tree item> [shot.png]   # double click a block
    .venv/bin/python tools/re/haiwell_gui.py saveas 'C:\\stand\\resaved.gpc' [shot.png]
    .venv/bin/python tools/re/haiwell_gui.py close | ok | shot <name.png> | down <n> [shot.png]

Coordinates are of the main window at 0,0 sized 1600x1000 (xdotool windowmove/windowsize). Shots go to .tmp/.
"""
import os
import pathlib
import subprocess
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parents[2]
ENV = {**os.environ, "DISPLAY": ":99", "WINEPREFIX": os.environ.get("WINEPREFIX", "/root/.wine32"),
       "WINEARCH": "win32", "WINEDEBUG": "-all"}


def xdo(*args):
    subprocess.run(["xdotool", *map(str, args)], env=ENV, check=False)


def click(x, y, n=1, pause=0.6):
    xdo("mousemove", x, y, "click", "--repeat", n, "--delay", 80, 1)
    time.sleep(pause)


def typed(text):
    xdo("key", "ctrl+a")
    xdo("type", "--delay", 40, text)


def shot(name):
    (ROOT / ".tmp").mkdir(exist_ok=True)
    subprocess.run(["import", "-window", "root", str(ROOT / ".tmp" / name)], env=ENV)


def focus():
    found = subprocess.run(["xdotool", "search", "--onlyvisible", "--name", "HaiwellHappy V2"], env=ENV,
                           capture_output=True, text=True).stdout.split()
    if found:
        xdo("windowfocus", found[0])   # no window manager: no activate; keys go to the focused window
        time.sleep(0.3)


def windows() -> list:
    ids = subprocess.run(["xdotool", "search", "--onlyvisible", "--name", "."], env=ENV, capture_output=True,
                         text=True).stdout.split()
    out = []
    for w in ids:
        name = subprocess.run(["xdotool", "getwindowname", w], env=ENV, capture_output=True, text=True).stdout.strip()
        geo = subprocess.run(["xdotool", "getwindowgeometry", w], env=ENV, capture_output=True, text=True).stdout
        out.append((w, name, geo.split("Geometry:")[-1].strip()))
    return out


def try_open(path: str) -> str:
    """Opens a project with Ctrl+O: OPEN (its path is in the title), DAMAGED (Happy's message), or what is seen."""
    xdo("key", "ctrl+o")
    for _ in range(20):   # the dialog gets the keys: focus it by its name
        time.sleep(0.25)
        dlg = subprocess.run(["xdotool", "search", "--onlyvisible", "--name", "^Open$"], env=ENV,
                             capture_output=True, text=True).stdout.split()
        if dlg:
            xdo("windowfocus", dlg[-1])
            break
    time.sleep(0.5)
    xdo("type", "--delay", 30, path)
    xdo("key", "Return")
    for _ in range(20):
        time.sleep(0.5)
        seen = windows()
        if any(n == "HaiwellHappy" and g != "1x1" for _w, n, g in seen):
            xdo("key", "Return")
            time.sleep(0.5)
            return "DAMAGED"
        if any(path.lower() in n.lower() for _w, n, _g in seen):
            return "OPEN"
    return "? " + repr(seen)


HAPPY = pathlib.Path(os.environ.get("WINEPREFIX", "/root/.wine32")) / "drive_c" / "Haiwell" / "HaiwellHappy"


def restart():
    """A fresh Happy: with a project open Ctrl+O does nothing and the menus are out of reach on this stand."""
    subprocess.run(["wineserver", "-k"], env={**ENV, "WINEPREFIX": os.environ.get("WINEPREFIX", "/root/.wine32")})
    time.sleep(1)
    subprocess.Popen(["wine", "HaiwellHappy.exe"], cwd=HAPPY, env=ENV, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL)
    for _ in range(60):
        time.sleep(0.5)
        found = subprocess.run(["xdotool", "search", "--onlyvisible", "--name", "HaiwellHappy V2"], env=ENV,
                               capture_output=True, text=True).stdout.split()
        if found:
            xdo("windowsize", found[0], 1600, 1000)
            xdo("windowfocus", found[0])
            time.sleep(1)
            return
    raise SystemExit("Happy did not start")


def try_fresh(path: str) -> str:
    restart()
    return try_open(path)


def main():
    cmd, args = sys.argv[1], sys.argv[2:]
    if cmd == "try-fresh":
        for path in args:
            print(f"{path}: {try_fresh(path)}", flush=True)
        return
    focus()
    if cmd == "try":
        print(try_open(args[0]))
        return
    out = None
    if cmd == "open":
        print(try_open(args[0]))
        out = args[1] if len(args) > 1 else None
    elif cmd == "block":
        click(126, int(args[0]), n=2, pause=3)
        out = args[1] if len(args) > 1 else None
    elif cmd == "saveas":
        click(25, 12)
        click(80, 165, pause=2)
        click(200, 192)
        typed(args[0])
        xdo("key", "Return")
        time.sleep(3)
        out = args[1] if len(args) > 1 else None
    elif cmd == "close":
        click(25, 12)
        click(73, 121, pause=2)
    elif cmd == "ok":
        xdo("key", "Return")
        time.sleep(1)
    elif cmd == "down":
        for _ in range(int(args[0])):
            click(1590, 929, pause=0.05)
        time.sleep(1)
        out = args[1] if len(args) > 1 else None
    elif cmd == "shot":
        out = args[0]
    if out:
        shot(out)
        print(ROOT / ".tmp" / out)


if __name__ == "__main__":
    main()
