import csv
from decimal import Decimal, localcontext
import io
import json

import pytest

from app.invoice_draft import (ConfirmedDraft, confirm_draft, export_csv, export_json,
                               item_display_label, parse_decimal, validate_draft)


def example():
    return {
        "number": "0007-А", "date": "29.02.2024", "supplier": "ЗАО Тест", "currency": "BYN",
        "subtotal": "−1 234,56", "vat": "(246.91)", "total": "-1,481.47",
        "items": [{"name": " Уголок, оцинкованный ", "unit": "шт.", "country": "Беларусь", "code": "00019",
                   "quantity": "−1,500", "unit_price": "823,04", "subtotal": "−1.234,56", "vat_rate": "20 %",
                   "vat": "-246,91", "total": "-1 481,47"}],
    }


@pytest.mark.parametrize(("raw", "expected"), [
    ("− 1 234,50", "-1234.50"), ("(1'234.50)", "-1234.50"), ("+1.234,50", "1234.50"),
    ("1,234,567", "1234567"), ("1.234.567", "1234567"), ("1,234,567.50", "1234567.50"),
    ("0,125", "0.125"), ("-0,00", "0.00"), (Decimal("1E+2"), "100"),
])
def test_parse_decimal(raw, expected):
    assert format(parse_decimal(raw), "f") == expected


@pytest.mark.parametrize("raw", [True, 0.1, Decimal('sNaN'), Decimal('1E+999999'), Decimal('1E-999999'),
                                  "1e3", "1,2,3", "1.23,45", "1 2", "1'234 567,89", "2 or 3", "(-1)", "+", "１"])
def test_rejects_invalid_ambiguous_or_inexact_numeric_input(raw):
    with pytest.raises(ValueError):
        parse_decimal(raw)


def test_credits_localized_amounts_and_display_only_code():
    source = example()
    with localcontext() as ctx:
        ctx.prec = 3
        draft = validate_draft(source)
    assert not [i for i in draft["issues"] if i["severity"] == "error"]
    assert draft["date"] == "2024-02-29"
    assert draft["total"] == "-1481.47"
    line = draft["items"][0]
    assert line["name"] == source["items"][0]["name"]
    assert line["country"] == "Беларусь"
    assert line["code"] == "00019"
    assert item_display_label(line).endswith(" (00019)")
    assert item_display_label({"name": "Уголок (00019)", "code": "00019"}) == "Уголок (00019)"
    assert line["material_id"] is line["material_status"] is None


def test_arithmetic_and_bad_fields_block_confirmation_even_if_input_claims_approved():
    source = example()
    source.update(total="1.00", date="31.02.2024", status="confirmed", issues=[])
    source["items"][0].update(quantity="-1,6", vat="120.00", total="100")
    problems = {(i["path"], i["code"]) for i in validate_draft(source)["issues"] if i["severity"] == "error"}
    assert {("date", "invalid_date"), ("total", "invoice_total_mismatch"), ("total", "line_sum_mismatch"),
            ("items[0].vat", "line_vat_mismatch"), ("items[0].total", "line_total_mismatch"),
            ("items[0].subtotal", "line_subtotal_mismatch")} <= problems
    with pytest.raises(ValueError, match="blocking"):
        confirm_draft(source, confirmed=True)


def test_missing_unreadable_and_material_status_do_not_invent_values():
    source = example()
    source["items"][0].update(country="[неразборчиво]", material_status="needs_confirmation")
    source.pop("vat")
    draft = validate_draft(source)
    assert draft["vat"] is draft["items"][0]["country"] is None
    assert draft["items"][0]["material_status"] == "needs_confirmation"
    assert {("vat", "missing"), ("items[0].country", "unreadable")} <= {(i["path"], i["code"]) for i in draft["issues"]}
    confirmed = confirm_draft(source, confirmed=True)
    csv_row = next(csv.DictReader(io.StringIO(export_csv(confirmed))))
    assert json.loads(csv_row["issues"]) == draft["issues"]
    assert csv_row["vat"] == csv_row["item_country"] == csv_row["item_material_id"] == ""
    source["items"][0]["quantity"] = "[unreadable]"
    with pytest.raises(ValueError, match="blocking"):
        confirm_draft(source, confirmed=True)


def test_draft_needs_valid_data_and_explicit_confirmation_and_exports_immutable_snapshot():
    source = example()
    source.update(confirmed=True)
    for action in (export_json, export_csv):
        with pytest.raises(TypeError):
            action(validate_draft(source))
    with pytest.raises(TypeError):
        ConfirmedDraft()
    for truthy in (False, "true", 1):
        with pytest.raises(ValueError, match="explicit"):
            confirm_draft(source, confirmed=truthy)
    confirmed = confirm_draft(source, confirmed=True)
    content = export_json(confirmed)
    reordered = dict(reversed(list(source.items())))
    assert content == export_json(confirm_draft(reordered, confirmed=True))
    source["items"][0]["name"] = "Changed after confirmation"
    assert content == export_json(confirmed)
    assert json.loads(content)["items"][0]["name"] == " Уголок, оцинкованный "


@pytest.mark.parametrize("danger", ["=1+1", "+SUM(A1)", "-1+2", "@SUM(A1)", "\t=1+1", " \ufeff＝1+1",
                                    "\r\n=1+1", '=1,2"3'])
def test_csv_escapes_text_formulas_but_preserves_structural_quoting_and_signed_amounts(danger):
    source = example()
    source["supplier"] = danger
    source["items"][0]["name"] = danger
    confirmed = confirm_draft(source, confirmed=True)
    rows = list(csv.DictReader(io.StringIO(export_csv(confirmed))))
    assert len(rows) == 1
    assert rows[0]["supplier"] == rows[0]["item_name"] == "'" + danger
    assert rows[0]["item_code"] == "00019"
    assert rows[0]["item_country"] == "Беларусь"
    assert rows[0]["item_total"] == "-1481.47"
    assert json.loads(export_json(confirmed))["supplier"] == danger


def test_rounds_each_line_and_checks_sum_instead_of_applying_one_rate_to_invoice():
    source = example()
    source.update(subtotal="0.06", vat="0.02", total="0.08", items=[
        {"name": "A", "quantity": "0.5", "unit_price": "0.05", "subtotal": "0.03", "vat_rate": "20", "vat": "0.01", "total": "0.04"},
        {"name": "B", "quantity": "0.5", "unit_price": "0.05", "subtotal": "0.03", "vat_rate": "25", "vat": "0.01", "total": "0.04"},
    ])
    confirmed = confirm_draft(source, confirmed=True)
    assert [(row["item_name"], row["item_total"]) for row in csv.DictReader(io.StringIO(export_csv(confirmed)))] == [
        ("A", "0.04"), ("B", "0.04"),
    ]
    source["items"][1].update(material_status="confirmed", material_id=None)
    assert any(problem["code"] == "confirmed_material_missing_id" for problem in validate_draft(source)["issues"])


@pytest.mark.parametrize("fields", [
    {"material_id": "candidate-2"},
    {"material_id": "candidate-2", "material_status": "needs_confirmation"},
])
def test_unconfirmed_catalog_id_cannot_enter_confirmed_draft(fields):
    source = example()
    source["items"][0].update(fields)
    validation = validate_draft(source)
    assert validation["items"][0]["material_id"] is None
    assert {"path": "items[0].material_id", "code": "unconfirmed_material_id", "severity": "error"} in validation["issues"]
    with pytest.raises(ValueError, match="blocking"):
        confirm_draft(source, confirmed=True)
