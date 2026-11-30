"""A new EasyBuilder Pro project for a panel model, with no sample from the company.

EasyBuilder itself makes File → New from its own templates: `<EasyBuilder Pro>/project/template_<WxH>.cmtp` for the
cMT families and `template_<WxH>.emtp` / `template_iP_<WxH>.emtp` for the MT8000 ones (iE, iP, XE, eMT, mTV).
A template is a whole project of one resolution: the system windows 0-9, keypads, the start window 10. What makes it
a project of one model is the model number in the header of the project — the number EasyBuilder gives the model
in its list (`ebpro_id` in the catalog of panels): on all 49 templates of EasyBuilder Pro 6.10.02 it stands right
after the bytes 02 00 FA 01 00 00 near the start of the project, and the templates of one resolution differ in
nothing else there.

So: model → catalog (number, family, resolution) → the template of that resolution and family → the number of the
model written into the header → ebpedit.new_project (working windows go, the start window is emptied).

What this does not do: add a device (OPC UA server of the controller, Modbus) and its tag table. A template has no
device; add one in EasyBuilder (System parameters → Device list → New, one tag) or start from a company base that
has it (cmtp_new base=…). Whether EasyBuilder opens the result without remarks is checked only in EasyBuilder.
"""
import json
import os
import re
import struct

from ebpcmtp import Project

HERE = os.path.dirname(os.path.abspath(__file__))
MARK = bytes.fromhex('0200fa010000')    # the model number follows it (u32, little endian)
HEAD = 1024                              # the mark is in the first few hundred bytes of the project
CMTP_SERIES = ('cMT',)                   # cMT Series, cMT X Series - Advanced / Standard / Basic → .cmtp
INSTALLED = (r'C:\Program Files (x86)\Weintek\EasyBuilder Pro\project',
             r'C:\Program Files\Weintek\EasyBuilder Pro\project')


def _norm(s) -> str:
    return re.sub(r'[\s_\-()"]+', '', str(s or '')).upper()


def models() -> list:
    with open(os.path.join(HERE, 'panels.json'), encoding='utf-8') as f:
        return json.load(f)['models']


def find_model(text: str):
    """The model by its name or an alias, as written in a document («cMT3072XH2», «MT8071iE 7"»); None if unknown."""
    q = _norm(text)
    rows = models()
    for m in rows:
        if any(_norm(n) == q for n in [m['name']] + list(m.get('aliases') or [])):
            return m
    inside = [(len(_norm(n)), m) for m in rows for n in [m['name']] + list(m.get('aliases') or [])
              if len(_norm(n)) >= 6 and _norm(n) in q]
    # the longest name wins: «cMT3072XH» holds «cMT3072» too
    return max(inside, key=lambda x: x[0])[1] if inside else None


def extension(model: dict) -> str:
    return '.cmtp' if str(model.get('series') or '').startswith(CMTP_SERIES) else '.emtp'


def model_at(pay: bytes):
    """Offset of the model number in the project header, None when the header has no such place."""
    i = pay.find(MARK, 0, HEAD)
    if i == -1 or pay[i + len(MARK) + 1:i + len(MARK) + 4] != b'\x00\x00\x00':
        return None
    return i + len(MARK)


def model_of(p: Project):
    at = model_at(p.payload)
    return None if at is None else struct.unpack_from('<I', p.payload, at)[0]


def set_model(p: Project, number: int) -> int:
    """Write the model number into the header. Returns the number it had."""
    at = model_at(p.payload)
    if at is None:
        raise ValueError('в заголовке проекта не нашлось места номера модели — это не шаблон EasyBuilder Pro 6.x')
    old = struct.unpack_from('<I', p.payload, at)[0]
    p._splice([(at, at + 4, struct.pack('<I', int(number)))])
    if model_of(p) != int(number):
        raise ValueError('номер модели не читается обратно')
    return old


def screen(p: Project):
    """(width, height) of the screen: the start window 10 (window 0 of some MT8000 templates is the larger frame)."""
    ws = {w['number']: w for w in p.windows()}
    w = ws.get(10) or ws.get(0) or next(iter(ws.values()), None)
    return None if w is None else (w['width'], w['height'])


def template_dirs(folder=None) -> list:
    """Folders to look in: `folder` (one, or several separated by «;»), SYSAI_EBPRO_TEMPLATES, the installed EasyBuilder.
    The installer of 6.10.02 has two sets: the English one keeps 1024x768 and 800x600 in the old form of 6.00.02, the
    Russian one in 6.07.02 — give both folders and the readable one is taken."""
    out = [d.strip() for d in str(folder).split(';')] if folder else []
    env = os.environ.get('SYSAI_EBPRO_TEMPLATES')
    if env:
        out += [d.strip() for d in env.split(';')]
    out += list(INSTALLED)
    return [d for d in out if d and os.path.isdir(d)]


def _candidates(model: dict) -> list:
    w, h = model['resolution'].lower().split('x')
    ext = extension(model)
    names = [f'template_{w}x{h}{ext}']
    if ext == '.emtp':
        ip, tk = f'template_iP_{w}x{h}.emtp', f'template_TK_{w}x{h}.emtp'
        names = [tk, ip] + names if 'TK' in str(model.get('series')) else \
            [ip] + names + [tk] if 'iP' in str(model.get('series')) else names + [ip, tk]
    return names


def pick_template(model: dict, folder=None) -> dict:
    """{path, project} — the first template of the model's resolution and family that reads (EasyBuilder 6.07 and
    newer: older templates keep the windows in a form this tool does not read), or an error that says what to do."""
    if not model.get('resolution'):
        raise ValueError(f'у модели {model["name"]} в каталоге нет разрешения экрана — шаблон не выбрать; '
                         'возьмите основу (cmtp_new base=…) или уточните модель')
    if model.get('new_project') is False:
        raise ValueError(f'модель {model["name"]} EasyBuilder Pro 6.10 не предлагает для нового проекта')
    dirs = template_dirs(folder)
    if not dirs:
        raise ValueError('не найдена папка шаблонов EasyBuilder Pro (project\\template_*.cmtp): укажите templates — '
                         'папку project в установленном EasyBuilder Pro или распакованную из установщика')
    tried = []
    want = tuple(int(x) for x in model['resolution'].lower().split('x'))
    for d in dirs:
        for name in _candidates(model):
            path = os.path.join(d, name)
            if not os.path.isfile(path):
                continue
            try:
                p = Project.load(path)
                wins = p.windows()
            except Exception as exc:     # a broken or foreign file: say so and try the next one
                tried.append(f'{name}: не читается ({exc})')
                continue
            if not wins or model_at(p.payload) is None:
                tried.append(f'{name}: EasyBuilder {p.version} — старая запись окон, этим инструментом не читается')
                continue
            if screen(p) != want:
                tried.append(f'{name}: экран {screen(p)[0]}x{screen(p)[1]}, а не {model["resolution"]}')
                continue
            return {'path': path, 'project': p, 'tried': tried}
    raise ValueError(f'для {model["name"]} ({model["resolution"]}, {extension(model)}) нет читаемого шаблона в '
                     f'{"; ".join(dirs)}' + (': ' + '; '.join(tried) if tried else '')
                     + '. Откройте шаблон этого разрешения в EasyBuilder Pro, сохраните в 6.10 и дайте его как base')
