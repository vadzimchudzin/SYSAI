"""Read the desktop agent's actual download, not a hand-built XML fixture."""
import io
import json
import shutil
import subprocess
from datetime import datetime
from pathlib import Path

import openpyxl
import pytest


pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="требуется Node.js")


def export_book(items):
    script = "process.stdout.write(require('./lib/tenders').toExcel(JSON.parse(require('fs').readFileSync(0,'utf8')), {total: 9, partial: true}))"
    data = subprocess.check_output(["node", "-e", script], input=json.dumps(items).encode(),
                                   cwd=Path(__file__).resolve().parents[1] / "agents/desktop")
    return openpyxl.load_workbook(io.BytesIO(data))


def test_tender_workbook():
    items = [
        dict(source="icetrade", title="=1+2 <A&B>", customer="Организация " * 24,
             price=dict(amount=45600.50, currency="BYN"), fresh=True, number="00042",
             deadline=dict(iso="2099-12-12T10:00"), url="https://icetrade.by/tenders/all/view/42?a=1&b=2"),
        dict(source="goszakupki", title="Кабель", price=dict(amount=100, currency="EUR")),
        dict(source="icetrade", title="Без цены", deadline=dict(iso="2099-12-12")),
    ]
    book = export_book(items)
    sheet, summary = book["Тендеры"], book["Сводка"]
    assert sheet.freeze_panes == "A2" and sheet.auto_filter.ref == "A1:L4"
    assert sheet["A2"].value == items[0]["title"] and sheet["A2"].data_type == "s"
    assert sheet["E2"].alignment.wrap_text and sheet["E2"].value == items[0]["customer"]
    assert sheet["G2"].value == "00042" and sheet["K2"].hyperlink.target == items[0]["url"]
    assert sheet["B2"].value == datetime(2099, 12, 12, 10) and sheet["B4"].number_format == "dd.mm.yyyy"
    assert sheet["C2"].value == 45600.50 and sheet["C4"].value in ("", None)
    assert list(summary.values)[1:] == [
        ("Тендеры", 3, None), ("Новые", 1, None), ("Без цены", 1, None),
        ("BYN", 1, 45600.50), ("EUR", 1, 100),
        ("До фильтрации", 9, None), ("Неполная выдача", "Да", None),
    ]


def test_tender_highlights_by_currency_and_source():
    items = [
        dict(source="icetrade" if i % 2 == 0 else "goszakupki", fresh=i == 0,
             title="Закупка", price=dict(amount=amount, currency=currency))
        for i, (currency, amount) in enumerate([
            ("BYN", 50), ("BYN", 0), ("BYN", 25), ("BYN", 50), ("BYN", None),
            ("EUR", 800), ("EUR", 900), ("EUR", 800),
            ("USD", 300), ("USD", 300), ("RUB", 20),
        ])
    ]
    book = export_book(items)
    sheet = book["Тендеры"]

    def fill(cell):
        return cell.fill.fgColor.rgb if cell.fill.patternType == "solid" else None

    yellow, red = "FFFFE596", "FFFFAAAA"
    assert [fill(cell) for cell in sheet["C"][1:]] == [
        yellow, red, None, yellow, None, red, yellow, red, None, None, None,
    ]
    assert sheet["C2"].number_format == sheet["C3"].number_format == sheet["C4"].number_format == "#,##0.00"
    assert fill(sheet["F2"]) == "FFD9EAFF" and fill(sheet["F3"]) == "FFE9E3FF"
    assert fill(sheet["I2"]) == "FFCCF2E7" and fill(sheet["I3"]) is None
    assert all(fill(cell) is None for cell in book["Сводка"]["C"][1:])
