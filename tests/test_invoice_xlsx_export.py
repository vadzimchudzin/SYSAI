"""Synthetic invoices: no network, model calls, or real invoice storage."""
from io import BytesIO

from fastapi.testclient import TestClient
from openpyxl import load_workbook
from PIL import Image
import pytest

from app.invoice_draft import confirm_draft, export_csv, export_xlsx
from app.invoice_service import create_app, XLSX_MEDIA_TYPE


@pytest.fixture
def draft():
    return {"number": "000421", "date": "02.12.2026", "supplier": "=Тестовый поставщик", "currency": "BYN",
            "total": "10,50", "gross_mass": "1,25", "gross_mass_unit": "кг", "vehicle": "0007",
            "items": [{"name": "Кольцо", "additional_requisites": "Прил. [неразборчиво]", "quantity": "1,5", "unit_price": "7", "total": "10,50",
                       "net_mass": "0,20", "net_mass_unit": "кг", "material_id": "0078", "material_status": "confirmed"}]}


def test_workbook_preserves_printed_metadata_exact_decimals_and_catalog_ids(draft):
    checked = confirm_draft(draft, confirmed=True)
    workbook = load_workbook(BytesIO(export_xlsx(checked)))
    data = workbook["Invoice"]
    rows = list(data.rows)
    values = {key.value: cell for key, cell in zip(*rows)}
    expected = {"number": "000421", "supplier": "=Тестовый поставщик", "vehicle": "0007", "total": "10.50",
                "gross_mass": "1.25", "gross_mass_unit": "кг", "item_name": "Кольцо", "item_additional_requisites": "Прил. [неразборчиво]",
                "item_quantity": "1.5", "item_net_mass": "0.20", "item_net_mass_unit": "кг",
                "item_material_id": "0078", "item_material_status": "confirmed"}
    assert {key: values[key].value for key in expected} == expected
    assert all(values[key].data_type == 's' for key in expected)
    assert "'=Тестовый поставщик" in export_csv(checked)
    assert data.freeze_panes == "A2"


def test_xlsx_download_preserves_approval_gate_and_requires_auth(tmp_path, draft):
    token = 'synthetic-token-for-invoice-exports-only'
    app = create_app(storage_dir=tmp_path / 'private', catalog_path=None, token=token)
    c = TestClient(app, headers={'Authorization': f'Bearer {token}'})
    photo = BytesIO()
    Image.new('RGB', (20, 12), 'white').save(photo, format='PNG')
    uploaded = c.post('/api/invoices', content=photo.getvalue(), headers={'Content-Type': 'image/png'})
    assert uploaded.status_code == 201
    doc = uploaded.json()['id']
    path = f'/api/invoices/{doc}'
    params = {'format': 'xlsx', 'revision': 2}
    assert TestClient(app).get(path + '/export', params=params).status_code == 401
    draft['items'][0].update(name='Кольцо', material_id=None, material_status=None)
    saved = c.put(path, json={'revision': 1, 'draft': draft})
    assert saved.status_code == 200, saved.text
    assert c.get(path + '/export', params=params).status_code == 409
    assert c.post(path + '/approve', json={'revision': 2, 'confirmed': True}).status_code == 200
    downloaded = c.get(path + '/export', params=params)
    assert downloaded.status_code == 200
    assert downloaded.headers['content-type'] == XLSX_MEDIA_TYPE
    assert downloaded.headers['content-disposition'] == f'attachment; filename="invoice-{doc}-generic.xlsx"'
    assert downloaded.headers['x-invoice-export-type'] == 'generic-not-1c'
    assert load_workbook(BytesIO(downloaded.content)).active['B2'].value == '000421'
    assert c.get(path + '/export', params={**params, 'format': 'exchange1c'}).status_code == 422
    assert c.put(path, json={'revision': 2, 'draft': {**draft, 'number': '000422'}}).status_code == 200
    assert c.get(path + '/export', params=params).status_code == 409
    assert c.get(path + '/export', params={**params, 'revision': 3}).status_code == 409


def test_xlsx_rejects_unrepresentable_value_without_silently_changing_data(draft):
    checked = confirm_draft({**draft, 'supplier': 'a\x00b'}, confirmed=True)
    with pytest.raises(ValueError, match='represented in Excel'):
        export_xlsx(checked)
