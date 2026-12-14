"""Synthetic TN/TTN source metadata; no provider calls or private documents."""
import csv
import io
import json

import pytest

from app.invoice_draft import confirm_draft, export_csv, export_json, validate_draft
from app.invoice_exchange import export_exchange
from app.invoice_service import _draft_fields


def invoice(**metadata):
    return dict(number="12", date="2025-01-03", supplier="Отправитель", currency="BYN", total="40",
                items=[dict(name="Деталь", quantity="2", unit_price="20", total="40",
                            material_id="QA-001", material_status="confirmed")], **metadata)


def test_review_and_exports_keep_printed_mass_units_and_requisites():
    source = invoice(document_type="ТТН", gross_mass="8,021499", gross_mass_unit="т", cargo_places=24,
                     net_mass=None, consignee="Получатель", carrier="Перевозчик", driver="Водитель",
                     vehicle_registration="0000 АА-0", additional_requisites="Особые отметки: образец\nПломба: № 005")
    source["items"][0].update(net_mass="125,00", net_mass_unit="кг", cargo_places=0, packaging="ящик")
    raw = _draft_fields(source)
    confirmed = confirm_draft(raw, confirmed=True)
    draft = json.loads(export_json(confirmed))
    assert draft["gross_mass"] == "8.021499"
    assert draft["gross_mass_unit"] == "т"
    assert draft["cargo_places"] == "24"
    assert draft["net_mass"] is None
    assert draft["consignee"] == "Получатель"
    assert draft["carrier"] == "Перевозчик"
    assert draft["vehicle_registration"] == "0000 АА-0"
    assert draft["additional_requisites"] == source["additional_requisites"]
    row = draft["items"][0]
    assert (row["net_mass"], row["net_mass_unit"], row["cargo_places"]) == ("125.00", "кг", "0")
    assert "gross_mass" not in row
    exported = next(csv.DictReader(io.StringIO(export_csv(confirmed))))
    assert (exported["gross_mass"], exported["gross_mass_unit"], exported["cargo_places"], exported["net_mass"]) == (
        "8.021499", "т", "24", "")
    assert (exported["item_net_mass"], exported["item_net_mass_unit"], exported["item_cargo_places"]) == ("125.00", "кг", "0")
    assert json.loads(export_exchange(confirmed, document_id="a" * 32, revision=1))["draft"] == draft


def test_missing_unit_never_guessed_and_optional_metadata_can_be_unknown():
    draft = validate_draft(invoice(gross_mass="0", cargo_places="[неразборчиво]", net_mass=None))
    assert draft["gross_mass"] == "0"
    assert draft.get("gross_mass_unit") is None
    assert draft["cargo_places"] is None
    assert draft["net_mass"] is None
    assert {"path": "gross_mass_unit", "code": "missing_mass_unit", "severity": "warning"} in draft["issues"]
    assert {"path": "cargo_places", "code": "unreadable", "severity": "warning"} in draft["issues"]


@pytest.mark.parametrize(("key", "value", "code"), [
    ("gross_mass", "8.02 tonnes", "invalid_number"),
    ("gross_mass", 8.02, "invalid_number"),
    ("net_mass", "-9", "negative_mass"),
    ("cargo_places", "-1", "invalid_cargo_places"),
    ("cargo_places", "2,5", "invalid_cargo_places"),
])
def test_invalid_measurements_are_not_silently_coerced(key, value, code):
    source = invoice(**{key: value})
    draft = validate_draft(source)
    assert draft[key] is None
    assert {"path": key, "code": code, "severity": "error"} in draft["issues"]
    with pytest.raises(ValueError, match="blocking"):
        confirm_draft(source, confirmed=True)


def test_legacy_columns_unchanged_and_new_text_is_spreadsheet_safe():
    original = confirm_draft(invoice(), confirmed=True)
    with_metadata = confirm_draft(invoice(payer="=1+1", additional_requisites="Партия: [неразборчиво]"), confirmed=True)
    old = csv.DictReader(io.StringIO(export_csv(original)))
    new = csv.DictReader(io.StringIO(export_csv(with_metadata)))
    assert old.fieldnames[-1] == "issues"
    assert new.fieldnames == [*old.fieldnames, "payer", "additional_requisites"]
    row = next(new)
    assert row["payer"] == "'=1+1"
    assert row["additional_requisites"] == "Партия: [неразборчиво]"


