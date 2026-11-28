"""Оригинальные лого программ для окна агента: значки, вынутые из самих программ.

    python tools/re/vendor_logos.py <LogicBuilder.exe> <HaiwellHappy Desktopico.ico> <EasyBuilder Pro.exe> <logo-oni.svg>

- Machine Expert — значок `LogicBuilder.exe` (группа 32512) из папки программы Machine Expert 2.2;
- Haiwell Happy — `Desktopico.ico` из папки Happy V2.2.13 (у программы значок только 32×32);
- EasyBuilder Pro — значок `EasyBuilder Pro.exe` (группа 128) из EasyBuilder Pro 6.10;
- ONI — лого ONI с сайта производителя (установщик ONI Visual Studio на диске ОПО повреждён, значка программы нет).

Пишет `agents/desktop/renderer/img/format-<id>.svg`: имя прежнее (по нему окно, plcformats и Хаб показывают лого), внутри
— исходная картинка без перерисовки. Нужны `icoutils` (wrestool, icotool) и Pillow.
"""
import base64
import io
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
IMG = ROOT / 'agents' / 'desktop' / 'renderer' / 'img'


def icon_png(exe_or_ico: str, group: str | None, want: int) -> bytes:
    from PIL import Image
    with tempfile.TemporaryDirectory() as d:
        ico = Path(d) / 'x.ico'
        if group:
            subprocess.run(['wrestool', '-x', '-t', '14', '-n', group, exe_or_ico, '-o', str(ico)], check=True)
        else:
            ico.write_bytes(Path(exe_or_ico).read_bytes())
        listing = subprocess.run(['icotool', '-l', str(ico)], capture_output=True, text=True).stdout
        best = None
        for line in listing.splitlines():
            m = re.search(r'--index=(\d+) --width=(\d+) --height=\d+ --bit-depth=(\d+)', line)
            if m:
                idx, w, bits = map(int, m.groups())
                key = (bits >= 8, w, bits)          # the largest true-colour image, scaled down below
                if best is None or key > best[0]:
                    best = (key, idx)
        out = Path(d) / 'x.png'
        subprocess.run(['icotool', '-x', '-i', str(best[1]), str(ico), '-o', str(out)], check=True)
        im = Image.open(out).convert('RGBA')
        if im.width > want:
            im = im.resize((want, want), Image.LANCZOS)
        buf = io.BytesIO()
        im.save(buf, 'PNG', optimize=True)
        return buf.getvalue(), im.width


def svg_of_png(png: bytes, size: int, title: str) -> str:
    pixel = ' style="image-rendering:pixelated"' if size <= 32 else ''
    return (f'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
            f'viewBox="0 0 {size} {size}" width="{size}" height="{size}"><title>{title}</title>'
            f'<image width="{size}" height="{size}"{pixel} href="data:image/png;base64,'
            f'{base64.b64encode(png).decode()}"/></svg>\n')


def oni_svg(src: str) -> str:
    s = Path(src).read_text(encoding='utf-8')
    body = re.sub(r'^\s*<svg[^>]*>|</svg>\s*$', '', s.strip())
    # the wordmark is 274×153: centred in a square so it sits like the other logos
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 -60 274 274" width="64" height="64">'
            f'<title>ONI</title>{body}</svg>\n')


def main():
    me, happy, eb, oni = sys.argv[1:5]
    for name, (src, group, want, title) in {
        'me': (me, '32512', 64, 'EcoStruxure Machine Expert'),
        'hawell': (happy, None, 64, 'Haiwell Happy'),
        'easybuilder': (eb, '128', 64, 'EasyBuilder Pro'),
    }.items():
        png, size = icon_png(src, group, want)
        (IMG / f'format-{name}.svg').write_text(svg_of_png(png, size, title), encoding='utf-8')
        print(name, size, len(png))
    (IMG / 'format-oni.svg').write_text(oni_svg(oni), encoding='utf-8')
    print('oni svg')


if __name__ == '__main__':
    main()
