#!/bin/bash
# The Haiwell .gpc corpus for the format work (docs/opo/HAIWELL_GPC_FORMAT.md), rebuilt from scratch in one command:
#   tools/re/haiwell_corpus.sh [drive folder URL]
# - the examples of the Happy V2.2.13 help (HaiwellHappy_*.chm -> program/*.gpc, five languages);
# - the object projects from DATA.rar of the OPO drive (ЕФБШ-600.01 Благовещенск, ЕФБШ-648.03 ВНИИ СОИ).
# Result: .cache/haiwell/corpus/*.gpc (not in git: the object projects are the customer's), the unpacked installer in
# .cache/haiwell/happy (tools/re/haiwell_wine.sh setup takes the Setup.exe from .cache/haiwell/drive).
# Tests find the corpus there (or by SYSAI_HAIWELL_CORPUS).
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/../.." && pwd)
C="$ROOT/.cache/haiwell"
URL=${1:-https://drive.google.com/drive/folders/1LukFirAjTV1mmuROcweCDfHnUza-KNdI}
PY="$ROOT/.venv/bin/python"; [ -x "$PY" ] || PY=python3
mkdir -p "$C/bin" "$C/drive" "$C/corpus"

if [ ! -x "$C/bin/7zz" ]; then  # 7-Zip with RAR5 (Debian's p7zip has no rar)
  curl -fsSL https://github.com/ip7z/7zip/releases/download/24.09/7z2409-linux-x64.tar.xz | tar xJ -C "$C/bin" 7zz
fi
"$PY" -m pip install -q --disable-pip-version-check gdown sfextract 2>&1 | grep -v -i "warning\|notice" || true

if ! ls "$C/drive"/*/*Setup*.exe "$C/drive"/*Setup*.exe >/dev/null 2>&1; then
  (cd "$C/drive" && "$PY" -m gdown --folder -q "$URL") || true
fi
SETUP=$(find "$C/drive" -iname 'HaiwellHappy*Setup*.exe' | head -1)
if [ -z "$SETUP" ]; then  # on the drive the installer is packed: HaiwellHappy V2.2.13.260128 Setup (1).rar
  R=$(find "$C/drive" -iname 'HaiwellHappy*Setup*.rar' | head -1)
  [ -n "$R" ] && "$C/bin/7zz" x -y -bso0 -bsp0 -o"$C/drive/setup" "$R"
  SETUP=$(find "$C/drive" -iname 'HaiwellHappy*Setup*.exe' | head -1)
fi
[ -n "$SETUP" ] || { echo "no HaiwellHappy*Setup*.exe in $C/drive (download the folder by hand)"; exit 1; }

# Setup Factory 7: this build has no 1-byte shift before the first file; sfextract 2.x assumes one.
"$PY" - <<'PY'
import sfextract, pathlib
p = pathlib.Path(sfextract.__file__).with_name("setupfactory7.py"); s = p.read_text()
old = '        self.overlay.seek(1, os.SEEK_CUR)\n        self.files.append(ReadSpecialFile'
new = ('        pos=self.overlay.tell(); sz=struct.unpack("I", self.overlay.read(4))[0]; self.overlay.seek(pos)\n'
       '        if sz > 0x4000000: self.overlay.seek(1, os.SEEK_CUR)\n        self.files.append(ReadSpecialFile')
if old in s:
    p.write_text(s.replace(old, new))
PY
[ -d "$C/happy" ] || "$PY" -m sfextract.main "$SETUP" -o "$C/happy" >/dev/null
mkdir -p "$C/chm"
for chm in $(find "$C/happy" -iname 'HaiwellHappy_*.chm'); do
  "$C/bin/7zz" x -y -bso0 -bsp0 -o"$C/chm/$(basename "$chm" .chm)" "$chm"
done

# help examples: <first 10 hex of sha1>-<name>.gpc, the same file in several languages kept once
"$PY" - "$C" <<'PY'
import hashlib, pathlib, sys
c = pathlib.Path(sys.argv[1]); out = c / "corpus"; n = 0
for f in sorted(c.glob("chm/*/**/*.gpc")):
    data = f.read_bytes(); target = out / f"{hashlib.sha1(data).hexdigest()[:10]}-{f.stem.lower()}.gpc"
    if not target.exists():
        target.write_bytes(data); n += 1
print(f"help examples: {n} new, {len(list(out.glob('*.gpc')))} in the corpus")
PY

# the object projects: every .gpc in the archives of the drive (DATA.rar, the folders of the objects)
mkdir -p "$C/objects"
find "$C/drive" -maxdepth 2 \( -iname '*.rar' -o -iname '*.zip' \) ! -iname 'HaiwellHappy*' -print0 |
  while IFS= read -r -d '' a; do
    "$C/bin/7zz" x -y -bso0 -bsp0 -bse0 -o"$C/objects/$(basename "$a" | sed 's/\.[^.]*$//')" "$a" '*.gpc' '*.gpc.bak' -r || true
  done
"$PY" - "$C" <<'PY'
import hashlib, pathlib, sys
c = pathlib.Path(sys.argv[1]); seen = {f.read_bytes() for f in (c / "corpus").glob("obj-*.gpc")}; n = 0
for f in sorted([*(c / "objects").rglob("*.gpc"), *(c / "objects").rglob("*.gpc.bak")]):
    data = f.read_bytes()
    if data[:9] == b"\xb0\xb0HaiWell" and data not in seen:
        seen.add(data); n += 1
        (c / "corpus" / f"obj-{hashlib.sha1(data).hexdigest()[:6]}-{f.name.removesuffix('.bak').removesuffix('.gpc')}.gpc").write_bytes(data)
print(f"object projects: {n} new")
PY
ls "$C/corpus" | wc -l
