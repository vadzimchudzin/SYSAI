"""The loop «compiler error → fix the ST → compile again», on the agent's side.

Machine Expert gives a message with the object, the line and the code (`collect_messages` in me_job.py); `mesrc.place`
puts it on the file and the line of the folder. Here the message gets what the agent needs to fix it at once:

    excerpt(...)   the line of the file the message points at, with one line around it;
    hint(...)      what the message usually means in the ST the agent writes, and what to change;
    track(...)     the round of the loop for this folder: how many builds, whether the errors went down, whether the
                   last fix changed nothing — the agent stops and asks the engineer instead of going round forever.
                   Only a build with the verdict `clean` ends the loop; an `unconfirmed` one is not a round at all.

The round is kept next to the ST files in `.sysai-build.json` (the folder reader takes only `.st` and project.json)."""
import hashlib
import json
import os
import re
from typing import Optional

STATE = '.sysai-build.json'
MAX_ROUNDS = 6            # builds with errors in a row; after that the engineer looks

# (code, pattern of the text in English / Russian / German) → what to do. The codes are CODESYS V3 (Machine Expert 2.x).
HINTS = (
    (('C0046',), r"not defined|не определ|nicht definiert",
     'имя не объявлено: проверь написание (регистр не важен, подчёркивания важны), объяви переменную в VAR или в GVL, '
     'для блока — экземпляр в VAR (Noria_1: Noria;); имя из библиотеки — подключи библиотеку в шаблоне (plc_libraries)'),
    (('C0077',), r"unknown type|неизвестный тип|unbekannter typ",
     'неизвестный тип: файл TYPE/FUNCTION_BLOCK с этим именем должен быть в папке, или тип из библиотеки шаблона'),
    (('C0032',), r"cannot convert|не удается преобразовать|невозможно преобразовать|kann.*nicht.*konvertiert",
     'типы не сходятся: явное преобразование INT_TO_REAL / REAL_TO_INT / BOOL_TO_INT…, или тип переменной в VAR'),
    (('C0018',), r"not a valid assignment target|недопустимая цель присваивания|kein zulässiges zuweisungsziel",
     'сюда нельзя присвоить: константа, вход блока снаружи (VAR_INPUT пишется при вызове) или выражение слева от :='),
    (('C0035', 'C0036'), r"program name, function or function block instance expected|ожидается.*(программ|функци)",
     'вызывается то, что не вызывается: у переменной нет типа блока, или скобки после обычной переменной'),
    (('C0040', 'C0041'), r"function block .* has no input|has no output|не имеет (входа|выхода)|hat keinen (eingang|ausgang)",
     'у блока нет такого входа или выхода: сверь имена с VAR_INPUT / VAR_OUTPUT его файла'),
    (('C0006', 'C0004', 'C0007'), r"expected|ожидается|erwartet",
     'синтаксис: не хватает «;», END_IF / END_CASE / END_FOR / END_WHILE, THEN / DO / OF, или скобки не закрыты'),
    (('C0034', 'C0045'), r"duplicate|повторн|doppelt|already defined|уже определ",
     'имя объявлено дважды: в VAR и в GVL, в двух GVL, или два файла объявляют один объект'),
    (('C0010',), r"too many|слишком много|zu viele",
     'лишние параметры в вызове: сверь с объявлением функции или блока'),
    (('C0141', 'C0142'), r"not enough|too few|не хватает|недостаточно|zu wenige",
     'не хватает параметров в вызове функции: у функции все входы обязательны'),
    (('C0185',), r"recursive|рекурс|rekursiv",
     'блок или функция вызывает сами себя (прямо или по кругу) — так нельзя в ПЛК'),
    (('C0061',), r"case|выбор",
     'в CASE метки повторяются или не того типа, что выражение'),
)


def hint(message: dict) -> str:
    code = str(message.get('code') or '').upper()
    text = str(message.get('text') or '').lower()
    for codes, pattern, said in HINTS:
        if code in codes:
            return said
    for codes, pattern, said in HINTS:
        if re.search(pattern, text):
            return said
    return ''


def excerpt(src_dir: str, file: str, line: int, around: int = 1) -> list:
    """['  6 | Noria_1(run := Start_1);', '> 7 | step := @@nope;', ...] — empty when the file or line is not there."""
    if not (src_dir and file and line):
        return []
    path = os.path.join(src_dir, file)
    try:
        with open(path, encoding='utf-8-sig') as f:
            lines = f.read().replace('\r\n', '\n').split('\n')
    except OSError:
        return []
    if not 1 <= line <= len(lines):
        return []
    lo, hi = max(1, line - around), min(len(lines), line + around)
    width = len(str(hi))
    return [f"{'>' if n == line else ' '} {str(n).rjust(width)} | {lines[n - 1].rstrip()[:160]}" for n in range(lo, hi + 1)]


def _signature(build: dict) -> str:
    rows = sorted(f"{m.get('object', '')}|{m.get('code', '')}|{m.get('text', '')}" for m in build.get('errors') or [])
    return hashlib.sha256('\n'.join(rows).encode('utf-8')).hexdigest()[:16]


def track(src_dir: str, build: dict) -> Optional[dict]:
    """{'round', 'before', 'now', 'same', 'stop'}: the round of the loop for the folder. A clean build ends the loop.

    None for a build that has no errors and is not `clean` (the verdict `unconfirmed`, or no verdict): nobody saw it
    end, so it neither ends the loop nor counts as a round, and the file of the count stays as it was. Before, such a
    build wiped the count, and the limit of MAX_ROUNDS started over after every build that was cut off."""
    now = len(build.get('errors') or [])
    if not now and build.get('verdict') != 'clean':
        return None
    path = os.path.join(src_dir, STATE) if src_dir else ''
    old = {}
    if path and os.path.isfile(path):
        try:
            with open(path, encoding='utf-8') as f:
                old = json.load(f)
        except (OSError, ValueError):
            old = {}
    if not isinstance(old, dict):
        old = {}
    sig = _signature(build)
    before = old.get('errors')
    rnd = (int(old.get('round') or 0) + 1) if before else 1
    same = bool(before) and now > 0 and old.get('signature') == sig
    out = {'round': rnd, 'before': before, 'now': now, 'same': same, 'stop': now > 0 and (same or rnd >= MAX_ROUNDS)}
    if path:
        try:
            if now:
                with open(path, 'w', encoding='utf-8') as f:
                    json.dump({'round': rnd, 'errors': now, 'signature': sig, 'history': (old.get('history') or [])[-20:] + [now]}, f)
            elif os.path.isfile(path):
                os.remove(path)
        except OSError:
            pass
    return out


def advice(loop: dict) -> str:
    """The last line for the agent: go on, or stop and ask the engineer."""
    if not loop['now']:
        return ''
    if loop['same']:
        return ('Те же ошибки, что и в прошлый раз: последняя правка ничего не изменила. Не повторяй её — покажи '
                'инженеру файл и строку (me_open) и спроси, как он хочет.')
    if loop['stop']:
        return (f"Круг {loop['round']}: ошибки остаются уже {loop['round']} компиляций подряд. Остановись и покажи "
                'инженеру список (me_open) — дальше правки вслепую вредят.')
    went = f", было {loop['before']}" if loop['before'] else ''
    return f"Круг {loop['round']} из {MAX_ROUNDS}: ошибок {loop['now']}{went}. Исправь файлы .st по списку и вызови me_update."
