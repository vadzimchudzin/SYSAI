"""Stand only: let Haiwell Happy write an empty project for every PLC series / CPU type of its «New project» dialog.

Happy must run on DISPLAY=:99 with a project open (tools/re/haiwell_wine.sh run, then open any .gpc), its main window
at 0,0 as Happy places it. Files go to C:\\gold\\g_<series>_<cpu>.gpc; the CPU of each is read back from S1, the loop
over a combo stops when the CPU repeats. Coordinates are of Happy V2.2.13 under wine 10, 1600x1000 screen.
    python3 tools/re/haiwell_gold.py [first_series] [last_series]
"""
import os
import pathlib
import subprocess
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "hub/seed/haiwell-happy"))
import gpc  # noqa: E402
import gpchw  # noqa: E402

GOLD = pathlib.Path(os.environ.get("WINEPREFIX", "/root/.wine32")) / "drive_c" / "gold"
ENV = {**os.environ, "DISPLAY": ":99"}


def xdo(*args):
    subprocess.run(["xdotool", *map(str, args)], env=ENV, check=True)


def click(x, y, pause=0.6):
    xdo("mousemove", x, y, "click", 1)
    time.sleep(pause)


def keys(*k, pause=0.15):
    for one in k:
        xdo("key", one)
        time.sleep(pause)


def shot(name):
    subprocess.run(["import", "-window", "root", str(ROOT / ".tmp" / name)], env=ENV)


def new_project(series: int, cpu: int):
    click(29, 42)            # File
    click(70, 60, 1.5)       # New project
    click(766, 533, 2.5)     # «start a new project?» Yes
    click(695, 266)          # PLC Series combo
    keys("Home", *(["Down"] * series), "Return")
    time.sleep(0.8)
    click(1035, 266)         # CPU Type combo
    keys("Home", *(["Down"] * cpu), "Return")
    time.sleep(0.8)
    click(982, 757, 3)       # OK
    click(1130, 598, 1.5)    # block name dialog: Cancel


def save_as(path: str):
    click(29, 42)
    click(80, 195, 1.5)      # Save project as
    click(200, 218)
    xdo("type", "--delay", 15, path)
    keys("Return")
    time.sleep(2.5)


def cpu_of(f: pathlib.Path) -> str:
    try:
        mods = gpchw.modules(gpc.load(f).section("hardware"))
        return mods[0]["name"] if mods else "?"
    except Exception as exc:
        return f"! {exc}"


def main():
    GOLD.mkdir(parents=True, exist_ok=True)
    first, last = (int(a) for a in (sys.argv[1:3] + ["0", "20"])[:2])
    seen_series = set()
    for s in range(first, last + 1):
        names = []
        for c in range(0, 40):
            f = GOLD / f"g_{s}_{c}.gpc"
            if not f.exists():
                new_project(s, c)
                save_as(f"C:\\gold\\g_{s}_{c}.gpc")
            name = cpu_of(f) if f.exists() else "not saved"
            print(s, c, name, flush=True)
            if name == "not saved":
                shot(f"gold_fail_{s}_{c}.png")
                return
            if names and name == names[-1]:
                f.unlink()
                break
            names.append(name)
        if tuple(names) in seen_series:
            print("series repeats, done")
            return
        seen_series.add(tuple(names))


main()
