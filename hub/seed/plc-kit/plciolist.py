"""IO list: the signals of the generated program on the channels of the modules, as an Excel table for the engineer."""
import os

HEAD = ['№', 'Модуль', 'Канал', 'Переменная', 'Сигнал', 'Направление', 'Тип', 'Механизм', 'Описание']
DIR = {'in': 'Вход', 'out': 'Выход'}


def rows(io_map: list) -> list:
    out = []
    for i, r in enumerate(sorted(io_map, key=lambda r: (str(r['device']), str(r['channel']))), 1):
        out.append([i, r['device'], r['channel'], r['variable'], r.get('signal', ''), DIR.get(r.get('direction'), ''),
                    r.get('type', ''), r.get('mechanism', ''), r.get('title', '')])
    return out


def write(io_map: list, out_file: str) -> int:
    """Write the table; -> the number of signals. Plain CSV when the name ends in .csv, otherwise .xlsx."""
    data = rows(io_map)
    os.makedirs(os.path.dirname(os.path.abspath(out_file)), exist_ok=True)
    if out_file.lower().endswith('.csv'):
        import csv
        with open(out_file, 'w', encoding='utf-8-sig', newline='') as f:
            csv.writer(f, delimiter=';').writerows([HEAD] + data)
        return len(data)
    from openpyxl import Workbook
    from openpyxl.styles import Font
    wb = Workbook()
    ws = wb.active
    ws.title = 'IO'
    ws.append(HEAD)
    for c in ws[1]:
        c.font = Font(bold=True)
    for r in data:
        ws.append(r)
    for col, w in zip('ABCDEFGHI', (5, 14, 10, 22, 22, 11, 7, 14, 40)):
        ws.column_dimensions[col].width = w
    ws.freeze_panes = 'A2'
    wb.save(out_file)
    return len(data)
