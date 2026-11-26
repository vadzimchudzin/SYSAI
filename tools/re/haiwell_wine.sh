#!/bin/bash
# Stand for reverse engineering Haiwell Happy under wine (Debian/Ubuntu, root).
# Usage:
#   tools/re/haiwell_wine.sh setup  "<path to HaiwellHappy ... Setup.exe>"
#   tools/re/haiwell_wine.sh grab        # in a separate shell: keeps copies of the temp section files
#   tools/re/haiwell_wine.sh run         # starts Happy on DISPLAY=:99 (start Xvfb :99 first)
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
  WINEDEBUG=-all winetricks -q mfc42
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
run)
  cd "$APP"; exec env WINEDEBUG=${WINEDEBUG:--all} wine HaiwellHappy.exe ;;
*) sed -n '2,7p' "$0"; exit 1 ;;
esac