@pytest.mark.parametrize("grouped", [False, True])
def test_vision_requests_and_preserves_metadata_through_service_filter(grouped):
    from app import invoice_vision as vision
    from app.invoice_service import _recognition_result

    header = dict(number="TEST-2", gross_mass="8,021499", gross_mass_unit="т", cargo_places="24",
                  consignee="Получатель", additional_requisites="Пломба: № 005")
    summary = {"name": "Товары согласно приложению"}
    item = {"name": "Деталь", "net_mass": "126", "net_mass_unit": "кг"}

    def provider(_model, messages, **_options):
        prompt = messages[0]["content"]
        for field in ("gross_mass_unit", "net_mass_unit", "cargo_places", "consignee", "additional_requisites"):
            assert field in prompt
        assert "Не пересчитывай единицы" in prompt
        if grouped:
            assert "printed_item_ordinals" in prompt
            reply = {"draft": header, "pages": [{"page": 1, "text": "Основная", "items": [summary]},
                                                {"page": 2, "text": "Приложение", "items": [item]}]}
        else:
            reply = {"text": "Накладная", "draft": {**header, "items": [item]}}
        return json.dumps(reply)

    if grouped:
        result = vision.recognize_pages([(b"photo-a", "image/png"), (b"photo-b", "image/png")], chat=provider, model="mock")
        assert result["item_source_pages"] == [2]
    else:
        result = vision.recognize(b"photo", "image/png", chat=provider, model="mock")
    assert result["validation"]["gross_mass"] == "8.021499"
    assert result["validation"]["cargo_places"] == "24"
    assert result["validation"]["items"][0]["net_mass_unit"] == "кг"
    assert _recognition_result(result, strict=True)["ocr_suggestion"] == {**header, "items": [item]}


def test_enriched_exchange_obeys_published_schema_without_loosening_other_fields():
    from pathlib import Path

    jsonschema = pytest.importorskip("jsonschema")
    schema_file = Path(__file__).resolve().parents[1] / "integrations/1c/invoice-exchange-v1.schema.json"
    schema = json.loads(schema_file.read_text(encoding="utf-8"))
    jsonschema.Draft202012Validator.check_schema(schema)
    validator = jsonschema.Draft202012Validator(schema)
    source = invoice(gross_mass="8,021499", gross_mass_unit="т", cargo_places="24.0", consignee="Получатель")
    source["items"][0].update(net_mass=None, cargo_places="0")
    package = json.loads(export_exchange(confirm_draft(source, confirmed=True), document_id="a" * 32, revision=1))
    validator.validate(package)
    package["draft"]["cargo_places"] = "2.4"
    assert not validator.is_valid(package)
    package["draft"]["cargo_places"] = None
    package["draft"]["items"][0]["gross_mass"] = "-1"
    assert not validator.is_valid(package)
    package["draft"]["items"][0]["gross_mass"] = "1"
    package["draft"]["items"][0]["undocumented"] = "x"
    assert not validator.is_valid(package)


def test_approved_service_draft_retains_metadata_after_reopening(tmp_path):
    from fastapi.testclient import TestClient
    from openpyxl import Workbook
    from PIL import Image

    from app.invoice_service import create_app

    store = tmp_path / "private"
    catalog = tmp_path / "catalog.xlsx"
    wb = Workbook()
    wb.active.append(["Код", "Наименование", "Базовая ед. изм."])
    wb.active.append(["QA-001", "Деталь", "шт"])
    wb.save(catalog)
    token = "synthetic-transport-metadata-test-token"
    auth = {"Authorization": f"Bearer {token}"}
    image = io.BytesIO()
    Image.new("RGB", (20, 20), "white").save(image, "PNG")
    source = invoice(gross_mass="8,021499", gross_mass_unit="т", cargo_places="24", payer="ООО Плательщик")
    source["items"][0].update(net_mass="0", net_mass_unit="кг", cargo_places=None)

    def client():
        return TestClient(create_app(storage_dir=store, token=token, catalog_path=catalog), headers=auth)

    with client() as c:
        upload = c.post("/api/invoices", headers={"Content-Type": "image/png"}, content=image.getvalue())
        assert upload.status_code == 201
        route = f"/api/invoices/{upload.json()['id']}"
        saved = c.put(route, json={"revision": 1, "draft": source})
        assert saved.status_code == 200
        assert saved.json()["validation"]["gross_mass"] == "8.021499"
        assert c.get(route + "/export", params={"revision": 2, "format": "exchange1c"}).status_code == 409
        approved = c.post(route + "/approve", json={"revision": 2, "confirmed": True})
        assert approved.status_code == 200 and approved.json()["exchange1c_ready"]
    with client() as c:
        assert c.get(route).json()["draft"] == source
        response = c.get(route + "/export", params={"revision": 2, "format": "exchange1c"})
        assert response.status_code == 200
        draft = response.json()["draft"]
        assert (draft["gross_mass"], draft["gross_mass_unit"], draft["cargo_places"]) == ("8.021499", "т", "24")
        assert (draft["items"][0]["net_mass"], draft["items"][0]["net_mass_unit"], draft["items"][0]["cargo_places"]) == (
            "0", "кг", None)
