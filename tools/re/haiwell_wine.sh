#!/bin/bash
# Stand for reverse engineering Haiwell Happy under wine (Debian/Ubuntu, root).
# Usage:
#   tools/re/haiwell_wine.sh setup  "<path to HaiwellHappy ... Setup.exe>"
#   tools/re/haiwell_wine.sh grab        # in a separate shell: keeps copies of the temp section files
#   tools/re/haiwell_wine.sh patch       # stand only: SendKeys calls -> no-ops (wine raises run-time error 70 on them)
#   tools/re/haiwell_wine.sh run         # starts Happy on DISPLAY=:99 (start Xvfb :99 first)
# UI under wine: xdotool keys do not reach Happy's text boxes; drive them with tools/re/haiwell_wctl.py
# (Windows python in the prefix: wine python.exe haiwell_wctl.py tops | kids "<title>" | settext <hwnd> <text> | btn ...).
# See docs/opo/HAIWELL_GPC_FORMAT.md.
set -euo pipefail
export WINEPREFIX=${WINEPREFIX:-/root/.wine32} WINEARCH=win32 DISPLAY=${DISPLAY:-:99} XDG_RUNTIME_DIR=${XDG_RUNTIME_DIR:-/tmp}
APP="$WINEPREFIX/drive_c/Haiwell/HaiwellHappy"
case "${1:-}" in
setup)
  dpkg --add-architecture i386
  apt-get update -qq
  DEBIAN_FRONTEND=noninteractive apt-get install -y -qq wine wine32:i386 xvfb xdotool imagemagick cabextract inotify-tools python3-pip
  pip install -q sfextract
  [ -x /usr/local/bin/winetricks ] || { curl -sSL -o /usr/local/bin/winetricks https://raw.githubusercontent.com/Winetricks/winetricks/master/src/winetricks; chmod +x /usr/local/bin/winetricks; }
  WINEDEBUG=-all wineboot -i
  if ! WINEDEBUG=-all winetricks -q mfc42; then
    # winetricks fails here (code 43); the same DLLs straight from Microsoft's VC6 redistributable
    # (the redistributable winetricks has just downloaded; it only fails to run it under this wine)
    V=$(mktemp -d); R=$(find "$HOME/.cache/winetricks/vcrun6" -iname 'VC6RedistSetup*.exe' 2>/dev/null | head -1)
    if [ -n "$R" ]; then cp "$R" "$V/r.exe"; else curl -fsSL -o "$V/r.exe" https://download.microsoft.com/download/vc60pro/update/1/w9xnt4/en-us/vc6redistsetup_enu.exe || true; fi
    (cd "$V" && cabextract -q r.exe && cabextract -q vcredist.exe) || true
    for d in mfc42.dll mfc42u.dll msvcp60.dll oleaut32.dll olepro32.dll; do
      f=$(find "$V" -iname "$d" | head -1); if [ -n "$f" ]; then cp -f "$f" "$WINEPREFIX/drive_c/windows/system32/$d"; echo "copied $d"; fi
    done
    [ -f "$WINEPREFIX/drive_c/windows/system32/mfc42u.dll" ] || { echo "mfc42u.dll not found"; exit 1; }
  fi
  X=$(mktemp -d)
  # Setup Factory 7: this build has no 1-byte shift before the first file; sfextract 2.x assumes one.
  python3 - <<'PY'
import sfextract, pathlib
p = pathlib.Path(sfextract.__file__).with_name("setupfactory7.py"); s = p.read_text()
old = '        self.overlay.seek(1, os.SEEK_CUR)\n        self.files.append(ReadSpecialFile'
new = ('        pos=self.overlay.tell(); sz=struct.unpack("I", self.overlay.read(4))[0]; self.overlay.seek(pos)\n'
       '        if sz > 0x4000000: self.overlay.seek(1, os.SEEK_CUR)\n        self.files.append(ReadSpecialFile')
if old in s: p.write_text(s.replace(old, new))
PY
  sfextract "$2" -o "$X"
  SYS="$WINEPREFIX/drive_c/windows/system32"
  mkdir -p "$APP"; cp -r "$X/%AppFolder%/." "$APP/"
  for f in "$X/%SystemFolder%"/*; do
    case "$(basename "$f")" in ADVAPI32.dll|GDI32.dll|KERNEL32.dll|USER32.dll|OLEAUT32.dll|RPCRT4.dll|Secur32.dll|comctl32.dll|comdlg32.dll|hh.exe) ;;
      *) cp -n "$f" "$SYS/" ;; esac
  done
  cd "$SYS"
  for o in MSVBVM60.DLL MSCOMCTL.OCX MSCOMM32.OCX MSWINSCK.OCX MSuiteCtrl.ocx MsBars.ocx MsPGrid.ocx MsPane.ocx MsReportCon.ocx UniSuiteFree.ocx WinXPOCX.ocx twsubWin.dll; do
    WINEDEBUG=-all wine regsvr32 /s "$o" && echo "registered $o"
  done ;;
grab)
  O="$WINEPREFIX/grab"; mkdir -p "$O"
  inotifywait -m -q -e create --format '%f' "$APP" | while read -r f; do
    n=$(date +%s%N); ln "$APP/$f" "$O/$n-$f" 2>/dev/null && echo "grab $n-$f"; done ;;
patch)
  # every rtcSendKeys call is `ff 15 1c 11 40 00` (call [IAT 0x40111c], stdcall, 2 args) -> `add esp,8; nop x3`
  [ -f "$APP/HaiwellHappy.exe.orig" ] || cp "$APP/HaiwellHappy.exe" "$APP/HaiwellHappy.exe.orig"
  python3 - "$APP/HaiwellHappy.exe.orig" "$APP/HaiwellHappy.exe" <<'PY'
import sys
src, dst = sys.argv[1:3]
data = open(src, "rb").read()
old, new = bytes.fromhex("ff151c114000"), bytes.fromhex("83c408909090")
n = data.count(old)
if n != 25:
    sys.exit(f"expected 25 SendKeys calls in V2.2.13, found {n}: another build, check the IAT slot first")
open(dst, "wb").write(data.replace(old, new))
print(f"patched {n} SendKeys calls")
PY
  ;;
run)
  cd "$APP"; exec env WINEDEBUG=${WINEDEBUG:--all} wine HaiwellHappy.exe ;;
*) sed -n '2,11p' "$0"; exit 1 ;;
esac
